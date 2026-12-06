#!/usr/bin/env python3
"""EDA-independent constrained PCB component placement and candidate optimization."""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
import hashlib
from itertools import chain, combinations, product
import json
import math
import random
from typing import Any, Iterable, Mapping, Sequence


ENGINE_ID = "pcb-placement-engine"
ENGINE_VERSION = "0.3.28"
ALGORITHM_ID = "constructive-grid+simulated-annealing-v12"
ADAPTIVE_SEARCH_MODE = "adaptive_batches_v1"
SUPPORTED_ROTATIONS = (0, 90, 180, 270)
PARETO_ARCHIVE_CAPACITY = 16


@dataclass(frozen=True)
class Evidence:
    status: str
    source_id: str
    locator: str
    sha256: str | None = None

    def validate(self) -> None:
        if self.status not in {"observed", "derived", "user", "unknown"}:
            raise ValueError(f"Unsupported evidence status {self.status!r}.")
        if not self.source_id.strip() or not self.locator.strip():
            raise ValueError("Evidence must identify a source and locator.")
        if self.sha256 is not None and (
            len(self.sha256) != 64 or any(character not in "0123456789abcdef" for character in self.sha256)
        ):
            raise ValueError("Evidence SHA-256 must be lowercase hexadecimal.")


@dataclass(frozen=True)
class Point:
    x_mm: float
    y_mm: float

    def validate(self) -> None:
        if not math.isfinite(self.x_mm) or not math.isfinite(self.y_mm):
            raise ValueError("Point coordinates must be finite millimeter values.")


@dataclass(frozen=True)
class Pad:
    primitive_id: str
    number: str | None
    net_id: str | None
    local_x_mm: float
    local_y_mm: float
    width_mm: float
    height_mm: float
    shape: str
    evidence: Evidence
    local_rotation_degrees: float = 0
    plated: bool | None = None
    hole_diameter_mm: float | None = None
    copper_layers: tuple[str, ...] = ()
    geometry_is_conservative: bool = False
    custom_copper_polygons_local_mm: tuple[tuple[tuple[float, float], ...], ...] = ()

    def validate(self) -> None:
        self.evidence.validate()
        if not self.primitive_id:
            raise ValueError("Each physical pad requires an exact primitive identity.")
        if not self.number and not (self.plated is False and self.hole_diameter_mm is not None):
            raise ValueError("An unnumbered pad requires observed non-plated drilled-hole evidence.")
        values = (self.local_x_mm, self.local_y_mm, self.width_mm, self.height_mm,
                  self.local_rotation_degrees)
        if any(not math.isfinite(value) for value in values) or self.width_mm <= 0 or self.height_mm <= 0:
            raise ValueError(f"Pad {self.primitive_id} has invalid local geometry.")
        if self.hole_diameter_mm is not None and (
            not math.isfinite(self.hole_diameter_mm) or self.hole_diameter_mm <= 0
        ):
            raise ValueError(f"Pad {self.primitive_id} hole diameter is invalid.")
        if any(not isinstance(layer, str) or not layer for layer in self.copper_layers):
            raise ValueError(f"Pad {self.primitive_id} has an invalid copper layer identity.")
        if self.shape not in {"rect", "circle", "oval", "custom"}:
            raise ValueError(f"Pad {self.primitive_id} has unknown shape.")
        if self.shape == "circle" and abs(self.width_mm - self.height_mm) > 1e-9:
            raise ValueError(f"Circular pad {self.primitive_id} must have equal width and height.")
        if not isinstance(self.geometry_is_conservative, bool):
            raise ValueError(f"Pad {self.primitive_id} conservative-geometry status must be boolean.")
        if self.shape == "custom" and not self.geometry_is_conservative:
            raise ValueError(f"Custom pad {self.primitive_id} requires conservative copper-envelope evidence.")
        for polygon in self.custom_copper_polygons_local_mm:
            if len(polygon) < 3 or any(
                len(point) != 2 or any(not math.isfinite(value) for value in point)
                for point in polygon
            ):
                raise ValueError(f"Custom pad {self.primitive_id} has invalid copper primitive geometry.")
            _validate_simple_polygon(tuple(Point(x, y) for x, y in polygon),
                                     f"Custom copper pad {self.primitive_id}")


@dataclass(frozen=True)
class FootprintGeometry:
    """Exact package geometry in a source-defined local coordinate frame."""

    geometry_id: str
    footprint_id: str
    courtyard: tuple[Point, ...]
    pads: tuple[Pad, ...]
    status: str
    evidence: Evidence

    def validate(self) -> None:
        self.evidence.validate()
        if self.status not in {"observed", "conservative"}:
            raise ValueError(f"Footprint {self.footprint_id} geometry is {self.status}, not usable.")
        if not self.geometry_id or not self.footprint_id:
            raise ValueError("Footprint geometry requires exact identities.")
        if len(self.courtyard) < 3:
            raise ValueError(f"Footprint {self.footprint_id} requires an exact courtyard polygon.")
        for point in self.courtyard:
            point.validate()
        _validate_simple_polygon(self.courtyard, f"Footprint {self.footprint_id} courtyard")
        pad_ids: set[str] = set()
        for pad in self.pads:
            pad.validate()
            if pad.primitive_id in pad_ids:
                raise ValueError(f"Footprint {self.footprint_id} repeats physical pad id {pad.primitive_id}.")
            pad_ids.add(pad.primitive_id)


@dataclass(frozen=True)
class Component:
    component_id: str
    reference: str
    device_id: str | None
    footprint_id: str
    geometry_id: str
    locked: bool
    allowed_rotations: tuple[int, ...]
    side: str
    functional_labels: tuple[str, ...] = ()
    semantic_status: str = "unknown"
    device_library_status: str = "unknown"
    footprint_library_status: str = "unknown"
    fixed_pose: "Pose | None" = None
    evidence: Evidence | None = None
    physical_only: bool = False
    physical_classification_evidence: Evidence | None = None
    functional_label_status: str = "unknown"
    functional_evidence: Evidence | None = None

    def validate(self, geometries: Mapping[str, FootprintGeometry]) -> None:
        if not all((self.component_id, self.reference, self.footprint_id, self.geometry_id)):
            raise ValueError("Component identity and exact source Footprint identity are required.")
        if self.device_id is not None and not self.device_id.strip():
            raise ValueError(f"Component {self.reference} has an empty Device identity.")
        if self.device_library_status not in {"observed", "unknown", "unresolved"}:
            raise ValueError(f"Component {self.reference} has an invalid Device library status.")
        if self.footprint_library_status not in {"observed", "unknown", "unresolved"}:
            raise ValueError(f"Component {self.reference} has an invalid Footprint library status.")
        if self.geometry_id not in geometries:
            raise ValueError(f"Component {self.reference} has no exact Footprint geometry.")
        geometry = geometries[self.geometry_id]
        geometry.validate()
        if geometry.footprint_id != self.footprint_id:
            raise ValueError(f"Component {self.reference} Footprint identity differs from its geometry.")
        if not geometry.pads and not self.physical_only:
            raise ValueError(f"Padless component {self.reference} requires explicit physical-only classification.")
        if self.physical_only:
            if self.physical_classification_evidence is None:
                raise ValueError(f"Physical-only component {self.reference} requires classification evidence.")
            self.physical_classification_evidence.validate()
            if self.physical_classification_evidence.status not in {"observed", "user"}:
                raise ValueError(f"Physical-only component {self.reference} classification is not verified.")
        if self.semantic_status not in {"observed", "derived", "user", "unknown"}:
            raise ValueError(f"Component {self.reference} has an invalid semantic evidence status.")
        if self.functional_label_status not in {"observed", "derived", "user", "unknown"}:
            raise ValueError(f"Component {self.reference} has an invalid functional-label evidence status.")
        if self.functional_label_status == "derived":
            if not self.functional_labels or self.functional_evidence is None:
                raise ValueError(f"Derived functional labels for {self.reference} require evidence.")
            self.functional_evidence.validate()
        if not self.allowed_rotations or any(value not in SUPPORTED_ROTATIONS for value in self.allowed_rotations):
            raise ValueError(f"Component {self.reference} requires explicit legal rotations.")
        if self.side not in {"top", "bottom", "fixed"}:
            raise ValueError(f"Component {self.reference} has an unsupported side.")
        if self.locked and self.fixed_pose is None:
            raise ValueError(f"Locked component {self.reference} is missing its explicitly observed fixed pose.")
        if self.fixed_pose is not None:
            self.fixed_pose.validate()
            if self.fixed_pose.rotation not in self.allowed_rotations or self.fixed_pose.side not in {"top","bottom"}:
                raise ValueError(f"Component {self.reference} fixed pose conflicts with its allowed rotations or side.")
            if self.side in {"top","bottom"} and self.fixed_pose.side != self.side:
                raise ValueError(f"Component {self.reference} fixed pose conflicts with its fixed side.")
        if self.evidence is not None:
            self.evidence.validate()


@dataclass(frozen=True)
class Net:
    net_id: str
    endpoints: tuple[tuple[str, str], ...]
    criticality: float
    status: str
    evidence: Evidence
    criticality_status: str = "unknown"

    def validate(self, component_ids: set[str]) -> None:
        self.evidence.validate()
        if not self.net_id or len(self.endpoints) < 1:
            raise ValueError("Each net requires an identity and at least one endpoint.")
        if len(set(self.endpoints)) != len(self.endpoints):
            raise ValueError(f"Net {self.net_id} repeats a physical pad endpoint.")
        if not math.isfinite(self.criticality) or not 0 <= self.criticality <= 1:
            raise ValueError(f"Net {self.net_id} criticality must be in [0, 1].")
        if self.status not in {"observed", "derived", "unknown"}:
            raise ValueError(f"Net {self.net_id} has invalid evidence status.")
        if self.criticality_status not in {"observed", "derived", "user", "unknown"}:
            raise ValueError(f"Net {self.net_id} has invalid criticality evidence status.")
        for component_id, pad_id in self.endpoints:
            if component_id not in component_ids or not pad_id:
                raise ValueError(f"Net {self.net_id} endpoint is not bound to an exact physical pad.")


@dataclass(frozen=True)
class DifferentialPair:
    pair_id: str
    positive_net_id: str
    negative_net_id: str
    trace_width_mm: float
    trace_gap_mm: float
    status: str
    pairing_evidence: Evidence
    rule_evidence: Evidence

    def validate(self, nets_by_id: Mapping[str, Net]) -> None:
        self.pairing_evidence.validate()
        self.rule_evidence.validate()
        if not self.pair_id or self.positive_net_id == self.negative_net_id:
            raise ValueError("Differential pair requires a unique identity and two distinct Nets.")
        if self.positive_net_id not in nets_by_id or self.negative_net_id not in nets_by_id:
            raise ValueError(f"Differential pair {self.pair_id} references an unknown Net.")
        if len(nets_by_id[self.positive_net_id].endpoints) < 2 or len(nets_by_id[self.negative_net_id].endpoints) < 2:
            raise ValueError(f"Differential pair {self.pair_id} requires connected multi-endpoint Nets.")
        if (not math.isfinite(self.trace_width_mm) or self.trace_width_mm <= 0
                or not math.isfinite(self.trace_gap_mm) or self.trace_gap_mm < 0):
            raise ValueError(f"Differential pair {self.pair_id} has invalid width or gap dimensions.")
        if self.status not in {"observed", "derived", "user"}:
            raise ValueError(f"Differential pair {self.pair_id} has invalid evidence status.")
        if self.status == "derived" and self.pairing_evidence.status != "derived":
            raise ValueError(f"Differential pair {self.pair_id} must mark its inferred pairing as derived.")
        if self.rule_evidence.status not in {"observed", "user"}:
            raise ValueError(f"Differential pair {self.pair_id} requires observed or user route-rule evidence.")


@dataclass(frozen=True)
class Keepout:
    keepout_id: str
    polygon: tuple[Point, ...]
    clearance_mm: float
    source: Evidence

    def validate(self) -> None:
        self.source.validate()
        if not self.keepout_id or len(self.polygon) < 3:
            raise ValueError("Keepout requires an exact identity and polygon.")
        if not math.isfinite(self.clearance_mm) or self.clearance_mm < 0:
            raise ValueError("Keepout clearance must be a non-negative millimeter value.")
        for point in self.polygon:
            point.validate()
        _validate_simple_polygon(self.polygon, f"Keepout {self.keepout_id}")


@dataclass(frozen=True)
class FixedMechanicalHole:
    """A source-observed NPTH that remains fixed in the board coordinate frame."""

    hole_id: str
    center: Point
    drill_diameter_mm: float
    evidence: Evidence
    surface_copper_keepout_diameter_mm: float | None = None
    surface_copper_keepout_layers: tuple[str, ...] = ()
    surface_copper_keepout_disallow: tuple[str, ...] = ()
    surface_copper_keepout_placement_enabled: bool | None = None
    component_id: str | None = None
    pad_primitive_id: str | None = None

    def validate(self) -> None:
        self.evidence.validate()
        self.center.validate()
        if not self.hole_id:
            raise ValueError("Fixed mechanical holes require an exact identity.")
        if ((self.component_id is None) != (self.pad_primitive_id is None)
                or self.component_id is not None
                and (not isinstance(self.component_id, str) or not self.component_id
                     or not isinstance(self.pad_primitive_id, str) or not self.pad_primitive_id)):
            raise ValueError("A fixed mechanical-hole binding requires both component and physical Pad identities.")
        if (isinstance(self.drill_diameter_mm, bool)
                or not isinstance(self.drill_diameter_mm, (int, float))
                or not math.isfinite(self.drill_diameter_mm)
                or self.drill_diameter_mm <= 0):
            raise ValueError("Fixed mechanical-hole drill diameter must be positive millimeters.")
        if self.surface_copper_keepout_diameter_mm is not None and (
            isinstance(self.surface_copper_keepout_diameter_mm, bool)
            or not isinstance(self.surface_copper_keepout_diameter_mm, (int, float))
            or not math.isfinite(self.surface_copper_keepout_diameter_mm)
            or self.surface_copper_keepout_diameter_mm <= 0
        ):
            raise ValueError("Fixed-hole surface copper keepout diameter must be positive millimeters.")
        if self.surface_copper_keepout_diameter_mm is None:
            if (self.surface_copper_keepout_layers or self.surface_copper_keepout_disallow
                    or self.surface_copper_keepout_placement_enabled is not None):
                raise ValueError("A fixed-hole copper keepout cannot declare scope without a diameter.")
        elif (
            not isinstance(self.surface_copper_keepout_layers, tuple)
            or not isinstance(self.surface_copper_keepout_disallow, tuple)
            or not self.surface_copper_keepout_layers
            or any(not isinstance(layer, str) or not layer.endswith(".Cu")
                   for layer in self.surface_copper_keepout_layers)
            or any(not isinstance(item, str) or not item
                   for item in self.surface_copper_keepout_disallow)
            or len(set(self.surface_copper_keepout_layers)) != len(self.surface_copper_keepout_layers)
            or len(set(self.surface_copper_keepout_disallow)) != len(self.surface_copper_keepout_disallow)
            or "pads" not in self.surface_copper_keepout_disallow
            or type(self.surface_copper_keepout_placement_enabled) is not bool
        ):
            raise ValueError("Fixed-hole copper keepout requires exact copper-layer and Pad restriction evidence.")
        if self.evidence.status != "observed" or self.evidence.sha256 is None:
            raise ValueError("Fixed mechanical holes require observed source-hash evidence.")


@dataclass(frozen=True)
class Relation:
    relation_id: str
    kind: str
    components: tuple[str, ...]
    maximum_distance_mm: float
    hard: bool
    status: str
    evidence: Evidence
    rationale: tuple[str, ...] = ()
    supporting_net_ids: tuple[str, ...] = ()
    pad_groups: tuple[tuple[tuple[str, str], ...], ...] = ()
    objective_weight: float = 1.0

    def validate(self, component_ids: set[str]) -> None:
        self.evidence.validate()
        if not self.relation_id or self.kind not in {"near", "same_side"}:
            raise ValueError("Placement relation identity or kind is invalid.")
        if len(self.components) < 2 or len(set(self.components)) != len(self.components):
            raise ValueError(f"Relation {self.relation_id} requires distinct component identities.")
        if any(item not in component_ids for item in self.components):
            raise ValueError(f"Relation {self.relation_id} references an unknown component.")
        if not math.isfinite(self.maximum_distance_mm) or self.maximum_distance_mm < 0:
            raise ValueError(f"Relation {self.relation_id} has invalid distance.")
        if not math.isfinite(self.objective_weight) or self.objective_weight <= 0:
            raise ValueError(f"Relation {self.relation_id} objective weight must be positive and finite.")
        if self.kind != "near" and self.objective_weight != 1.0:
            raise ValueError(f"Relation {self.relation_id} objective weight is supported only for near relations.")
        if self.status not in {"user", "observed", "derived", "unknown"}:
            raise ValueError(f"Relation {self.relation_id} has invalid evidence status.")
        if self.evidence.status == "unknown" and self.status != "unknown":
            raise ValueError(f"Relation {self.relation_id} cannot be marked known when its evidence is unknown.")
        if any(not isinstance(value, str) or not value for value in self.rationale):
            raise ValueError(f"Relation {self.relation_id} contains an invalid rationale entry.")
        if any(not isinstance(value, str) or not value for value in self.supporting_net_ids):
            raise ValueError(f"Relation {self.relation_id} contains an invalid supporting Net identity.")
        if self.pad_groups:
            if self.hard or self.kind != "near" or len(self.pad_groups) != 2 or not all(self.pad_groups):
                raise ValueError(f"Relation {self.relation_id} requires two nonempty pad groups on a soft near relation.")
            left, right = ({component_id for component_id, _pad_id in group} for group in self.pad_groups)
            if left & right or left | right != set(self.components):
                raise ValueError(f"Relation {self.relation_id} pad groups must cover disjoint related components.")


@dataclass(frozen=True)
class EdgeAnchor:
    anchor_id: str
    component_id: str
    edge: str
    max_distance_mm: float
    hard: bool
    status: str
    evidence: Evidence
    local_segment: tuple[Point, Point] | None = None
    local_inward_normal: Point | None = None
    supporting_evidence: tuple[Evidence, ...] = ()
    manufacturer_part_number: str | None = None
    schematic_value: str | None = None

    def validate(self, component_ids: set[str]) -> None:
        self.evidence.validate()
        if not self.anchor_id or self.component_id not in component_ids:
            raise ValueError("Edge anchor must reference one exact component.")
        if self.edge not in {"left","right","top","bottom","outline"}:
            raise ValueError(f"Edge anchor {self.anchor_id} uses an unsupported edge.")
        if not math.isfinite(self.max_distance_mm) or self.max_distance_mm < 0:
            raise ValueError(f"Edge anchor {self.anchor_id} distance must be non-negative.")
        if self.status not in {"user","observed","derived","unknown"}:
            raise ValueError(f"Edge anchor {self.anchor_id} has invalid evidence status.")
        for item in self.supporting_evidence:
            item.validate()
        if self.edge == "outline":
            if self.local_segment is None or self.local_inward_normal is None:
                raise ValueError(f"Outline edge datum {self.anchor_id} requires a local line and inward normal.")
            start, end = self.local_segment
            start.validate()
            end.validate()
            self.local_inward_normal.validate()
            dx, dy = end.x_mm - start.x_mm, end.y_mm - start.y_mm
            length = math.hypot(dx, dy)
            normal_length = math.hypot(
                self.local_inward_normal.x_mm, self.local_inward_normal.y_mm
            )
            if length <= 1e-9:
                raise ValueError(f"Outline edge datum {self.anchor_id} has a zero-length line.")
            if abs(normal_length - 1.0) > 1e-6:
                raise ValueError(f"Outline edge datum {self.anchor_id} normal must be unit length.")
            if abs(dx * self.local_inward_normal.x_mm + dy * self.local_inward_normal.y_mm) > length * 1e-6:
                raise ValueError(f"Outline edge datum {self.anchor_id} normal must be perpendicular to its line.")
            if self.status == "unknown":
                if (self.supporting_evidence or self.manufacturer_part_number is not None
                        or self.schematic_value is not None):
                    raise ValueError(f"Unknown outline edge datum {self.anchor_id} cannot carry resolved alignment evidence.")
                return
            if not self.supporting_evidence:
                raise ValueError(f"Outline edge datum {self.anchor_id} requires a source-confirmed placement tolerance.")
            if (not isinstance(self.manufacturer_part_number, str) or not self.manufacturer_part_number
                    or self.schematic_value != self.manufacturer_part_number):
                raise ValueError(f"Outline edge datum {self.anchor_id} lacks an exact schematic part-number match.")
        elif (self.local_segment is not None or self.local_inward_normal is not None
              or self.supporting_evidence or self.manufacturer_part_number is not None
              or self.schematic_value is not None):
            raise ValueError(f"Bounding-box edge anchor {self.anchor_id} cannot carry an outline datum line.")


@dataclass(frozen=True)
class PlacementProblem:
    problem_id: str
    source_project_id: str
    source_board_id: str
    source_sha256: str
    unit: str
    board_outline: tuple[Point, ...]
    outline_evidence: Evidence
    components: tuple[Component, ...]
    geometries: Mapping[str, FootprintGeometry]
    nets: tuple[Net, ...]
    differential_pairs: tuple[DifferentialPair, ...] = ()
    keepouts: tuple[Keepout, ...] = ()
    fixed_mechanical_holes: tuple[FixedMechanicalHole, ...] = ()
    relations: tuple[Relation, ...] = ()
    minimum_component_gap_mm: float = 0
    minimum_through_hole_diameter_mm: float | None = None
    minimum_hole_gap_mm: float | None = None
    minimum_hole_copper_clearance_mm: float | None = None
    minimum_copper_edge_clearance_mm: float | None = None
    minimum_different_net_pad_clearance_mm: float | None = None
    connectivity_verified: bool = False
    connectivity_evidence: Evidence | None = None
    hard_rules_verified: bool = False
    hard_rules_evidence: Evidence | None = None
    unknown_hard_constraints: tuple[str, ...] = ()
    edge_anchors: tuple[EdgeAnchor, ...] = ()
    functional_analysis: Mapping[str, Any] | None = None

    def validate(self, *, exploratory: bool = False) -> None:
        self.outline_evidence.validate()
        if not self.problem_id or not self.source_project_id or not self.source_board_id:
            raise ValueError("Placement problem requires exact project and Board identities.")
        if self.unit != "mm":
            raise ValueError("The placement engine accepts normalized millimeter inputs only.")
        if len(self.source_sha256) != 64 or any(c not in "0123456789abcdef" for c in self.source_sha256):
            raise ValueError("Source SHA-256 must be lowercase hexadecimal.")
        if len(self.board_outline) < 3:
            raise ValueError("An exact board outline polygon is required.")
        for point in self.board_outline:
            point.validate()
        _validate_simple_polygon(self.board_outline, "Board outline")
        if not math.isfinite(self.minimum_component_gap_mm) or self.minimum_component_gap_mm < 0:
            raise ValueError("Minimum component gap must be non-negative.")
        if self.minimum_through_hole_diameter_mm is not None and (
            not math.isfinite(self.minimum_through_hole_diameter_mm)
            or self.minimum_through_hole_diameter_mm < 0
        ):
            raise ValueError("Minimum plated through-hole drill diameter must be non-negative millimeters.")
        if self.minimum_hole_gap_mm is not None and (
            not math.isfinite(self.minimum_hole_gap_mm) or self.minimum_hole_gap_mm < 0
        ):
            raise ValueError("Minimum hole-to-hole gap must be non-negative millimeters.")
        if self.minimum_hole_copper_clearance_mm is not None and (
            not math.isfinite(self.minimum_hole_copper_clearance_mm)
            or self.minimum_hole_copper_clearance_mm < 0
        ):
            raise ValueError("Minimum hole-to-copper clearance must be non-negative millimeters.")
        if self.minimum_copper_edge_clearance_mm is not None and (
            not math.isfinite(self.minimum_copper_edge_clearance_mm)
            or self.minimum_copper_edge_clearance_mm < 0
        ):
            raise ValueError("Minimum copper-to-edge clearance must be non-negative millimeters.")
        if self.minimum_different_net_pad_clearance_mm is not None and (
            not math.isfinite(self.minimum_different_net_pad_clearance_mm)
            or self.minimum_different_net_pad_clearance_mm < 0
        ):
            raise ValueError("Minimum different-net pad clearance must be non-negative millimeters.")
        if self.unknown_hard_constraints and not exploratory:
            raise ValueError("Unknown hard constraints block autonomous placement.")
        if not self.connectivity_verified or self.connectivity_evidence is None:
            raise ValueError("G0 connectivity must be verified before placement.")
        self.connectivity_evidence.validate()
        if self.connectivity_evidence.status != "observed":
            raise ValueError("Placement requires an observed G0 connectivity verification receipt.")
        if self.hard_rules_evidence is None:
            raise ValueError("Hard mechanical and manufacturing rules must be verified before placement.")
        self.hard_rules_evidence.validate()
        if self.hard_rules_verified and self.hard_rules_evidence.status not in {"observed","user"}:
            raise ValueError("Hard mechanical/manufacturing rules require observed or explicit user evidence.")
        if not self.hard_rules_verified and not exploratory:
            raise ValueError("Hard mechanical and manufacturing rules must be verified before placement.")
        ids = [component.component_id for component in self.components]
        references = [component.reference for component in self.components]
        if len(set(ids)) != len(ids) or len(set(references)) != len(references):
            raise ValueError("Component identities and references must be unique.")
        if any(key != geometry.geometry_id for key, geometry in self.geometries.items()):
            raise ValueError("Footprint geometry map keys must match their exact geometry identities.")
        component_ids = set(ids)
        if not self.components:
            raise ValueError("At least one schematic-linked component is required.")
        for component in self.components:
            component.validate(self.geometries)
        for net in self.nets:
            net.validate(component_ids)
        net_ids = [net.net_id for net in self.nets]
        if len(set(net_ids)) != len(net_ids):
            raise ValueError("Net identities must be unique.")
        nets_by_id = {net.net_id: net for net in self.nets}
        for pair in self.differential_pairs:
            pair.validate(nets_by_id)
        if len({pair.pair_id for pair in self.differential_pairs}) != len(self.differential_pairs):
            raise ValueError("Differential-pair identities must be unique.")
        for keepout in self.keepouts:
            keepout.validate()
        if len({item.keepout_id for item in self.keepouts}) != len(self.keepouts):
            raise ValueError("Keepout identities must be unique.")
        for hole in self.fixed_mechanical_holes:
            hole.validate()
            if hole.evidence.sha256 != self.outline_evidence.sha256:
                raise ValueError("Fixed mechanical-hole evidence must match the exact board-outline source hash.")
            if not point_in_polygon(hole.center, self.board_outline):
                raise ValueError("Fixed mechanical-hole center must lie inside the board outline.")
            if distance_to_polygon(hole.center, self.board_outline) + 1e-9 < hole.drill_diameter_mm / 2:
                raise ValueError("Fixed mechanical-hole drill must fit inside the board outline.")
        if len({item.hole_id for item in self.fixed_mechanical_holes}) != len(self.fixed_mechanical_holes):
            raise ValueError("Fixed mechanical-hole identities must be unique.")
        bound_components = set()
        bound_pads = set()
        bound_pad_ids = set()
        components_by_identity = {item.component_id: item for item in self.components}
        for hole in self.fixed_mechanical_holes:
            if hole.component_id is None:
                continue
            component = components_by_identity.get(hole.component_id)
            if component is None:
                raise ValueError(f"Fixed hole {hole.hole_id} references an unknown component.")
            if (hole.component_id in bound_components
                    or (hole.component_id, hole.pad_primitive_id) in bound_pads
                    or hole.pad_primitive_id in bound_pad_ids):
                raise ValueError("Fixed mechanical-hole component and Pad bindings must be one-to-one.")
            bound_components.add(hole.component_id)
            bound_pads.add((hole.component_id, hole.pad_primitive_id))
            bound_pad_ids.add(hole.pad_primitive_id)
            if (not component.physical_only or not component.locked or component.fixed_pose is None
                    or component.side != component.fixed_pose.side
                    or math.hypot(component.fixed_pose.x_mm - hole.center.x_mm,
                                  component.fixed_pose.y_mm - hole.center.y_mm) > 1e-9):
                raise ValueError(f"Fixed hole {hole.hole_id} must bind a locked physical-only component at its center.")
            geometry = self.geometries[component.geometry_id]
            matching_pads = [pad for pad in geometry.pads if pad.primitive_id == hole.pad_primitive_id]
            if len(matching_pads) != 1:
                raise ValueError(f"Fixed hole {hole.hole_id} must bind exactly one physical Pad.")
            pad = matching_pads[0]
            if (pad.number is not None or pad.plated is not False
                    or pad.hole_diameter_mm is None
                    or not math.isclose(pad.hole_diameter_mm, hole.drill_diameter_mm, rel_tol=0.0, abs_tol=1e-9)
                    or abs(pad.local_x_mm) > 1e-9 or abs(pad.local_y_mm) > 1e-9):
                raise ValueError(f"Fixed hole {hole.hole_id} must bind its centered, matching unplated NPTH Pad.")
        for relation in self.relations:
            relation.validate(component_ids)
        if len({item.relation_id for item in self.relations}) != len(self.relations):
            raise ValueError("Placement relation identities must be unique.")
        for anchor in self.edge_anchors:
            anchor.validate(component_ids)
        if len({item.anchor_id for item in self.edge_anchors}) != len(self.edge_anchors):
            raise ValueError("Edge anchor identities must be unique.")
        outline_anchor_components = [
            item.component_id for item in self.edge_anchors
            if item.hard and item.edge == "outline"
        ]
        if len(set(outline_anchor_components)) != len(outline_anchor_components):
            raise ValueError("Each component may carry at most one hard outline edge datum.")
        if self.functional_analysis is not None:
            analysis = self.functional_analysis
            if analysis.get("status") not in {"derived", "observed"}:
                raise ValueError("Functional analysis must have an explicit derived or observed status.")
            if analysis.get("source_sha256") != self.source_sha256:
                raise ValueError("Functional analysis source hash differs from the placement source hash.")
            rows = analysis.get("component_roles")
            if not isinstance(rows, list):
                raise ValueError("Functional analysis must contain component-role rows.")
            role_references = [row.get("reference") for row in rows if isinstance(row, dict)]
            if set(role_references) != set(references) or len(role_references) != len(references):
                raise ValueError("Functional analysis component inventory differs from the placement problem.")
            for row in rows:
                if not isinstance(row, dict) or not isinstance(row.get("roles"), list):
                    raise ValueError("Functional analysis contains a malformed component-role row.")
                for role in row["roles"]:
                    if (not isinstance(role, dict) or role.get("status") not in {"derived", "observed"}
                            or not isinstance(role.get("name"), str) or not role.get("name")
                            or not isinstance(role.get("explanation"), str) or not role.get("explanation")
                            or not isinstance(role.get("members"), list)
                            or any(member not in references for member in role["members"])):
                        raise ValueError("Functional analysis contains an invalid role or member evidence.")
        pad_ids_by_component = {
            component.component_id: {pad.primitive_id for pad in self.geometries[component.geometry_id].pads}
            for component in self.components
        }
        declared_pad_nets: dict[tuple[str, str], str | None] = {}
        for component in self.components:
            geometry = self.geometries[component.geometry_id]
            for pad in geometry.pads:
                declared_pad_nets[(component.component_id, pad.primitive_id)] = pad.net_id
        endpoint_net_ids: dict[tuple[str, str], str] = {}
        for net in self.nets:
            for component_id,pad_id in net.endpoints:
                if pad_id not in pad_ids_by_component[component_id]:
                    raise ValueError(f"Net {net.net_id} endpoint references a missing exact physical pad.")
                endpoint = (component_id, pad_id)
                if endpoint in endpoint_net_ids:
                    raise ValueError(
                        f"Physical pad {pad_id} on component {component_id} belongs to multiple nets."
                    )
                endpoint_net_ids[endpoint] = net.net_id
        for endpoint, declared_net_id in declared_pad_nets.items():
            endpoint_net_id = endpoint_net_ids.get(endpoint)
            if endpoint_net_id != declared_net_id:
                raise ValueError(
                    f"Pad {endpoint[1]} on component {endpoint[0]} declares net "
                    f"{declared_net_id!r}, but its endpoint model declares {endpoint_net_id!r}."
                )
        for relation in self.relations:
            if not relation.pad_groups:
                continue
            if (len(relation.supporting_net_ids) != 1 or any(
                endpoint_net_ids.get(endpoint) != relation.supporting_net_ids[0]
                for endpoint in chain.from_iterable(relation.pad_groups)
            )):
                raise ValueError(f"Relation {relation.relation_id} requires exact physical pads on one supporting Net.")


@dataclass(frozen=True)
class Pose:
    x_mm: float
    y_mm: float
    rotation: int
    side: str

    def validate(self) -> None:
        if (
            isinstance(self.x_mm, bool)
            or not isinstance(self.x_mm, (int, float))
            or isinstance(self.y_mm, bool)
            or not isinstance(self.y_mm, (int, float))
        ):
            raise ValueError("Pose coordinates must be numeric millimeter values.")
        try:
            x_mm, y_mm = float(self.x_mm), float(self.y_mm)
        except OverflowError as exc:
            raise ValueError("Pose coordinates must be finite millimeter values.") from exc
        if not math.isfinite(x_mm) or not math.isfinite(y_mm):
            raise ValueError("Pose coordinates must be finite millimeter values.")
        if type(self.rotation) is not int:
            raise ValueError("Pose rotation must be an integer degree value.")
        if self.rotation not in SUPPORTED_ROTATIONS:
            raise ValueError(f"Pose rotation {self.rotation} is not a supported right angle.")
        if not isinstance(self.side, str) or self.side not in {"top", "bottom"}:
            raise ValueError("Pose side must be top or bottom.")


@dataclass(frozen=True)
class Violation:
    code: str
    objects: tuple[str, ...]
    detail: str


@dataclass(frozen=True)
class Score:
    hard_violation_count: int
    objective_vector: Mapping[str, float]


@dataclass(frozen=True)
class Candidate:
    candidate_id: str
    problem_id: str
    engine_id: str
    engine_version: str
    algorithm: str
    poses: Mapping[str, Pose]
    score: Score
    violations: tuple[Violation, ...]
    functional_clusters: tuple[tuple[str, ...], ...]
    source_sha256: str
    iteration: int
    seed: int
    search_diagnostics: Mapping[str, int]

    @property
    def feasible(self) -> bool:
        return self.score.hard_violation_count == 0


@dataclass(frozen=True)
class _ParetoArchiveEntry:
    poses: Mapping[str, Pose]
    score: Score


def _pose_map_key(poses: Mapping[str, Pose]) -> tuple[tuple[str, float, float, int, str], ...]:
    return tuple(
        (component_id, pose.x_mm, pose.y_mm, pose.rotation, pose.side)
        for component_id, pose in sorted(poses.items())
    )


def _archive_entry_dominates(left: _ParetoArchiveEntry, right: _ParetoArchiveEntry) -> bool:
    left_hard_count = left.score.hard_violation_count
    right_hard_count = right.score.hard_violation_count
    if left_hard_count != right_hard_count:
        return left_hard_count < right_hard_count
    keys = tuple(sorted(left.score.objective_vector))
    return _candidate_dominates(left.score.objective_vector, right.score.objective_vector, keys)


def _archive_entries_equivalent(left: _ParetoArchiveEntry, right: _ParetoArchiveEntry) -> bool:
    if left.score.hard_violation_count != right.score.hard_violation_count:
        return False
    keys = tuple(sorted(left.score.objective_vector))
    return all(
        abs(left.score.objective_vector[key] - right.score.objective_vector[key]) <= 1e-12
        for key in keys
    )


def _archive_crowding_distances(entries: Sequence[_ParetoArchiveEntry]) -> list[float]:
    distances = [0.0] * len(entries)
    if len(entries) <= 2:
        return [math.inf] * len(entries)

    objective_keys = tuple(sorted(entries[0].score.objective_vector))
    for objective_key in objective_keys:
        ordered = sorted(
            range(len(entries)),
            key=lambda index: (
                entries[index].score.objective_vector[objective_key],
                _pose_map_key(entries[index].poses),
            ),
        )
        minimum = entries[ordered[0]].score.objective_vector[objective_key]
        maximum = entries[ordered[-1]].score.objective_vector[objective_key]
        objective_range = maximum - minimum
        if objective_range <= 1e-12:
            continue
        distances[ordered[0]] = math.inf
        distances[ordered[-1]] = math.inf
        for position in range(1, len(ordered) - 1):
            index = ordered[position]
            if math.isinf(distances[index]):
                continue
            before = entries[ordered[position - 1]].score.objective_vector[objective_key]
            after = entries[ordered[position + 1]].score.objective_vector[objective_key]
            distances[index] += (after - before) / objective_range
    return distances


def _trim_pareto_archive(
    archive: list[_ParetoArchiveEntry], capacity: int,
) -> None:
    if len(archive) <= capacity:
        return

    distances = _archive_crowding_distances(archive)
    retained_indices = sorted(
        range(len(archive)),
        key=lambda index: (
            -distances[index],
            _pose_map_key(archive[index].poses),
        ),
    )[:capacity]
    retained = [archive[index] for index in retained_indices]
    retained.sort(key=lambda entry: _pose_map_key(entry.poses))
    archive[:] = retained


def _add_to_pareto_archive(
    archive: list[_ParetoArchiveEntry],
    poses: Mapping[str, Pose],
    score: Score,
    *,
    capacity: int = PARETO_ARCHIVE_CAPACITY,
) -> None:
    if type(capacity) is not int or capacity < 1:
        raise ValueError("Pareto archive capacity must be a positive integer.")
    if any(tuple(sorted(entry.score.objective_vector)) != tuple(sorted(score.objective_vector))
           for entry in archive):
        raise ValueError("Pareto archive entries must share the same objective inventory.")

    new_entry = _ParetoArchiveEntry(dict(poses), score)
    for existing in archive:
        if _archive_entry_dominates(existing, new_entry):
            return
        if (_archive_entries_equivalent(existing, new_entry)
                and _pose_map_key(existing.poses) <= _pose_map_key(new_entry.poses)):
            return

    archive[:] = [
        existing
        for existing in archive
        if not _archive_entry_dominates(new_entry, existing)
        and not (
            _archive_entries_equivalent(existing, new_entry)
            and _pose_map_key(new_entry.poses) < _pose_map_key(existing.poses)
        )
    ]
    archive.append(new_entry)
    if len(archive) >= 2 * capacity:
        _trim_pareto_archive(archive, capacity)


@dataclass(frozen=True)
class OptimizerConfig:
    candidate_count: int = 4
    iterations_per_candidate: int = 1600
    grid_step_mm: float = 1.0
    initial_grid_step_mm: float | None = None
    edge_clearance_mm: float = 0.5
    random_seed: int = 1
    net_length_weight: float = 1.0
    cluster_compactness_weight: float = 0.18
    relation_weight: float = 0.2
    congestion_weight: float = 0.12
    congestion_estimator: str = "bbox_cells_v1"
    edge_access_weight: float = 0.08
    differential_pair_weight: float = 0.25
    initial_temperature: float = 0.2
    minimum_temperature: float = 0.004
    congestion_grid_size_mm: float = 5.0
    congestion_min_box_dimension_mm: float = 0.25
    coordinated_move_probability: float = 0.1
    exploratory_only: bool = False
    adaptive_search_batch_size: int | None = None

    def validate(self) -> None:
        if type(self.candidate_count) is not int:
            raise ValueError("Candidate count must be an integer.")
        if not 1 <= self.candidate_count <= 16:
            raise ValueError("Candidate count must be in 1..16.")
        if type(self.iterations_per_candidate) is not int:
            raise ValueError("Iteration count must be an integer.")
        if not 1 <= self.iterations_per_candidate <= 100000:
            raise ValueError("Iteration count must be in 1..100000.")
        if type(self.random_seed) is not int:
            raise ValueError("Random seed must be an integer.")
        if self.adaptive_search_batch_size is not None and (
            type(self.adaptive_search_batch_size) is not int
            or not 1 <= self.adaptive_search_batch_size < self.iterations_per_candidate
            or self.candidate_count < 2
        ):
            raise ValueError(
                "Adaptive search requires at least two candidates and a positive integer "
                "batch size below iterations_per_candidate."
            )
        numeric_settings = (
            self.grid_step_mm,
            self.edge_clearance_mm,
            self.net_length_weight,
            self.cluster_compactness_weight,
            self.relation_weight,
            self.congestion_weight,
            self.edge_access_weight,
            self.differential_pair_weight,
            self.initial_temperature,
            self.minimum_temperature,
            self.congestion_grid_size_mm,
            self.congestion_min_box_dimension_mm,
            self.coordinated_move_probability,
        )
        if self.initial_grid_step_mm is not None:
            numeric_settings += (self.initial_grid_step_mm,)
        if any(
            isinstance(value, bool) or not isinstance(value, (int, float))
            for value in numeric_settings
        ):
            raise ValueError("Optimizer numeric settings must be numbers, not booleans.")
        if not math.isfinite(self.grid_step_mm) or self.grid_step_mm <= 0:
            raise ValueError("Grid spacing must be positive millimeters.")
        if self.initial_grid_step_mm is not None and (
            not math.isfinite(self.initial_grid_step_mm) or self.initial_grid_step_mm <= 0
        ):
            raise ValueError("Initial placement grid spacing must be positive millimeters.")
        if not 0 <= self.edge_clearance_mm <= 100:
            raise ValueError("Edge clearance must be in 0..100 mm.")
        if self.congestion_estimator not in {"bbox_cells_v1", "rudy_density_v1"}:
            raise ValueError("Unsupported routing-congestion estimator.")
        if not math.isfinite(self.congestion_grid_size_mm) or self.congestion_grid_size_mm <= 0:
            raise ValueError("Congestion grid spacing must be positive millimeters.")
        if (not math.isfinite(self.congestion_min_box_dimension_mm)
                or self.congestion_min_box_dimension_mm <= 0):
            raise ValueError("Congestion minimum box dimension must be positive millimeters.")
        if not 0 <= self.coordinated_move_probability <= 1:
            raise ValueError("Coordinated move probability must be in 0..1.")
        weights = (self.net_length_weight, self.cluster_compactness_weight, self.relation_weight,
                   self.congestion_weight, self.edge_access_weight, self.differential_pair_weight)
        if any(not math.isfinite(value) or value < 0 for value in weights):
            raise ValueError("Objective weights must be finite and non-negative.")
        if not 0 < self.minimum_temperature <= self.initial_temperature:
            raise ValueError("Annealing temperatures must be positive and ordered.")
        if not isinstance(self.exploratory_only, bool):
            raise ValueError("Exploratory mode must be a boolean.")


def point_in_polygon(point: Point, polygon: Sequence[Point]) -> bool:
    inside = False
    previous = polygon[-1]
    for current in polygon:
        if _point_on_segment(point, previous, current):
            return True
        if (current.y_mm > point.y_mm) != (previous.y_mm > point.y_mm):
            crossing_x = (previous.x_mm-current.x_mm)*(point.y_mm-current.y_mm) / (
                previous.y_mm-current.y_mm) + current.x_mm
            if point.x_mm < crossing_x:
                inside = not inside
        previous = current
    return inside


def detect_functional_clusters(problem: PlacementProblem) -> tuple[tuple[str, ...], ...]:
    """Produce graph-derived, unlabeled placement communities from exact net membership."""
    nodes = {component.component_id for component in problem.components}
    adjacency: dict[str, dict[str, float]] = {node: {} for node in nodes}
    for net in problem.nets:
        endpoints = sorted({component for component, _ in net.endpoints})
        if len(endpoints) < 2:
            continue
        weight = max(0.01, net.criticality) / (len(endpoints)-1)
        for index, left in enumerate(endpoints):
            for right in endpoints[index+1:]:
                adjacency[left][right] = adjacency[left].get(right, 0.0) + weight
                adjacency[right][left] = adjacency[right].get(left, 0.0) + weight
    labels = {node: node for node in nodes}
    for _ in range(max(1, len(nodes)*2)):
        changed = False
        for node in sorted(nodes):
            votes: dict[str, float] = {}
            for neighbor, weight in adjacency[node].items():
                label = labels[neighbor]
                votes[label] = votes.get(label, 0.0) + weight
            if not votes:
                continue
            best = min(votes, key=lambda label: (-votes[label], label))
            if votes[best] > votes.get(labels[node], 0.0)+1e-12:
                labels[node] = best
                changed = True
        if not changed:
            break
    groups: dict[str, list[str]] = {}
    for node, label in labels.items():
        groups.setdefault(label, []).append(node)
    return tuple(sorted((tuple(sorted(group)) for group in groups.values()), key=lambda group: group[0]))


def hard_violations(problem: PlacementProblem, poses: Mapping[str, Pose],
                    edge_clearance_mm: float = 0, *, require_complete: bool = True) -> tuple[Violation, ...]:
    """Check hard geometry and user-authored relations without soft-score tradeoffs."""
    violations: list[Violation] = []
    components = {component.component_id: component for component in problem.components}
    polygons: dict[str, tuple[Point, ...]] = {}
    if problem.minimum_through_hole_diameter_mm is not None:
        for component in problem.components:
            geometry = problem.geometries[component.geometry_id]
            for pad in geometry.pads:
                if pad.plated is False:
                    continue
                if pad.plated is not True:
                    if pad.hole_diameter_mm is not None:
                        violations.append(Violation(
                            "unknown_through_hole_diameter", (component.component_id, pad.primitive_id),
                            "Drilled pad plating is unknown, so minimum through-hole applicability is unresolved.",
                        ))
                    continue
                if pad.hole_diameter_mm is None:
                    violations.append(Violation(
                        "unknown_through_hole_diameter", (component.component_id, pad.primitive_id),
                        "Plated through-hole Pad has no observed drill diameter.",
                    ))
                elif pad.hole_diameter_mm + 1e-9 < problem.minimum_through_hole_diameter_mm:
                    violations.append(Violation(
                        "through_hole_diameter", (component.component_id, pad.primitive_id),
                        f"Plated through-hole drill is {pad.hole_diameter_mm:.4f} mm, below the sourced "
                        f"{problem.minimum_through_hole_diameter_mm:.4f} mm minimum.",
                    ))
    for component_id, component in components.items():
        pose = poses.get(component_id)
        geometry = problem.geometries[component.geometry_id]
        if pose is None:
            if require_complete:
                violations.append(Violation("missing_pose", (component_id,), "Component has no candidate pose."))
            continue
        pose.validate()
        if component.locked and component.fixed_pose is not None:
            fixed_pose = component.fixed_pose
            if (
                math.hypot(pose.x_mm - fixed_pose.x_mm, pose.y_mm - fixed_pose.y_mm) > 1e-9
                or pose.rotation != fixed_pose.rotation
                or pose.side != fixed_pose.side
            ):
                violations.append(Violation(
                    "locked_pose_changed",
                    (component_id,),
                    "A locked component must retain its exact observed position, rotation, and side.",
                ))
        if pose.rotation not in component.allowed_rotations:
            violations.append(Violation("illegal_rotation", (component_id,),
                                        f"Rotation {pose.rotation} is not allowed by the sourced component rule."))
        if component.side == "fixed" and pose.side not in {"top", "bottom"}:
            violations.append(Violation("illegal_side", (component_id,), "Fixed-side component has invalid side."))
        if component.side in {"top", "bottom"} and pose.side != component.side:
            violations.append(Violation("illegal_side", (component_id,), "Candidate changes the fixed component side."))
        polygon = transform_polygon(geometry.courtyard, pose)
        polygons[component_id] = polygon
        outline_anchors = tuple(
            item for item in problem.edge_anchors
            if item.hard and item.component_id == component_id and item.edge == "outline"
        )
        datum = outline_anchors[0] if len(outline_anchors) == 1 else None
        datum_match = (
            _outline_edge_datum_match(problem, datum, pose)
            if datum is not None and datum.status != "unknown" else None
        )
        courtyard_fits = (
            _courtyard_respects_outline_datum(
                geometry.courtyard, pose, problem.board_outline, datum,
                datum_match, edge_clearance_mm,
            )
            if datum_match is not None else
            polygon_respects_edge_clearance(polygon, problem.board_outline, edge_clearance_mm)
        )
        if not courtyard_fits:
            violations.append(Violation("outside_board_or_edge_clearance", (component_id,),
                                        "Exact footprint courtyard violates board boundary or edge clearance."))
        for keepout in problem.keepouts:
            if polygons_intersect(polygon, keepout.polygon) or (
                keepout.clearance_mm > 0 and polygon_distance(polygon, keepout.polygon) < keepout.clearance_mm-1e-9
            ):
                violations.append(Violation("keepout_collision", (component_id, keepout.keepout_id),
                                            "Footprint courtyard violates a sourced keepout region."))
    placed = [component for component in problem.components if component.component_id in polygons]
    for index, left in enumerate(placed):
        for right in placed[index+1:]:
            first, second = polygons[left.component_id], polygons[right.component_id]
            required_gap = problem.minimum_component_gap_mm
            if polygons_intersect(first, second) or (
                required_gap > 0 and polygon_distance(first, second) < required_gap-1e-9
            ):
                violations.append(Violation("component_collision",(left.component_id,right.component_id),
                                            "Exact footprint courtyards overlap or violate minimum gap."))
    for relation in problem.relations:
        if not relation.hard:
            continue
        if relation.status == "unknown":
            violations.append(Violation("unknown_hard_relation",(relation.relation_id,),
                                        "Unknown hard relation cannot be treated as satisfied."))
            continue
        selected = [poses[item] for item in relation.components if item in poses]
        # Every pair of a hard-near set, and every side of a same-side set,
        # must already agree in a partial assignment. Adding members cannot
        # repair an existing distance or side conflict.
        if len(selected) < 2:
            continue
        if relation.kind == "near":
            maximum = max(math.hypot(left.x_mm-right.x_mm,left.y_mm-right.y_mm)
                          for index,left in enumerate(selected) for right in selected[index+1:])
            if maximum > relation.maximum_distance_mm+1e-9:
                violations.append(Violation("hard_near_relation",(relation.relation_id,),
                                            f"Maximum relation distance is {maximum:.3f} mm."))
        elif relation.kind == "same_side":
            if len({pose.side for pose in selected}) != 1:
                violations.append(Violation("hard_side_relation",(relation.relation_id,),
                                            "Related components are on different sides."))
    xmin,ymin,xmax,ymax=polygon_bounds(problem.board_outline)
    for anchor in problem.edge_anchors:
        if not anchor.hard:
            continue
        pose=poses.get(anchor.component_id)
        if pose is None:
            continue
        if anchor.status=="unknown":
            violations.append(Violation("unknown_hard_edge_anchor",(anchor.anchor_id,),
                                        "Unknown hard edge anchor cannot be treated as satisfied."))
            continue
        polygon=polygons.get(anchor.component_id,())
        if not polygon:
            continue
        if anchor.edge == "outline":
            if _outline_edge_datum_match(problem, anchor, pose) is None:
                violations.append(Violation(
                    "hard_outline_edge_datum", (anchor.anchor_id,),
                    "Footprint PCB-edge datum does not align to a compatible straight Edge.Cuts segment.",
                ))
            continue
        if anchor.edge=="left":distance=min(point.x_mm for point in polygon)-xmin
        elif anchor.edge=="right":distance=xmax-max(point.x_mm for point in polygon)
        elif anchor.edge=="top":distance=ymax-max(point.y_mm for point in polygon)
        else:distance=min(point.y_mm for point in polygon)-ymin
        if distance>anchor.max_distance_mm+1e-9:
            violations.append(Violation("hard_edge_anchor",(anchor.anchor_id,),
                                        f"Component edge distance is {distance:.3f} mm."))
    if problem.minimum_hole_gap_mm is not None:
        hole_instances = []
        for component in problem.components:
            pose = poses.get(component.component_id)
            if pose is None:
                continue
            geometry = problem.geometries[component.geometry_id]
            for pad in geometry.pads:
                if (pad.hole_diameter_mm is None
                        or _is_bound_fixed_hole_pad(problem, component.component_id, pad.primitive_id)):
                    continue
                center = transform_point(Point(pad.local_x_mm, pad.local_y_mm), pose)
                hole_instances.append((component.component_id, pad.primitive_id, center, pad.hole_diameter_mm))
        hole_instances.extend(
            (hole.hole_id, "drill", hole.center, hole.drill_diameter_mm)
            for hole in problem.fixed_mechanical_holes
        )
        for index, first_hole in enumerate(hole_instances):
            for second_hole in hole_instances[index + 1:]:
                violation = _hole_gap_violation(problem.minimum_hole_gap_mm, first_hole, second_hole)
                if violation is not None:
                    violations.append(violation)
    if problem.minimum_hole_copper_clearance_mm is not None:
        violations.extend(_hole_to_copper_violations(problem, poses))
    violations.extend(_fixed_hole_surface_copper_keepout_violations(problem, poses))
    if problem.minimum_copper_edge_clearance_mm is not None:
        violations.extend(_pad_to_edge_violations(problem, poses))
    if problem.minimum_different_net_pad_clearance_mm is not None:
        violations.extend(_pad_to_pad_clearance_violations(problem, poses))
    if require_complete and not problem.hard_rules_verified:
        violations.append(Violation(
            "unverified_hard_rules",
            (problem.problem_id,),
            "Hard mechanical or manufacturing rules remain unverified.",
        ))
    if require_complete:
        violations.extend(
            Violation("unknown_hard_constraint", (problem.problem_id,), detail)
            for detail in problem.unknown_hard_constraints
        )
    return tuple(violations)


def score_candidate(problem: PlacementProblem, poses: Mapping[str, Pose], config: OptimizerConfig,
                    *, check_hard_constraints: bool = True) -> tuple[Score, tuple[Violation, ...]]:
    violations = (
        hard_violations(problem, poses, config.edge_clearance_mm)
        if check_hard_constraints else ()
    )
    by_component = {component.component_id: component for component in problem.components}
    pad_locations: dict[tuple[str, str], Point] = {}
    for component in problem.components:
        pose = poses.get(component.component_id)
        if pose is None:
            continue
        geometry = problem.geometries[component.geometry_id]
        for pad in geometry.pads:
            point = transform_point(Point(pad.local_x_mm,pad.local_y_mm),pose)
            pad_locations[(component.component_id, pad.primitive_id)] = point
    net_length = 0.0
    weighted_net_length = 0.0
    net_lengths: dict[str, float] = {}
    for net in problem.nets:
        points = [pad_locations[endpoint] for endpoint in net.endpoints if endpoint in pad_locations]
        if len(points) < 2:
            continue
        length = (max(point.x_mm for point in points)-min(point.x_mm for point in points) +
                  max(point.y_mm for point in points)-min(point.y_mm for point in points))
        net_length += length
        weighted_net_length += length*(0.25+0.75*net.criticality)
        net_lengths[net.net_id] = length
    differential_pair_imbalance = sum(
        abs(net_lengths[pair.positive_net_id] - net_lengths[pair.negative_net_id])
        for pair in problem.differential_pairs
    )
    clusters = detect_functional_clusters(problem)
    cluster_cost = 0.0
    for cluster in clusters:
        if len(cluster) < 2:
            continue
        centers = [poses[item] for item in cluster if item in poses]
        if len(centers) > 1:
            mean_x=sum(pose.x_mm for pose in centers)/len(centers)
            mean_y=sum(pose.y_mm for pose in centers)/len(centers)
            cluster_cost += sum(math.hypot(pose.x_mm-mean_x,pose.y_mm-mean_y) for pose in centers)
    relation_cost = 0.0
    for relation in problem.relations:
        if relation.hard:
            continue
        related_poses = [poses[item] for item in relation.components if item in poses]
        if len(related_poses) != len(relation.components):
            continue
        if relation.kind == "near":
            if relation.pad_groups:
                left_pads, right_pads = relation.pad_groups
                distance = min(
                    math.hypot(left.x_mm - right.x_mm, left.y_mm - right.y_mm)
                    for left, right in product(
                        (pad_locations[endpoint] for endpoint in left_pads),
                        (pad_locations[endpoint] for endpoint in right_pads),
                    )
                )
            else:
                distance = max(
                    math.hypot(left.x_mm - right.x_mm, left.y_mm - right.y_mm)
                    for left, right in combinations(related_poses, 2)
                )
            relation_cost += relation.objective_weight * max(
                0.0, distance - relation.maximum_distance_mm
            )
    soft_side_mismatch_count = sum(
        1
        for relation in problem.relations
        if not relation.hard
        and relation.kind == "same_side"
        and len({poses[item].side for item in relation.components if item in poses}) > 1
    )
    board_area = max(polygon_area(problem.board_outline),1e-9)
    occupied_area = sum(polygon_area(transform_polygon(problem.geometries[item.geometry_id].courtyard,poses[item.component_id]))
                        for item in problem.components if item.component_id in poses)
    density = occupied_area/board_area
    if config.congestion_estimator == "rudy_density_v1":
        congestion = _rudy_wire_density_proxy(
            problem, pad_locations, config.congestion_min_box_dimension_mm
        )
    else:
        congestion = _congestion_proxy(problem, poses, config.congestion_grid_size_mm)
    edge_access = _edge_access_cost(problem, poses)
    objectives = {
        "weighted_hpwl_mm":weighted_net_length,
        "total_hpwl_mm":net_length,
        "differential_pair_hpwl_imbalance_mm":differential_pair_imbalance,
        "functional_cluster_dispersion_mm":cluster_cost,
        "soft_relation_excess_distance_mm":relation_cost,
        "soft_side_mismatch_count":float(soft_side_mismatch_count),
        "occupied_area_ratio":density,
        "coarse_channel_congestion":congestion,
        "edge_access_cost":edge_access,
    }
    return Score(len(violations), objectives), violations


def optimize_placement(problem: PlacementProblem, config: OptimizerConfig | None = None) -> dict[str, Any]:
    """Generate and optimize multiple legal candidates using deterministic geometry and simulated annealing."""
    config = config or OptimizerConfig()
    config.validate()
    problem.validate(exploratory=config.exploratory_only)
    clusters = detect_functional_clusters(problem)
    total_iterations = config.iterations_per_candidate*config.candidate_count
    candidates: list[Candidate] = []
    failed_starts: list[dict[str, Any]] = []
    adaptive_starts: dict[int, _AnnealState] = {}
    completed_searches: dict[int, _AnnealState] = {}
    for candidate_index in range(config.candidate_count):
        seed = config.random_seed + candidate_index*104729
        initial, failure = _construct_initial(problem, config, seed, candidate_index)
        if failure:
            failed_starts.append({"candidate_index":candidate_index,"reason":failure})
            continue
        if config.adaptive_search_batch_size is None:
            state = _start_anneal(problem, initial, config, random.Random(seed))
            _advance_anneal(problem, config, state, config.iterations_per_candidate)
            completed_searches[candidate_index] = state
        else:
            adaptive_starts[candidate_index] = _start_anneal(problem, initial, config, random.Random(seed))
    search_budget = None
    if config.adaptive_search_batch_size is not None:
        search_budget = _allocate_search_budget(problem, config, adaptive_starts, config.adaptive_search_batch_size)
        completed_searches = adaptive_starts

    archive_summaries = []
    for candidate_index, state in completed_searches.items():
        _trim_pareto_archive(state.pareto_archive, PARETO_ARCHIVE_CAPACITY)
        seed = config.random_seed + candidate_index*104729
        baseline_score, _ = score_candidate(problem, state.best, config)
        archive_candidates = []
        seen_candidate_ids: set[str] = set()
        for entry in state.pareto_archive:
            score, violations = score_candidate(problem, entry.poses, config)
            placements = {
                key: Pose(value.x_mm, value.y_mm, value.rotation, value.side)
                for key, value in entry.poses.items()
            }
            candidate_digest = _candidate_digest(problem, placements, config, candidate_index)
            if candidate_digest in seen_candidate_ids:
                continue
            seen_candidate_ids.add(candidate_digest)
            archive_candidates.append(Candidate(
                candidate_id=candidate_digest[:20],problem_id=problem.problem_id,
                engine_id=ENGINE_ID,engine_version=ENGINE_VERSION,
                algorithm=ALGORITHM_ID,poses=placements,
                score=score,violations=violations,functional_clusters=clusters,
                source_sha256=problem.source_sha256,
                iteration=state.diagnostics["proposed_move_count"],seed=seed,
                search_diagnostics=state.diagnostics))

        hard_status_consistent = all(
            candidate.score.hard_violation_count == baseline_score.hard_violation_count
            for candidate in archive_candidates
        )
        if not hard_status_consistent:
            raise ValueError("Pareto archive poses do not share the seed's full hard-constraint status.")

        archive_fronts = _candidate_pareto_fronts(archive_candidates)
        archive_rank_scores = _candidate_fractional_rank_scores(archive_candidates, archive_fronts)
        selected_from_archive = min(
            archive_candidates,
            key=lambda candidate: _candidate_order(
                candidate,
                config,
                archive_fronts[candidate.candidate_id],
                archive_rank_scores[candidate.candidate_id],
            ),
        )
        selected_score, selected_violations = score_candidate(
            problem, selected_from_archive.poses, config
        )
        candidates.append(Candidate(
            candidate_id=selected_from_archive.candidate_id,
            problem_id=selected_from_archive.problem_id,
            engine_id=selected_from_archive.engine_id,
            engine_version=selected_from_archive.engine_version,
            algorithm=selected_from_archive.algorithm,
            poses=selected_from_archive.poses,
            score=selected_score,
            violations=selected_violations,
            functional_clusters=selected_from_archive.functional_clusters,
            source_sha256=selected_from_archive.source_sha256,
            iteration=selected_from_archive.iteration,
            seed=selected_from_archive.seed,
            search_diagnostics=selected_from_archive.search_diagnostics,
        ))
        archive_summaries.append({
            "seed": seed,
            "retained_count": len(state.pareto_archive),
            "peak_count": state.pareto_archive_peak_size,
            "selected_candidate_id": selected_from_archive.candidate_id[:20],
            "full_hard_status_consistent": hard_status_consistent,
        })
    pareto_fronts = _candidate_pareto_fronts(candidates)
    fractional_rank_scores = _candidate_fractional_rank_scores(candidates, pareto_fronts)
    candidates.sort(key=lambda candidate: _candidate_order(
        candidate,
        config,
        pareto_fronts[candidate.candidate_id],
        fractional_rank_scores[candidate.candidate_id],
    ))
    return {
        "engine_id":ENGINE_ID,"engine_version":ENGINE_VERSION,"problem_id":problem.problem_id,
        "source_sha256":problem.source_sha256,"algorithm":ALGORITHM_ID,
        "status":(
            "exploratory_candidates_generated"
            if candidates and config.exploratory_only
            else "candidates_generated" if candidates else "infeasible"
        ),
        "candidate_count":len(candidates),"requested_candidate_count":config.candidate_count,
        "iterations_per_candidate":config.iterations_per_candidate,"total_iterations":total_iterations,
        "congestion_estimator":config.congestion_estimator,
        "feasible_candidate_count":sum(candidate.feasible for candidate in candidates),
        "pareto_optimal_candidate_count":sum(
            pareto_fronts[candidate.candidate_id] == 1 for candidate in candidates
        ),
        "search_archive": {
            "method": "bounded_pareto_archive_with_crowding_distance",
            "capacity_per_seed": PARETO_ARCHIVE_CAPACITY,
            "selection_within_seed": "hard_status_then_pareto_front_then_mean_normalized_fractional_rank_then_configured_scalar",
            "seed_summaries": archive_summaries,
        },
        "fractional_rank_method":"mean_normalized_objective_rank_within_hard_status_and_pareto_front",
        "selected_candidate_id":candidates[0].candidate_id if candidates else None,
        "candidates":[
            candidate_to_dict(
                candidate,
                pareto_fronts[candidate.candidate_id],
                fractional_rank_scores[candidate.candidate_id],
            )
            for candidate in candidates
        ],
        "failed_starts":failed_starts,
        "functional_clusters":[list(group) for group in clusters],
        "functional_analysis":problem.functional_analysis,
        "component_interpretations":[
            {
                "component_id":component.component_id,
                "reference":component.reference,
                "semantic_status":component.semantic_status,
                "functional_labels":list(component.functional_labels),
                "functional_label_status":component.functional_label_status,
                "functional_evidence":(
                    {
                        "status":component.functional_evidence.status,
                        "source_id":component.functional_evidence.source_id,
                        "locator":component.functional_evidence.locator,
                        "sha256":component.functional_evidence.sha256,
                    }
                    if component.functional_evidence is not None else None
                ),
            }
            for component in sorted(problem.components, key=lambda item:item.reference)
        ],
        "fitness_order":[
            "hard_violation_count ascending",
            "Pareto front ascending within identical hard status",
            "mean normalized fractional rank across all objectives ascending within identical hard status and Pareto front",
            "configured weighted annealing scalar objective ascending using optimizer_weights, including edge_access_cost and occupied_area_ratio at weight 0.03",
            "candidate_id ascending",
        ],
        "placement_relations":[
            {
                "relation_id":relation.relation_id,
                "kind":relation.kind,
                "components":list(relation.components),
                "maximum_distance_mm":relation.maximum_distance_mm,
                "objective_weight":relation.objective_weight,
                "hard":relation.hard,
                "evidence_status":relation.status,
                "rationale":list(relation.rationale),
                "supporting_net_ids":list(relation.supporting_net_ids),
                **({"pad_groups": [[list(endpoint) for endpoint in group] for group in relation.pad_groups]}
                   if relation.pad_groups else {}),
                "evidence":{
                    "status":relation.evidence.status,
                    "source_id":relation.evidence.source_id,
                    "locator":relation.evidence.locator,
                    "sha256":relation.evidence.sha256,
                },
            }
            for relation in problem.relations
        ],
        "optimizer_weights":{
            "net_length":config.net_length_weight,
            "cluster_compactness":config.cluster_compactness_weight,
            "relative_placement":config.relation_weight,
            "congestion_proxy":config.congestion_weight,
            "congestion_estimator":config.congestion_estimator,
            "congestion_grid_size_mm":config.congestion_grid_size_mm,
            "congestion_min_box_dimension_mm":config.congestion_min_box_dimension_mm,
            "coordinated_move_probability":config.coordinated_move_probability,
            "differential_pair":config.differential_pair_weight,
            "edge_access":config.edge_access_weight,
            "occupied_area_ratio":0.03,
        },
        "congestion_estimator":config.congestion_estimator,
        "limitations":["Routing feasibility is a coarse geometric estimate until calibrated against the target EDA router.",
                       "Functional clusters are graph-derived unlabeled communities, not semiconductor function classifications.",
                       "No unknown hard constraint is silently considered satisfied.",
                       "Exploratory candidates always remain infeasible while any hard-rule evidence is unknown."],
        **({"search_budget": search_budget} if search_budget is not None else {}),
    }


def candidate_to_dict(
    candidate: Candidate,
    pareto_front: int = 1,
    fractional_rank_score: float = 0.0,
) -> dict[str, Any]:
    return {
        "candidate_id":candidate.candidate_id,"problem_id":candidate.problem_id,
        "engine_id":candidate.engine_id,"engine_version":candidate.engine_version,
        "algorithm":candidate.algorithm,"source_sha256":candidate.source_sha256,
        "seed":candidate.seed,"iteration":candidate.iteration,"feasible":candidate.feasible,
        "hard_violation_count":candidate.score.hard_violation_count,
        "pareto_front":pareto_front,
        "fractional_rank_score":fractional_rank_score,
        "objectives":dict(candidate.score.objective_vector),
        "poses":{key:{"x_mm":pose.x_mm,"y_mm":pose.y_mm,"rotation":pose.rotation,"side":pose.side}
                 for key,pose in sorted(candidate.poses.items())},
        "search_diagnostics":dict(candidate.search_diagnostics),
        "violations":[{"code":item.code,"objects":list(item.objects),"detail":item.detail}
                     for item in candidate.violations],
        "functional_clusters":[list(group) for group in candidate.functional_clusters],
    }


def placement_to_native_mil(pose: Pose) -> dict[str, float | int | str]:
    """Convert normalized millimeters to JLCEDA coordinates at the adapter edge."""
    return {"x_mil":pose.x_mm/0.0254,"y_mil":pose.y_mm/0.0254,
            "rotation":pose.rotation,"side":pose.side}


def _construct_initial(problem: PlacementProblem, config: OptimizerConfig,
                       seed: int, variant: int) -> tuple[dict[str, Pose] | None, str | None]:
    xmin,ymin,xmax,ymax=polygon_bounds(problem.board_outline)
    ordered = _initial_placement_order(problem)
    poses: dict[str, Pose] = {component.component_id:component.fixed_pose
        for component in problem.components if component.locked and component.fixed_pose is not None}
    initial_violations=hard_violations(problem,poses,config.edge_clearance_mm,require_complete=False)
    if initial_violations:
        return None,f"Explicit locked pose violates a hard constraint: {initial_violations[0].code}."
    component_map=components_by_id(problem)
    placed_polygons={
        component_id:transform_polygon(problem.geometries[component_map[component_id].geometry_id].courtyard,pose)
        for component_id,pose in poses.items()
    }
    pad_lookup={
        (component.component_id,pad.primitive_id):pad
        for component in problem.components for pad in problem.geometries[component.geometry_id].pads
    }
    incident_nets:dict[str,list[Net]]={component.component_id:[] for component in problem.components}
    neighbor_weights:dict[str,dict[str,float]]={component.component_id:{} for component in problem.components}
    relations_by_component:dict[str,list[Relation]]={component.component_id:[] for component in problem.components}
    for relation in problem.relations:
        if not relation.hard and relation.kind in {"near", "same_side"}:
            for component_id in relation.components:
                relations_by_component[component_id].append(relation)
    for net in problem.nets:
        endpoint_components={component_id for component_id,_ in net.endpoints}
        for component_id in endpoint_components:
            incident_nets[component_id].append(net)
            for neighbor in endpoint_components-{component_id}:
                neighbor_weights[component_id][neighbor]=neighbor_weights[component_id].get(neighbor,0.0)+net.criticality
    pitch=config.initial_grid_step_mm or config.grid_step_mm
    xs=_grid_values(xmin+config.edge_clearance_mm,xmax-config.edge_clearance_mm,pitch,variant*pitch/5)
    ys=_grid_values(ymin+config.edge_clearance_mm,ymax-config.edge_clearance_mm,pitch,variant*pitch/7)
    grid=[(x,y) for y in ys for x in xs]
    if variant%2:
        grid.reverse()
    for component in ordered:
        geometry=problem.geometries[component.geometry_id]
        candidates: list[tuple[float, Pose]] = []
        sides = (
            ("top", "bottom") if variant % 2 == 0 else ("bottom", "top")
        ) if component.side == "fixed" else (component.side,)
        outline_anchors = tuple(
            anchor for anchor in problem.edge_anchors
            if anchor.hard and anchor.component_id == component.component_id and anchor.edge == "outline"
        )
        if len(outline_anchors) == 1:
            candidate_poses = _outline_datum_seed_poses(
                problem, outline_anchors[0],
                _rotation_order(component, variant), sides, pitch, variant,
            )
        else:
            candidate_poses = (
                Pose(x, y, rotation, side)
                for rotation in _rotation_order(component, variant)
                for x, y in grid
                for side in sides
            )
        for pose in candidate_poses:
            local_cost=_incremental_net_cost(component.component_id,pose,poses,incident_nets,pad_lookup)
            cluster_cost=_incremental_cluster_cost(component.component_id,pose,poses,
                neighbor_weights[component.component_id])
            relation_cost=_incremental_relation_cost(
                component.component_id,pose,poses,relations_by_component[component.component_id],pad_lookup
            )
            edge_cost=(distance_to_polygon(Point(pose.x_mm, pose.y_mm), problem.board_outline)
                       if {"edge_access", "external_interface_candidate"}
                       & set(component.functional_labels) else 0.0)
            tie=rng_tie(seed,component.reference,pose.rotation,pose.x_mm,pose.y_mm)
            cost=(local_cost*config.net_length_weight+
                  cluster_cost*config.cluster_compactness_weight+
                  relation_cost*config.relation_weight+
                  edge_cost*config.edge_access_weight+tie*1e-7)
            candidates.append((cost,pose))
        candidates.sort(key=lambda item:item[0])
        selected_pose = next((
            pose for _,pose in candidates
            if not _single_pose_violations(
                problem,component,pose,poses,placed_polygons,config.edge_clearance_mm
            )
        ),None)
        if selected_pose is None:
            return None,(
                f"No legal grid placement found for {component.reference}; enumerated poses were exhausted "
                "under geometry and hard relations. This does not prove continuous-layout infeasibility."
            )
        poses[component.component_id]=selected_pose
        placed_polygons[component.component_id]=transform_polygon(
            problem.geometries[component.geometry_id].courtyard,selected_pose)
    return poses,None


def _initial_placement_order(problem: PlacementProblem) -> list[Component]:
    """Reserve feasible board-edge access for topology-derived interfaces first."""
    def interface_priority(component: Component) -> int:
        labels = set(component.functional_labels)
        if ("external_interface_candidate" in labels
                and "high_speed_interface_candidate" in labels):
            return 0
        if "external_interface_candidate" in labels or "edge_access" in labels:
            return 1
        if "high_speed_interface_candidate" in labels:
            return 2
        return 3

    return sorted(
        (item for item in problem.components if not item.locked),
        key=lambda item: (
            interface_priority(item),
            -polygon_area(problem.geometries[item.geometry_id].courtyard),
            -sum(len(net.endpoints) > 1 and any(endpoint[0] == item.component_id for endpoint in net.endpoints)
                 for net in problem.nets),
            item.reference,
        ),
    )


@dataclass
class _AnnealState:
    current: dict[str, Pose]
    best: dict[str, Pose]
    current_polygons: dict[str, tuple[Point, ...]]
    current_scalar: float
    best_scalar: float
    diagnostics: dict[str, int]
    mutable: tuple[Component, ...]
    coordinated_groups: tuple[tuple[Component, ...], ...]
    rng: random.Random
    pareto_archive: list[_ParetoArchiveEntry]
    pareto_archive_peak_size: int


def _start_anneal(
    problem: PlacementProblem, initial: Mapping[str, Pose], config: OptimizerConfig, rng: random.Random,
) -> _AnnealState:
    current = dict(initial)
    score, _ = score_candidate(problem, current, config)
    scalar = _scalar_score(score.objective_vector, config)
    diagnostics = {
        "proposed_move_count": 0,
        "geometry_rejected_move_count": 0,
        "hard_relation_rejected_move_count": 0,
        "scored_move_count": 0,
        "accepted_non_uphill_move_count": 0,
        "accepted_uphill_move_count": 0,
        "rejected_uphill_move_count": 0,
        "coordinated_proposed_move_count": 0,
        "coordinated_scored_move_count": 0,
        "coordinated_accepted_move_count": 0,
        "coordinated_rejected_move_count": 0,
        "coordinated_geometry_rejected_move_count": 0,
        "coordinated_hard_relation_rejected_move_count": 0,
        "coordinated_rejected_uphill_move_count": 0,
        "best_score_iteration": 0,
    }
    mutable = tuple(component for component in problem.components if not component.locked)
    coordinated_groups = _coordinated_move_groups(problem)
    component_map = components_by_id(problem)
    current_polygons = {
        component_id: transform_polygon(
            problem.geometries[component_map[component_id].geometry_id].courtyard,
            pose,
        )
        for component_id, pose in current.items()
    }
    state = _AnnealState(
        current, dict(current), current_polygons, scalar, scalar, diagnostics,
        mutable, coordinated_groups, rng, [], 0,
    )
    archive_score = Score(0, score.objective_vector)
    _add_to_pareto_archive(state.pareto_archive, current, archive_score)
    state.pareto_archive_peak_size = len(state.pareto_archive)
    return state


def _coordinated_move_groups(problem: PlacementProblem) -> tuple[tuple[Component, ...], ...]:
    """Keep net pairs and add movable, known hard-near groups and their closures."""
    mutable = {
        component.component_id: component for component in problem.components if not component.locked
    }
    groups = {
        tuple(sorted((first, second)))
        for net in problem.nets
        for first, second in combinations(sorted({component_id for component_id, _ in net.endpoints}), 2)
        if first in mutable and second in mutable
    }
    neighbors: dict[str, set[str]] = {}
    for relation in problem.relations:
        if not relation.hard or relation.kind != "near" or relation.status == "unknown":
            continue
        members = tuple(sorted(relation.components))
        if all(component_id in mutable for component_id in members):
            groups.add(members)
        # Include locked members in closure discovery, then reject that whole closure.
        # Removing them first would incorrectly describe a partially fixed group as rigidly movable.
        first, *others = members
        neighbors.setdefault(first, set()).update(others)
        for component_id in others:
            neighbors.setdefault(component_id, set()).add(first)

    unseen = set(neighbors)
    while unseen:
        pending = [min(unseen)]
        connected = set()
        while pending:
            component_id = pending.pop()
            if component_id in connected:
                continue
            connected.add(component_id)
            pending.extend(neighbors[component_id] - connected)
        unseen.difference_update(connected)
        if len(connected) > 1 and connected.issubset(mutable):
            groups.add(tuple(sorted(connected)))
    return tuple(tuple(mutable[component_id] for component_id in group) for group in sorted(groups))


def _advance_anneal(
    problem: PlacementProblem, config: OptimizerConfig, state: _AnnealState, proposal_count: int,
) -> None:
    if not state.mutable:
        return
    xmin, ymin, xmax, ymax = polygon_bounds(problem.board_outline)
    board_span = min(xmax - xmin, ymax - ymin)
    rng = state.rng
    diagnostics = state.diagnostics
    first_iteration = diagnostics["proposed_move_count"]
    for iteration in range(first_iteration, first_iteration + proposal_count):
        diagnostics["proposed_move_count"] += 1
        # A seed can receive extra proposals after reaching its original cooling horizon.
        progress = min(1.0, iteration / max(1, config.iterations_per_candidate - 1))
        temperature=config.initial_temperature*((config.minimum_temperature/config.initial_temperature)**progress)
        scale=max(config.grid_step_mm,(1.0-progress)*board_span*0.08)
        coordinated = (
            config.coordinated_move_probability > 0
            and bool(state.coordinated_groups)
            and rng.random() < config.coordinated_move_probability
        )
        if coordinated:
            diagnostics["coordinated_proposed_move_count"] += 1
            moved_components = rng.choice(state.coordinated_groups)
            delta_x, delta_y = rng.gauss(0, scale), rng.gauss(0, scale)
            proposed_poses = {
                component.component_id: Pose(
                    state.current[component.component_id].x_mm + delta_x,
                    state.current[component.component_id].y_mm + delta_y,
                    state.current[component.component_id].rotation,
                    state.current[component.component_id].side,
                )
                for component in moved_components
            }
        else:
            component=rng.choice(state.mutable)
            previous=state.current[component.component_id]
            if component.side=="fixed" and rng.random()<0.15:
                side="bottom" if previous.side=="top" else "top"
                proposal=Pose(previous.x_mm,previous.y_mm,previous.rotation,side)
            elif rng.random()<0.2:
                rotation=rng.choice(component.allowed_rotations)
                proposal=Pose(previous.x_mm,previous.y_mm,rotation,previous.side)
            else:
                proposal=Pose(
                    min(xmax,max(xmin,previous.x_mm+rng.gauss(0,scale))),
                    min(ymax,max(ymin,previous.y_mm+rng.gauss(0,scale))),
                    previous.rotation,previous.side)
            proposal = _snap_pose_to_outline_datum(problem, component, proposal)
            moved_components = (component,)
            proposed_poses = {component.component_id: proposal}
        moved_ids = set(proposed_poses)
        other_poses = {key:value for key,value in state.current.items() if key not in moved_ids}
        other_polygons = {
            key:value for key,value in state.current_polygons.items() if key not in moved_ids
        }
        proposal_violations = []
        for component in moved_components:
            proposal_violations.extend(_single_pose_violations(
                problem, component, proposed_poses[component.component_id], other_poses,
                other_polygons, config.edge_clearance_mm,
            ))
        candidate = dict(state.current)
        candidate.update(proposed_poses)
        proposal_violations.extend(_hard_relation_violations(problem, candidate, moved_ids))
        if proposal_violations:
            if any(item.code in {"hard_near_relation", "hard_side_relation", "unknown_hard_relation"}
                   for item in proposal_violations):
                diagnostics["hard_relation_rejected_move_count"] += 1
                if coordinated:
                    diagnostics["coordinated_hard_relation_rejected_move_count"] += 1
            else:
                diagnostics["geometry_rejected_move_count"] += 1
                if coordinated:
                    diagnostics["coordinated_geometry_rejected_move_count"] += 1
            if coordinated:
                diagnostics["coordinated_rejected_move_count"] += 1
            continue
        score,_=score_candidate(problem,candidate,config,check_hard_constraints=False)
        diagnostics["scored_move_count"] += 1
        if coordinated:
            diagnostics["coordinated_scored_move_count"] += 1
        archive_score = Score(0, score.objective_vector)
        _add_to_pareto_archive(state.pareto_archive, candidate, archive_score)
        state.pareto_archive_peak_size = max(
            state.pareto_archive_peak_size, len(state.pareto_archive)
        )
        candidate_scalar=_scalar_score(score.objective_vector,config)
        delta=candidate_scalar-state.current_scalar
        if delta <= 0:
            accepted = True
            diagnostics["accepted_non_uphill_move_count"] += 1
        else:
            accepted = rng.random() < math.exp(-delta/max(temperature,1e-12))
            if accepted:
                diagnostics["accepted_uphill_move_count"] += 1
            else:
                diagnostics["rejected_uphill_move_count"] += 1
                if coordinated:
                    diagnostics["coordinated_rejected_uphill_move_count"] += 1
        if coordinated:
            if accepted:
                diagnostics["coordinated_accepted_move_count"] += 1
            else:
                diagnostics["coordinated_rejected_move_count"] += 1
        if accepted:
            state.current = candidate
            state.current_scalar = candidate_scalar
            for component in moved_components:
                state.current_polygons[component.component_id] = transform_polygon(
                    problem.geometries[component.geometry_id].courtyard,
                    proposed_poses[component.component_id],
                )
            if candidate_scalar < state.best_scalar:
                state.best = dict(candidate)
                state.best_scalar = candidate_scalar
                diagnostics["best_score_iteration"] = iteration + 1


def _anneal(problem: PlacementProblem, initial: Mapping[str, Pose], config: OptimizerConfig,
            rng: random.Random) -> tuple[dict[str, Pose], int, dict[str, int]]:
    state = _start_anneal(problem, initial, config, rng)
    _advance_anneal(problem, config, state, config.iterations_per_candidate)
    return state.best, state.diagnostics["proposed_move_count"], state.diagnostics


def _allocate_search_budget(
    problem: PlacementProblem, config: OptimizerConfig, starts: Mapping[int, _AnnealState], batch_size: int,
) -> dict[str, Any]:
    """Share the fixed proposal budget after equal warm-up of each eligible seed."""
    eligible = {index: state for index, state in starts.items() if state.mutable}
    budget = len(eligible) * config.iterations_per_candidate
    remaining = budget
    last_gain_per_proposal: dict[int, float] = {}
    batches: list[dict[str, int]] = []

    def run_batch(index: int, count: int) -> None:
        nonlocal remaining
        state = eligible[index]
        previous_best = state.best_scalar
        _advance_anneal(problem, config, state, count)
        last_gain_per_proposal[index] = (previous_best - state.best_scalar) / count
        batches.append({"candidate_index": index, "proposal_count": count})
        remaining -= count

    for index in sorted(eligible):
        run_batch(index, batch_size)
    while remaining:
        next_index = min(eligible, key=lambda index: (
            -last_gain_per_proposal[index],
            eligible[index].diagnostics["proposed_move_count"],
            index,
        ))
        run_batch(next_index, min(batch_size, remaining))
    return {
        "mode": ADAPTIVE_SEARCH_MODE,
        "batch_size": batch_size,
        "requested_proposal_count": config.candidate_count * config.iterations_per_candidate,
        "eligible_proposal_count": budget,
        "actual_proposal_count": sum(state.diagnostics["proposed_move_count"] for state in eligible.values()),
        "batches": batches,
    }


def _scalar_score(objectives: Mapping[str,float],config:OptimizerConfig)->float:
    return (config.net_length_weight*objectives["weighted_hpwl_mm"]+
            config.differential_pair_weight*objectives["differential_pair_hpwl_imbalance_mm"]+
            config.cluster_compactness_weight*objectives["functional_cluster_dispersion_mm"]+
            config.relation_weight*objectives["soft_relation_excess_distance_mm"]+
            config.relation_weight*objectives["soft_side_mismatch_count"]+
            config.congestion_weight*objectives["coarse_channel_congestion"]+
            config.edge_access_weight*objectives["edge_access_cost"]+
            0.03*objectives["occupied_area_ratio"])


def _candidate_pareto_fronts(candidates: Sequence[Candidate]) -> dict[str, int]:
    """Assign nondominated fronts independently within each identical hard status."""
    if not candidates:
        return {}

    objective_keys = tuple(sorted(candidates[0].score.objective_vector))
    if any(tuple(sorted(candidate.score.objective_vector)) != objective_keys for candidate in candidates):
        raise ValueError("Candidates must share the same placement objective inventory.")

    groups: dict[tuple[bool, int], dict[str, Candidate]] = {}
    for candidate in candidates:
        hard_count = candidate.score.hard_violation_count
        if type(hard_count) is not int or hard_count < 0:
            raise ValueError("Candidate hard violation count must be a non-negative integer.")
        hard_status = (hard_count == 0, hard_count)
        group = groups.setdefault(hard_status, {})
        if candidate.candidate_id in group:
            raise ValueError("Candidate IDs must be unique for Pareto ranking.")
        group[candidate.candidate_id] = candidate

    pareto_fronts: dict[str, int] = {}
    for group in groups.values():
        remaining = set(group)
        front = 1
        while remaining:
            nondominated = {
                candidate_id
                for candidate_id in sorted(remaining)
                if not any(
                    other_id != candidate_id
                    and _candidate_dominates(
                        group[other_id].score.objective_vector,
                        group[candidate_id].score.objective_vector,
                        objective_keys,
                    )
                    for other_id in sorted(remaining)
                )
            }
            if not nondominated:
                raise ValueError("Candidate Pareto comparison could not identify a front.")
            for candidate_id in nondominated:
                pareto_fronts[candidate_id] = front
            remaining.difference_update(nondominated)
            front += 1
    return pareto_fronts


def _candidate_dominates(
    left: Mapping[str, float],
    right: Mapping[str, float],
    objective_keys: Sequence[str],
) -> bool:
    """Use the same 1e-12 tolerance as the independent quality evaluator."""
    tolerance = 1e-12
    no_worse = all(
        left[key] <= right[key] + tolerance
        for key in objective_keys
    )
    strictly_better = any(
        left[key] < right[key] - tolerance
        for key in objective_keys
    )
    return no_worse and strictly_better


def _candidate_fractional_rank_scores(
    candidates: Sequence[Candidate],
    pareto_fronts: Mapping[str, int],
) -> dict[str, float]:
    """Rank candidates without mixing the different units of placement objectives."""
    if not candidates:
        return {}

    objective_keys = tuple(sorted(candidates[0].score.objective_vector))
    groups: dict[tuple[int, int], list[Candidate]] = {}
    for candidate in candidates:
        group_key = (
            candidate.score.hard_violation_count,
            pareto_fronts[candidate.candidate_id],
        )
        groups.setdefault(group_key, []).append(candidate)

    scores: dict[str, float] = {}
    for group in groups.values():
        candidate_count = len(group)
        rank_totals = {candidate.candidate_id: 0.0 for candidate in group}
        for objective_key in objective_keys:
            ordered = sorted(
                group,
                key=lambda candidate: (
                    candidate.score.objective_vector[objective_key],
                    candidate.candidate_id,
                ),
            )
            first = 0
            while first < candidate_count:
                value = ordered[first].score.objective_vector[objective_key]
                end = first + 1
                while (end < candidate_count
                       and abs(ordered[end].score.objective_vector[objective_key] - value) <= 1e-12):
                    end += 1
                normalized_rank = (
                    ((first + 1 + end) / 2 - 1) / (candidate_count - 1)
                    if candidate_count > 1
                    else 0.0
                )
                for candidate in ordered[first:end]:
                    rank_totals[candidate.candidate_id] += normalized_rank
                first = end
        objective_count = len(objective_keys)
        for candidate in group:
            scores[candidate.candidate_id] = rank_totals[candidate.candidate_id] / objective_count
    return scores


def _candidate_order(
    candidate: Candidate,
    config: OptimizerConfig,
    pareto_front: int = 1,
    fractional_rank_score: float = 0.0,
) -> tuple[Any, ...]:
    return (
        candidate.score.hard_violation_count,
        pareto_front,
        fractional_rank_score,
        _scalar_score(candidate.score.objective_vector, config),
        candidate.candidate_id,
    )


def _candidate_digest(problem:PlacementProblem,poses:Mapping[str,Pose],config:OptimizerConfig,
                      candidate_index:int, *, engine_version: str | None = None)->str:
    payload={
        "problem_id":problem.problem_id,"source_sha256":problem.source_sha256,
        "engine_id":ENGINE_ID,"engine_version":ENGINE_VERSION if engine_version is None else engine_version,
        "candidate_index":candidate_index,"seed":config.random_seed+candidate_index*104729,
        "poses":{key:{"x_mm":round(value.x_mm,6),"y_mm":round(value.y_mm,6),
                      "rotation":value.rotation,"side":value.side}
                 for key,value in sorted(poses.items())},
    }
    canonical=json.dumps(payload,sort_keys=True,separators=(",",":"),allow_nan=False).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _incremental_net_cost(component_id:str,pose:Pose,placed:Mapping[str,Pose],
                          incident_nets:Mapping[str,Sequence[Net]],
                          pad_lookup:Mapping[tuple[str,str],Pad])->float:
    total=0.0
    for net in incident_nets[component_id]:
        endpoints=[]
        for endpoint_component,pad_id in net.endpoints:
            if endpoint_component==component_id:
                pad=pad_lookup.get((endpoint_component,pad_id))
                if pad:endpoints.append(transform_point(Point(pad.local_x_mm,pad.local_y_mm),pose))
            elif endpoint_component in placed:
                pad=pad_lookup.get((endpoint_component,pad_id))
                if pad:endpoints.append(transform_point(Point(pad.local_x_mm,pad.local_y_mm),placed[endpoint_component]))
        if len(endpoints)>1:
            length=max(p.x_mm for p in endpoints)-min(p.x_mm for p in endpoints)+max(p.y_mm for p in endpoints)-min(p.y_mm for p in endpoints)
            total+=length*(0.25+0.75*net.criticality)
    return total


def _incremental_cluster_cost(component_id:str,pose:Pose,placed:Mapping[str,Pose],
                              neighbor_weights:Mapping[str,float])->float:
    """Return a criticality-weighted neighbor distance with a legacy zero-weight fallback."""
    neighbors = sorted(set(neighbor_weights) & set(placed))
    if not neighbors:
        return 0.0

    distances = {
        item: math.hypot(pose.x_mm - placed[item].x_mm, pose.y_mm - placed[item].y_mm)
        for item in neighbors
    }
    positive_weights = {
        item: max(0.0, neighbor_weights[item])
        for item in neighbors
    }
    total_weight = sum(positive_weights.values())
    if total_weight <= 0:
        # Zero or negative-only connectivity retains the legacy equal-neighbor cost.
        return sum(distances[item] for item in neighbors) / len(neighbors)

    return sum(positive_weights[item] * distances[item] for item in neighbors) / total_weight


def _incremental_relation_cost(
    component_id: str,
    pose: Pose,
    placed: Mapping[str, Pose],
    relations: Sequence[Relation],
    pad_lookup: Mapping[tuple[str, str], Pad],
) -> float:
    poses = {**placed, component_id: pose}
    total = 0.0
    for relation in relations:
        if any(item not in poses for item in relation.components):
            continue
        related_poses = [poses[item] for item in relation.components]
        if relation.kind == "same_side":
            total += float(len({item.side for item in related_poses}) > 1)
        elif relation.pad_groups:
            first_group, second_group = relation.pad_groups
            first_points = [
                transform_point(
                    Point(pad_lookup[endpoint].local_x_mm, pad_lookup[endpoint].local_y_mm),
                    poses[endpoint[0]],
                )
                for endpoint in first_group
            ]
            second_points = [
                transform_point(
                    Point(pad_lookup[endpoint].local_x_mm, pad_lookup[endpoint].local_y_mm),
                    poses[endpoint[0]],
                )
                for endpoint in second_group
            ]
            distance = min(
                math.hypot(left.x_mm - right.x_mm, left.y_mm - right.y_mm)
                for left, right in product(first_points, second_points)
            )
            total += relation.objective_weight * max(
                0.0, distance - relation.maximum_distance_mm
            )
        else:
            distance = max(
                math.hypot(left.x_mm - right.x_mm, left.y_mm - right.y_mm)
                for left, right in combinations(related_poses, 2)
            )
            total += relation.objective_weight * max(
                0.0, distance - relation.maximum_distance_mm
            )
    return total


def _compatible_outline_edges(problem, anchor, rotation, side):
    if anchor.local_segment is None or anchor.local_inward_normal is None:
        return ()
    local_start, local_end = anchor.local_segment
    origin_pose = Pose(0, 0, rotation, side)
    datum_start = transform_point(local_start, origin_pose)
    datum_end = transform_point(local_end, origin_pose)
    datum_dx, datum_dy = datum_end.x_mm - datum_start.x_mm, datum_end.y_mm - datum_start.y_mm
    datum_length = math.hypot(datum_dx, datum_dy)
    inward = _transformed_vector(anchor.local_inward_normal, origin_pose)
    outline_orientation = 1 if _signed_polygon_area(problem.board_outline) > 0 else -1
    result = []
    for index, (start, end) in enumerate(zip(
        problem.board_outline,
        (*problem.board_outline[1:], problem.board_outline[0]),
    )):
        edge_dx, edge_dy = end.x_mm - start.x_mm, end.y_mm - start.y_mm
        edge_length = math.hypot(edge_dx, edge_dy)
        if edge_length <= 1e-9 or edge_length + anchor.max_distance_mm < datum_length:
            continue
        if abs(datum_dx * edge_dy - datum_dy * edge_dx) > datum_length * edge_length * 1e-7:
            continue
        edge_inward = Point(
            -outline_orientation * edge_dy / edge_length,
            outline_orientation * edge_dx / edge_length,
        )
        if inward.x_mm * edge_inward.x_mm + inward.y_mm * edge_inward.y_mm < 1 - 1e-7:
            continue
        result.append((index, start, end, edge_length))
    return tuple(result)


def _outline_datum_seed_poses(problem, anchor, rotations, sides, pitch, variant):
    if anchor.status == "unknown" or anchor.local_segment is None:
        return ()
    local_start, local_end = anchor.local_segment
    local_center = Point(
        (local_start.x_mm + local_end.x_mm) / 2,
        (local_start.y_mm + local_end.y_mm) / 2,
    )
    datum_length = math.hypot(
        local_end.x_mm - local_start.x_mm,
        local_end.y_mm - local_start.y_mm,
    )
    result = []
    seen = set()
    for rotation in rotations:
        for side in sides:
            origin_pose = Pose(0, 0, rotation, side)
            local_center_world = transform_point(local_center, origin_pose)
            for _index, edge_start, edge_end, edge_length in _compatible_outline_edges(
                problem, anchor, rotation, side,
            ):
                edge_unit = Point(
                    (edge_end.x_mm - edge_start.x_mm) / edge_length,
                    (edge_end.y_mm - edge_start.y_mm) / edge_length,
                )
                available = max(0.0, edge_length - datum_length)
                step_count = max(1, math.ceil(available / pitch))
                offsets = {0.0, available}
                offsets.update(available * index / step_count for index in range(1, step_count))
                for offset in sorted(offsets):
                    target_distance = datum_length / 2 + offset
                    target_center = Point(
                        edge_start.x_mm + edge_unit.x_mm * target_distance,
                        edge_start.y_mm + edge_unit.y_mm * target_distance,
                    )
                    pose = Pose(
                        target_center.x_mm - local_center_world.x_mm,
                        target_center.y_mm - local_center_world.y_mm,
                        rotation,
                        side,
                    )
                    identity = (round(pose.x_mm, 6), round(pose.y_mm, 6), rotation, side)
                    if identity not in seen:
                        seen.add(identity)
                        result.append(pose)
    if variant % 2:
        result.reverse()
    return tuple(result)


def _snap_pose_to_outline_datum(problem, component, pose):
    anchors = tuple(
        anchor for anchor in problem.edge_anchors
        if anchor.hard and anchor.component_id == component.component_id and anchor.edge == "outline"
    )
    if len(anchors) != 1 or anchors[0].status == "unknown":
        return pose
    anchor = anchors[0]
    local_start, local_end = anchor.local_segment
    local_center = Point(
        (local_start.x_mm + local_end.x_mm) / 2,
        (local_start.y_mm + local_end.y_mm) / 2,
    )
    datum_length = math.hypot(
        local_end.x_mm - local_start.x_mm,
        local_end.y_mm - local_start.y_mm,
    )
    current_center = transform_point(local_center, pose)
    options = []
    for _index, edge_start, edge_end, edge_length in _compatible_outline_edges(
        problem, anchor, pose.rotation, pose.side,
    ):
        edge_unit = Point(
            (edge_end.x_mm - edge_start.x_mm) / edge_length,
            (edge_end.y_mm - edge_start.y_mm) / edge_length,
        )
        projection = (
            (current_center.x_mm - edge_start.x_mm) * edge_unit.x_mm
            + (current_center.y_mm - edge_start.y_mm) * edge_unit.y_mm
        )
        available = max(0.0, edge_length - datum_length)
        offset = min(available, max(0.0, projection - datum_length / 2))
        target_distance = datum_length / 2 + offset
        target_center = Point(
            edge_start.x_mm + edge_unit.x_mm * target_distance,
            edge_start.y_mm + edge_unit.y_mm * target_distance,
        )
        delta_x = target_center.x_mm - current_center.x_mm
        delta_y = target_center.y_mm - current_center.y_mm
        snapped = Pose(pose.x_mm + delta_x, pose.y_mm + delta_y, pose.rotation, pose.side)
        options.append((delta_x * delta_x + delta_y * delta_y, snapped))
    return min(options, key=lambda item: item[0])[1] if options else pose


def _single_pose_violations(problem:PlacementProblem,component:Component,pose:Pose,
                            placed:Mapping[str,Pose],placed_polygons:Mapping[str,Sequence[Point]],
                            edge_clearance_mm:float)->tuple[Violation,...]:
    geometry=problem.geometries[component.geometry_id]
    component_map=components_by_id(problem)
    polygon=transform_polygon(geometry.courtyard,pose)
    violations=[]
    outline_anchors = tuple(
        item for item in problem.edge_anchors
        if item.hard and item.component_id == component.component_id and item.edge == "outline"
    )
    datum = outline_anchors[0] if len(outline_anchors) == 1 else None
    datum_match = (
        _outline_edge_datum_match(problem, datum, pose)
        if datum is not None and datum.status != "unknown" else None
    )
    courtyard_fits = (
        _courtyard_respects_outline_datum(
            geometry.courtyard, pose, problem.board_outline, datum,
            datum_match, edge_clearance_mm,
        )
        if datum_match is not None else
        polygon_respects_edge_clearance(polygon, problem.board_outline, edge_clearance_mm)
    )
    if not courtyard_fits:
        violations.append(Violation("outside_board_or_edge_clearance",(component.component_id,),
                                    "Exact footprint courtyard violates the board boundary or edge clearance."))
    for keepout in problem.keepouts:
        if polygons_intersect(polygon,keepout.polygon) or (
            keepout.clearance_mm>0 and polygon_distance(polygon,keepout.polygon)<keepout.clearance_mm-1e-9
        ):
            violations.append(Violation("keepout_collision",(component.component_id,keepout.keepout_id),
                                        "Footprint courtyard violates a sourced keepout region."))
    for other_id,other_polygon in placed_polygons.items():
        required_gap=problem.minimum_component_gap_mm
        if polygons_intersect(polygon,other_polygon) or (
            required_gap>0 and polygon_distance(polygon,other_polygon)<required_gap-1e-9
        ):
            violations.append(Violation("component_collision",(component.component_id,other_id),
                                        "Exact footprint courtyards overlap or violate minimum gap."))
    if problem.minimum_hole_gap_mm is not None:
        moving_holes = _posed_holes(problem, component, pose)
        stationary_holes = [
            (hole.hole_id, "drill", hole.center, hole.drill_diameter_mm)
            for hole in problem.fixed_mechanical_holes
        ]
        for other_id, other_pose in placed.items():
            other_component = component_map[other_id]
            stationary_holes.extend(_posed_holes(problem, other_component, other_pose))
        for index, first_hole in enumerate(moving_holes):
            for second_hole in (*moving_holes[index + 1:], *stationary_holes):
                violation = _hole_gap_violation(problem.minimum_hole_gap_mm, first_hole, second_hole)
                if violation is not None:
                    violations.append(violation)
    if problem.minimum_hole_copper_clearance_mm is not None:
        violations.extend(_hole_to_copper_violations(
            problem,
            {**placed, component.component_id: pose},
            moving_component_id=component.component_id,
        ))
    violations.extend(_fixed_hole_surface_copper_keepout_violations(
        problem,
        {**placed, component.component_id: pose},
        moving_component_id=component.component_id,
    ))
    if problem.minimum_copper_edge_clearance_mm is not None:
        violations.extend(_pad_to_edge_violations(
            problem,
            {**placed, component.component_id: pose},
            moving_component_id=component.component_id,
        ))
    if problem.minimum_different_net_pad_clearance_mm is not None:
        violations.extend(_pad_to_pad_clearance_violations(
            problem,
            {**placed, component.component_id: pose},
            moving_component_id=component.component_id,
        ))
    for relation in problem.relations:
        if not relation.hard or component.component_id not in relation.components:
            continue
        if relation.status=="unknown":
            violations.append(Violation("unknown_hard_relation",(relation.relation_id,),
                                        "Unknown hard relation cannot be treated as satisfied."))
            continue
        other_poses=[placed[item] for item in relation.components
                     if item != component.component_id and item in placed]
        if not other_poses:
            continue
        # Check necessary conditions on the placed subset rather than waiting
        # for the last member. A later placement cannot shrink these distances
        # or undo a side mismatch, so rejecting this prefix loses no solution.
        if relation.kind=="near":
            related_poses=[pose,*other_poses]
            maximum=max(
                math.hypot(left.x_mm-right.x_mm,left.y_mm-right.y_mm)
                for index,left in enumerate(related_poses)
                for right in related_poses[index+1:]
            )
            if maximum>relation.maximum_distance_mm+1e-9:
                violations.append(Violation("hard_near_relation",(relation.relation_id,),
                                            f"Maximum relation distance is {maximum:.3f} mm."))
        elif relation.kind=="same_side" and any(other.side!=pose.side for other in other_poses):
            violations.append(Violation("hard_side_relation",(relation.relation_id,),
                                        "Related components are on different sides."))
    for anchor in problem.edge_anchors:
        if not anchor.hard or anchor.component_id!=component.component_id:
            continue
        if anchor.status=="unknown":
            violations.append(Violation("unknown_hard_edge_anchor",(anchor.anchor_id,),
                                        "Unknown hard edge anchor cannot be treated as satisfied."))
            continue
        if anchor.edge == "outline":
            if _outline_edge_datum_match(problem, anchor, pose) is None:
                violations.append(Violation(
                    "hard_outline_edge_datum", (anchor.anchor_id,),
                    "Footprint PCB-edge datum does not align to a compatible straight Edge.Cuts segment.",
                ))
            continue
        xmin,ymin,xmax,ymax=polygon_bounds(problem.board_outline)
        if anchor.edge=="left":distance=min(point.x_mm for point in polygon)-xmin
        elif anchor.edge=="right":distance=xmax-max(point.x_mm for point in polygon)
        elif anchor.edge=="top":distance=ymax-max(point.y_mm for point in polygon)
        else:distance=min(point.y_mm for point in polygon)-ymin
        if distance>anchor.max_distance_mm+1e-9:
            violations.append(Violation("hard_edge_anchor",(anchor.anchor_id,),
                                        f"Component edge distance is {distance:.3f} mm."))
    return tuple(violations)


def components_by_id(problem:PlacementProblem)->dict[str,Component]:
    return {component.component_id:component for component in problem.components}


def _hard_relation_violations(
    problem: PlacementProblem,
    poses: Mapping[str, Pose],
    moved_component_ids: set[str],
) -> tuple[Violation, ...]:
    violations = []
    for relation in problem.relations:
        if not relation.hard or not moved_component_ids.intersection(relation.components):
            continue
        if relation.status == "unknown":
            violations.append(Violation(
                "unknown_hard_relation", (relation.relation_id,),
                "Unknown hard relation cannot be treated as satisfied.",
            ))
            continue
        related_poses = [poses[component_id] for component_id in relation.components]
        if relation.kind == "near":
            maximum = max(
                math.hypot(left.x_mm - right.x_mm, left.y_mm - right.y_mm)
                for index, left in enumerate(related_poses)
                for right in related_poses[index + 1:]
            )
            if maximum > relation.maximum_distance_mm + 1e-9:
                violations.append(Violation(
                    "hard_near_relation", (relation.relation_id,),
                    f"Maximum relation distance is {maximum:.3f} mm.",
                ))
        elif relation.kind == "same_side" and len({pose.side for pose in related_poses}) != 1:
            violations.append(Violation(
                "hard_side_relation", (relation.relation_id,),
                "Related components are on different sides.",
            ))
    return tuple(violations)


def _posed_holes(problem: PlacementProblem, component: Component, pose: Pose):
    geometry = problem.geometries[component.geometry_id]
    return [
        (
            component.component_id,
            pad.primitive_id,
            transform_point(Point(pad.local_x_mm, pad.local_y_mm), pose),
            pad.hole_diameter_mm,
        )
        for pad in geometry.pads
        if pad.hole_diameter_mm is not None
        and not _is_bound_fixed_hole_pad(problem, component.component_id, pad.primitive_id)
    ]


def _is_bound_fixed_hole_pad(
    problem: PlacementProblem,
    component_id: str,
    pad_primitive_id: str,
) -> bool:
    return any(
        hole.component_id == component_id and hole.pad_primitive_id == pad_primitive_id
        for hole in problem.fixed_mechanical_holes
    )


def _hole_gap_violation(minimum_gap_mm: float, first_hole, second_hole) -> Violation | None:
    first_component, first_pad_id, first_center, first_diameter = first_hole
    second_component, second_pad_id, second_center, second_diameter = second_hole
    center_distance = math.hypot(
        first_center.x_mm - second_center.x_mm,
        first_center.y_mm - second_center.y_mm,
    )
    required_distance = (first_diameter + second_diameter) / 2 + minimum_gap_mm
    if center_distance >= required_distance - 1e-9:
        return None
    return Violation(
        "hole_clearance",
        (first_component, first_pad_id, second_component, second_pad_id),
        f"Hole center distance is {center_distance:.3f} mm, below "
        f"the sourced minimum {required_distance:.3f} mm.",
    )


def _hole_to_copper_violations(
    problem: PlacementProblem,
    poses: Mapping[str, Pose],
    *,
    moving_component_id: str | None = None,
) -> list[Violation]:
    clearance = problem.minimum_hole_copper_clearance_mm
    if clearance is None:
        return []
    component_by_id = components_by_id(problem)
    moving_geometry = (
        problem.geometries[component_by_id[moving_component_id].geometry_id]
        if moving_component_id is not None else None
    )
    moving_has_holes = bool(moving_geometry and any(
        pad.hole_diameter_mm is not None
        and not _is_bound_fixed_hole_pad(problem, moving_component_id, pad.primitive_id)
        for pad in moving_geometry.pads
    ))
    moving_has_copper = bool(moving_geometry and any(
        _pad_has_copper(pad) for pad in moving_geometry.pads
    ))
    holes = []
    copper_pads = []
    for component_id, pose in poses.items():
        component = component_by_id[component_id]
        geometry = problem.geometries[component.geometry_id]
        if moving_component_id is None:
            include_holes = True
            include_copper = True
        elif component_id == moving_component_id:
            include_holes = True
            include_copper = True
        else:
            include_holes = moving_has_copper
            include_copper = moving_has_holes
        for pad in geometry.pads:
            if (include_holes and pad.hole_diameter_mm is not None
                    and not _is_bound_fixed_hole_pad(problem, component_id, pad.primitive_id)):
                holes.append((
                    component_id,
                    pad.primitive_id,
                    _posed_hole_center(pad, pose),
                    pad.hole_diameter_mm,
                    pad.net_id,
                ))
            if include_copper and _pad_has_copper(pad):
                copper_pads.append((
                    component_id,
                    pad.primitive_id,
                    _pad_copper_polygon(pad, pose),
                    _cached_polygon_bounds(_pad_copper_polygon(pad, pose)),
                    pad.net_id,
                ))
    holes.extend(
        (hole.hole_id, "drill", hole.center, hole.drill_diameter_mm, None)
        for hole in problem.fixed_mechanical_holes
        if moving_component_id is None or moving_has_copper
    )
    violations = []
    if moving_component_id is None:
        pairs = (
            (hole, copper)
            for hole in holes
            for copper in copper_pads
        )
    else:
        moving_holes = [hole for hole in holes if hole[0] == moving_component_id]
        other_holes = [hole for hole in holes if hole[0] != moving_component_id]
        moving_copper = [pad for pad in copper_pads if pad[0] == moving_component_id]
        other_copper = [pad for pad in copper_pads if pad[0] != moving_component_id]
        pairs = chain(
            product(moving_holes, other_copper),
            product(other_holes, moving_copper),
        )
    for hole, copper in pairs:
        hole_component, hole_pad, center, diameter, hole_net = hole
        copper_component, copper_pad, polygon, polygon_bounds_value, copper_net = copper
        if (hole_component == copper_component and hole_pad == copper_pad) or (
            hole_net is not None and hole_net == copper_net
        ):
            continue
        required = diameter / 2 + clearance
        if _point_to_bounds_distance(center, polygon_bounds_value) >= required:
            continue
        distance = _point_to_polygon_distance(center, polygon, max_distance=required)
        if distance < required - 1e-9:
            violations.append(Violation(
                "hole_to_copper_clearance",
                (hole_component, hole_pad, copper_component, copper_pad),
                f"Hole-to-pad copper distance is {distance:.3f} mm, below "
                f"the sourced minimum {required:.3f} mm.",
            ))
    return violations


def _pad_has_copper(pad: Pad) -> bool:
    if pad.hole_diameter_mm is not None and pad.plated is False:
        return False
    if not pad.copper_layers:
        return True
    return any(layer.endswith(".Cu") for layer in pad.copper_layers)


def _pad_copper_layer_mapping_unknown(pad: Pad) -> bool:
    return not pad.copper_layers and not (
        pad.hole_diameter_mm is not None and pad.plated is False
    )


def _pad_may_intersect_copper_keepout(
    pad: Pad,
    pose: Pose,
    keepout: FixedMechanicalHole,
) -> bool:
    if "pads" not in keepout.surface_copper_keepout_disallow:
        return False
    if _pad_copper_layer_mapping_unknown(pad):
        return True
    layers = _effective_copper_layers(pad.copper_layers, pose.side)
    return "*.Cu" in layers or bool(layers & set(keepout.surface_copper_keepout_layers))


def _fixed_hole_surface_copper_keepout_violations(
    problem: PlacementProblem,
    poses: Mapping[str, Pose],
    *,
    moving_component_id: str | None = None,
) -> list[Violation]:
    violations = []
    fixed_holes = tuple(
        hole for hole in problem.fixed_mechanical_holes
        if hole.surface_copper_keepout_diameter_mm is not None
    )
    if not fixed_holes:
        return violations
    for component in problem.components:
        if moving_component_id is not None and component.component_id != moving_component_id:
            continue
        pose = poses.get(component.component_id)
        if pose is None:
            continue
        geometry = problem.geometries[component.geometry_id]
        for pad in geometry.pads:
            if not _pad_has_copper(pad):
                continue
            polygons = _pad_copper_primitive_polygons(pad, pose)
            for hole in fixed_holes:
                if not _pad_may_intersect_copper_keepout(pad, pose, hole):
                    continue
                keepout_radius = hole.surface_copper_keepout_diameter_mm / 2
                distance = min(
                    _point_to_polygon_distance(hole.center, polygon, max_distance=keepout_radius)
                    for polygon in polygons
                )
                if distance >= keepout_radius - 1e-9:
                    continue
                if _pad_copper_layer_mapping_unknown(pad):
                    violations.append(Violation(
                        "unknown_pad_copper_layer",
                        (hole.hole_id, component.component_id, pad.primitive_id),
                        "Pad copper-layer mapping is missing within a fixed mounting-hole surface-copper keepout.",
                    ))
                else:
                    violations.append(Violation(
                        "fixed_hole_surface_copper_keepout",
                        (hole.hole_id, component.component_id, pad.primitive_id),
                        "Surface copper Pad enters the source-defined mounting-hole keepout.",
                    ))
    return violations


@lru_cache(maxsize=100000)
def _pad_copper_polygon(pad: Pad, pose: Pose) -> tuple[Point, ...]:
    primitive_polygons = _pad_copper_primitive_polygons(pad, pose)
    if len(primitive_polygons) == 1:
        return primitive_polygons[0]
    points = sorted({point for polygon in primitive_polygons for point in polygon},
                    key=lambda point: (point.x_mm, point.y_mm))
    lower: list[Point] = []
    for point in points:
        while len(lower) >= 2 and _orientation(lower[-2], lower[-1], point) <= 1e-12:
            lower.pop()
        lower.append(point)
    upper: list[Point] = []
    for point in reversed(points):
        while len(upper) >= 2 and _orientation(upper[-2], upper[-1], point) <= 1e-12:
            upper.pop()
        upper.append(point)
    return tuple(lower[:-1] + upper[:-1])


def _pad_copper_primitive_polygons(pad: Pad, pose: Pose) -> tuple[tuple[Point, ...], ...]:
    local_rotation = math.radians(pad.local_rotation_degrees)
    local_polygons = (
        pad.custom_copper_polygons_local_mm
        if pad.shape == "custom" and pad.custom_copper_polygons_local_mm
        else (_pad_local_copper_boundary(pad),)
    )
    transformed = []
    for local_polygon in local_polygons:
        polygon = []
        for offset_x, offset_y in local_polygon:
            local_x = (
                pad.local_x_mm
                + offset_x * math.cos(local_rotation)
                - offset_y * math.sin(local_rotation)
            )
            local_y = (
                pad.local_y_mm
                + offset_x * math.sin(local_rotation)
                + offset_y * math.cos(local_rotation)
            )
            polygon.append(transform_point(Point(local_x, local_y), pose))
        transformed.append(tuple(polygon))
    return tuple(transformed)


def _pad_local_copper_boundary(pad: Pad) -> tuple[tuple[float, float], ...]:
    half_width, half_height = pad.width_mm / 2, pad.height_mm / 2
    if pad.shape in {"rect", "custom"}:
        return (
            (-half_width, -half_height),
            (half_width, -half_height),
            (half_width, half_height),
            (-half_width, half_height),
        )
    if pad.shape == "circle":
        segment_count = 24
        radius = half_width / math.cos(math.pi / segment_count)
        return tuple(
            (radius * math.cos(2 * math.pi * index / segment_count),
             radius * math.sin(2 * math.pi * index / segment_count))
            for index in range(segment_count)
        )
    if pad.shape == "custom":
        return (
            (-half_width, -half_height),
            (half_width, -half_height),
            (half_width, half_height),
            (-half_width, half_height),
        )

    segment_count = 8
    radius = min(half_width, half_height)
    tangent_radius = radius / math.cos(math.pi / (2 * segment_count))
    half_straight = abs(half_width - half_height)
    horizontal_major = half_width >= half_height
    points = []
    for center_x, angle_start in ((half_straight, -math.pi / 2), (-half_straight, math.pi / 2)):
        for index in range(segment_count + 1):
            angle = angle_start + math.pi * index / segment_count
            x = center_x + tangent_radius * math.cos(angle)
            y = tangent_radius * math.sin(angle)
            points.append((x, y) if horizontal_major else (-y, x))
    return tuple(points)


def _effective_copper_layers(layers: Sequence[str], side: str) -> set[str]:
    copper_layers = {layer for layer in layers if layer.endswith(".Cu")}
    if side != "bottom":
        return copper_layers
    return {
        {"F.Cu": "B.Cu", "B.Cu": "F.Cu"}.get(layer, layer)
        for layer in copper_layers
    }


def _copper_layers_overlap(
    first: Pad,
    first_pose: Pose,
    second: Pad,
    second_pose: Pose,
) -> bool:
    if (_pad_copper_layer_mapping_unknown(first)
            or _pad_copper_layer_mapping_unknown(second)):
        return True
    first_layers = _effective_copper_layers(first.copper_layers, first_pose.side)
    second_layers = _effective_copper_layers(second.copper_layers, second_pose.side)
    if not first_layers or not second_layers:
        return False
    if "*.Cu" in first_layers or "*.Cu" in second_layers:
        return True
    return bool(first_layers & second_layers)


def _pad_to_pad_clearance_violations(
    problem: PlacementProblem,
    poses: Mapping[str, Pose],
    *,
    moving_component_id: str | None = None,
) -> list[Violation]:
    clearance = problem.minimum_different_net_pad_clearance_mm
    if clearance is None:
        return []
    pads = []
    copper_geometry: dict[
        tuple[str, str], tuple[tuple[tuple[Point, ...], tuple[float, float, float, float]], ...]
    ] = {}
    for component in problem.components:
        pose = poses.get(component.component_id)
        if pose is None:
            continue
        for pad in problem.geometries[component.geometry_id].pads:
            if _pad_has_copper(pad):
                polygon_pairs = []
                for polygon in _pad_copper_primitive_polygons(pad, pose):
                    bounds = _cached_polygon_bounds(polygon)
                    polygon_pairs.append((polygon, bounds))
                copper_geometry[(component.component_id, pad.primitive_id)] = (
                    tuple(polygon_pairs)
                )
                pads.append((component, pad, pose))

    if moving_component_id is None:
        candidate_pairs = combinations(pads, 2)
    else:
        moving_pads = [row for row in pads if row[0].component_id == moving_component_id]
        stationary_pads = [row for row in pads if row[0].component_id != moving_component_id]
        candidate_pairs = chain(
            ((left, right) for left in moving_pads for right in stationary_pads),
            combinations(moving_pads, 2),
        )
    violations = []
    for left, right in candidate_pairs:
        first_component, first_pad, first_pose = left
        second_component, second_pad, second_pose = right
        if not _copper_layers_overlap(first_pad, first_pose, second_pad, second_pose):
            continue
        if (first_pad.net_id is not None and first_pad.net_id == second_pad.net_id):
            continue
        first_polygons = copper_geometry[(first_component.component_id, first_pad.primitive_id)]
        second_polygons = copper_geometry[(second_component.component_id, second_pad.primitive_id)]
        distances = [
            polygon_distance(first_polygon, second_polygon)
            for first_polygon, first_bounds in first_polygons
            for second_polygon, second_bounds in second_polygons
            if _polygon_bounds_distance(first_bounds, second_bounds) + 1e-9 < clearance
        ]
        if not distances:
            continue
        distance = min(distances)
        if distance + 1e-9 < clearance:
            if (_pad_copper_layer_mapping_unknown(first_pad)
                    or _pad_copper_layer_mapping_unknown(second_pad)):
                violations.append(Violation(
                    "unknown_pad_copper_layer",
                    (first_component.component_id, first_pad.primitive_id,
                     second_component.component_id, second_pad.primitive_id),
                    "Pad copper-layer mapping is missing for a different-net pair within the sourced clearance.",
                ))
                continue
            violations.append(Violation(
                "different_net_pad_clearance",
                (first_component.component_id, first_pad.primitive_id,
                 second_component.component_id, second_pad.primitive_id),
                f"Different-net copper pad distance is {distance:.3f} mm, below "
                f"the sourced minimum {clearance:.3f} mm.",
            ))
    return violations


def _pad_to_edge_violations(
    problem: PlacementProblem,
    poses: Mapping[str, Pose],
    *,
    moving_component_id: str | None = None,
) -> list[Violation]:
    clearance = problem.minimum_copper_edge_clearance_mm
    if clearance is None:
        return []
    violations = []
    for component in problem.components:
        if moving_component_id is not None and component.component_id != moving_component_id:
            continue
        pose = poses.get(component.component_id)
        if pose is None:
            continue
        geometry = problem.geometries[component.geometry_id]
        for pad in geometry.pads:
            if not _pad_has_copper(pad):
                continue
            for polygon in _pad_copper_primitive_polygons(pad, pose):
                if (not polygon_inside_polygon(polygon, problem.board_outline)
                        or _polygon_boundary_distance(polygon, problem.board_outline) + 1e-9 < clearance):
                    violations.append(Violation(
                        "copper_edge_clearance",
                        (component.component_id, pad.primitive_id),
                        f"Pad copper violates the sourced {clearance:.3f} mm board-edge clearance.",
                    ))
                    break
    return violations


def _polygon_boundary_distance(first: Sequence[Point], second: Sequence[Point]) -> float:
    first_edges = tuple(zip(first, (*first[1:], first[0])))
    second_edges = tuple(zip(second, (*second[1:], second[0])))
    return min(
        _segment_distance(start_a, end_a, start_b, end_b)
        for start_a, end_a in first_edges
        for start_b, end_b in second_edges
    )


def _polygon_bounds_distance(
    first: tuple[float, float, float, float],
    second: tuple[float, float, float, float],
) -> float:
    delta_x = max(first[0] - second[2], second[0] - first[2], 0.0)
    delta_y = max(first[1] - second[3], second[1] - first[3], 0.0)
    return math.hypot(delta_x, delta_y)


@lru_cache(maxsize=100000)
def _posed_hole_center(pad: Pad, pose: Pose) -> Point:
    return transform_point(Point(pad.local_x_mm, pad.local_y_mm), pose)


@lru_cache(maxsize=100000)
def _cached_polygon_bounds(polygon: tuple[Point, ...]) -> tuple[float, float, float, float]:
    return polygon_bounds(polygon)


def _point_to_bounds_distance(point: Point, bounds: tuple[float, float, float, float]) -> float:
    xmin, ymin, xmax, ymax = bounds
    delta_x = max(xmin - point.x_mm, 0.0, point.x_mm - xmax)
    delta_y = max(ymin - point.y_mm, 0.0, point.y_mm - ymax)
    return math.hypot(delta_x, delta_y)


def _point_to_polygon_distance(
    point: Point,
    polygon: Sequence[Point],
    *,
    max_distance: float | None = None,
) -> float:
    xmin, ymin, xmax, ymax = polygon_bounds(tuple(polygon))
    delta_x = max(xmin - point.x_mm, 0.0, point.x_mm - xmax)
    delta_y = max(ymin - point.y_mm, 0.0, point.y_mm - ymax)
    lower_bound = math.hypot(delta_x, delta_y)
    if max_distance is not None and lower_bound >= max_distance:
        return lower_bound
    if point_in_polygon(point, polygon):
        return 0.0
    return distance_to_polygon(point, polygon)


def _congestion_proxy(problem:PlacementProblem,poses:Mapping[str,Pose],grid_size_mm:float=5)->float:
    xmin,ymin,xmax,ymax=polygon_bounds(problem.board_outline)
    usage:dict[tuple[int,int],float]={}
    for net in problem.nets:
        points=[]
        for component_id,pad_id in net.endpoints:
            pose=poses.get(component_id)
            if pose is None:continue
            component=next(item for item in problem.components if item.component_id==component_id)
            pad=next((item for item in problem.geometries[component.geometry_id].pads if item.primitive_id==pad_id),None)
            if pad:points.append(transform_point(Point(pad.local_x_mm,pad.local_y_mm),pose))
        if len(points)<2:continue
        x0=max(0,int((min(p.x_mm for p in points)-xmin)/grid_size_mm));x1=max(0,int((max(p.x_mm for p in points)-xmin)/grid_size_mm))
        y0=max(0,int((min(p.y_mm for p in points)-ymin)/grid_size_mm));y1=max(0,int((max(p.y_mm for p in points)-ymin)/grid_size_mm))
        cells=max(1,(x1-x0+1)*(y1-y0+1))
        demand=0.5+0.5*net.criticality
        for x in range(x0,min(x1+1,int(math.ceil((xmax-xmin)/grid_size_mm))+1)):
            for y in range(y0,min(y1+1,int(math.ceil((ymax-ymin)/grid_size_mm))+1)):
                usage[(x,y)]=usage.get((x,y),0)+demand/cells
    if not usage:return 0.0
    overflow=sum(max(0,value-1.0)**2 for value in usage.values())
    return overflow+sum(value*value for value in usage.values())/len(usage)


def _rudy_wire_density_proxy(
    problem: PlacementProblem,
    pad_locations: Mapping[tuple[str, str], Point],
    minimum_box_dimension_mm: float = 0.25,
) -> float:
    """Estimate relative wire-density concentration from source-bound net HPWL boxes.

    Each connected net distributes its criticality-weighted HPWL over its endpoint
    bounding box. The integral of squared summed density is computed from exact
    pairwise box intersections, then normalized by Board area and total demand.
    This is a placement objective only, not a target-router capacity model.
    """
    if not math.isfinite(minimum_box_dimension_mm) or minimum_box_dimension_mm <= 0:
        raise ValueError("RUDY minimum box dimension must be positive millimeters.")
    boxes = []
    total_demand = 0.0
    for net in problem.nets:
        points = [pad_locations[endpoint] for endpoint in net.endpoints if endpoint in pad_locations]
        if len(points) < 2:
            continue
        minimum_x = min(point.x_mm for point in points)
        maximum_x = max(point.x_mm for point in points)
        minimum_y = min(point.y_mm for point in points)
        maximum_y = max(point.y_mm for point in points)
        hpwl = maximum_x - minimum_x + maximum_y - minimum_y
        demand = hpwl * (0.5 + 0.5 * net.criticality)
        if demand <= 0:
            continue
        width = max(maximum_x - minimum_x, minimum_box_dimension_mm)
        height = max(maximum_y - minimum_y, minimum_box_dimension_mm)
        center_x = (minimum_x + maximum_x) / 2
        center_y = (minimum_y + maximum_y) / 2
        box_minimum_x = center_x - width / 2
        box_minimum_y = center_y - height / 2
        boxes.append((box_minimum_x, box_minimum_y, box_minimum_x + width,
                      box_minimum_y + height, demand / (width * height)))
        total_demand += demand
    if not boxes or total_demand <= 0:
        return 0.0

    density_energy = _integrate_squared_box_density(boxes)

    board_area = max(polygon_area(problem.board_outline), 1e-12)
    return board_area * density_energy / (total_demand * total_demand)


def _integrate_squared_box_density(
    boxes: Sequence[tuple[float, float, float, float, float]],
) -> float:
    """Integrate squared constant-density rectangles with an x sweep and y segment tree."""
    if not boxes:
        return 0.0
    y_coordinates = sorted({coordinate for box in boxes for coordinate in (box[1], box[3])})
    y_indices = {coordinate: index for index, coordinate in enumerate(y_coordinates)}
    interval_count = len(y_coordinates) - 1
    if interval_count < 1:
        return 0.0

    events: dict[float, list[tuple[int, int, float]]] = {}
    for minimum_x, minimum_y, maximum_x, maximum_y, density in boxes:
        lower = y_indices[minimum_y]
        upper = y_indices[maximum_y]
        events.setdefault(minimum_x, []).append((lower, upper, density))
        events.setdefault(maximum_x, []).append((lower, upper, -density))

    node_count = 4 * interval_count + 4
    summed_density = [0.0] * node_count
    squared_density_integral = [0.0] * node_count
    lazy_density = [0.0] * node_count

    def apply(node: int, lower: int, upper: int, increment: float) -> None:
        interval_length = y_coordinates[upper] - y_coordinates[lower]
        previous_sum = summed_density[node]
        squared_density_integral[node] += (
            2 * increment * previous_sum + increment * increment * interval_length
        )
        summed_density[node] = previous_sum + increment * interval_length
        lazy_density[node] += increment

    def add_range(
        node: int,
        lower: int,
        upper: int,
        query_lower: int,
        query_upper: int,
        increment: float,
    ) -> None:
        if query_lower <= lower and upper <= query_upper:
            apply(node, lower, upper, increment)
            return
        midpoint = (lower + upper) // 2
        pending = lazy_density[node]
        if pending:
            apply(node * 2, lower, midpoint, pending)
            apply(node * 2 + 1, midpoint, upper, pending)
            lazy_density[node] = 0.0
        if query_lower < midpoint:
            add_range(node * 2, lower, midpoint, query_lower, query_upper, increment)
        if query_upper > midpoint:
            add_range(node * 2 + 1, midpoint, upper, query_lower, query_upper, increment)
        summed_density[node] = summed_density[node * 2] + summed_density[node * 2 + 1]
        squared_density_integral[node] = (
            squared_density_integral[node * 2] + squared_density_integral[node * 2 + 1]
        )

    integrated_energy = 0.0
    previous_x = min(events)
    for current_x in sorted(events):
        integrated_energy += squared_density_integral[1] * (current_x - previous_x)
        for lower, upper, increment in events[current_x]:
            add_range(1, 0, interval_count, lower, upper, increment)
        previous_x = current_x
    return integrated_energy


def _edge_access_cost(problem:PlacementProblem,poses:Mapping[str,Pose])->float:
    total=0.0
    for component in problem.components:
        if component.component_id not in poses:continue
        x=poses[component.component_id].x_mm;y=poses[component.component_id].y_mm
        if {"edge_access", "external_interface_candidate"} & set(component.functional_labels):
            total+=distance_to_polygon(Point(x, y), problem.board_outline)
    return total


def polygon_inside_polygon(inner:Sequence[Point],outer:Sequence[Point])->bool:
    if not inner or len(outer) < 3:
        return False
    if _is_convex_polygon(outer):
        vertices = _open_polygon(outer)
        orientation = 1 if _signed_polygon_area(vertices) > 0 else -1
        return all(
            orientation * _orientation(edge_start, edge_end, point) >= -1e-9
            for point in inner
            for edge_start, edge_end in zip(vertices, (*vertices[1:], vertices[0]))
        )
    if not all(point_in_polygon(point,outer) for point in inner):
        return False
    outer_edges=tuple(zip(outer,(*outer[1:],outer[0])))
    for left,right in zip(inner,(*inner[1:],inner[0])):
        for edge_start,edge_end in outer_edges:
            if _segments_intersect(left,right,edge_start,edge_end):
                if (_point_on_segment(left,edge_start,edge_end) and
                    _point_on_segment(right,edge_start,edge_end)):
                    continue
                midpoint=Point((left.x_mm+right.x_mm)/2,(left.y_mm+right.y_mm)/2)
                if not point_in_polygon(midpoint,outer):
                    return False
    return True


def polygon_respects_edge_clearance(
    inner: Sequence[Point],
    outer: Sequence[Point],
    clearance_mm: float,
) -> bool:
    if _is_convex_polygon(outer):
        vertices = _open_polygon(outer)
        orientation = 1 if _signed_polygon_area(vertices) > 0 else -1
        for point in inner:
            for edge_start, edge_end in zip(vertices, (*vertices[1:], vertices[0])):
                edge_length = math.hypot(
                    edge_end.x_mm - edge_start.x_mm,
                    edge_end.y_mm - edge_start.y_mm,
                )
                signed_distance = (
                    orientation * _orientation(edge_start, edge_end, point) / edge_length
                )
                if signed_distance + 1e-9 < clearance_mm:
                    return False
        return True
    return polygon_inside_polygon(inner, outer) and all(
        distance_to_polygon(point, outer) + 1e-9 >= clearance_mm
        for point in inner
    )


def _transformed_vector(vector: Point, pose: Pose) -> Point:
    origin = transform_point(Point(0, 0), pose)
    endpoint = transform_point(vector, pose)
    return Point(endpoint.x_mm - origin.x_mm, endpoint.y_mm - origin.y_mm)


def _outline_edge_datum_match(problem: PlacementProblem, anchor: EdgeAnchor, pose: Pose):
    if anchor.edge != "outline" or anchor.local_segment is None or anchor.local_inward_normal is None:
        return None
    local_start, local_end = anchor.local_segment
    datum_start = transform_point(local_start, pose)
    datum_end = transform_point(local_end, pose)
    datum_dx = datum_end.x_mm - datum_start.x_mm
    datum_dy = datum_end.y_mm - datum_start.y_mm
    datum_length = math.hypot(datum_dx, datum_dy)
    inward = _transformed_vector(anchor.local_inward_normal, pose)
    outline_orientation = 1 if _signed_polygon_area(problem.board_outline) > 0 else -1
    matches = []
    for index, (start, end) in enumerate(zip(
        problem.board_outline,
        (*problem.board_outline[1:], problem.board_outline[0]),
    )):
        edge_dx, edge_dy = end.x_mm - start.x_mm, end.y_mm - start.y_mm
        edge_length = math.hypot(edge_dx, edge_dy)
        if edge_length <= 1e-9 or edge_length + anchor.max_distance_mm < datum_length:
            continue
        if abs(datum_dx * edge_dy - datum_dy * edge_dx) > datum_length * edge_length * 1e-7:
            continue
        edge_inward = Point(
            -outline_orientation * edge_dy / edge_length,
            outline_orientation * edge_dx / edge_length,
        )
        if (inward.x_mm * edge_inward.x_mm + inward.y_mm * edge_inward.y_mm) < 1 - 1e-7:
            continue
        start_dx, start_dy = datum_start.x_mm - start.x_mm, datum_start.y_mm - start.y_mm
        end_dx, end_dy = datum_end.x_mm - start.x_mm, datum_end.y_mm - start.y_mm
        start_offset = (start_dx * edge_dx + start_dy * edge_dy) / edge_length
        end_offset = (end_dx * edge_dx + end_dy * edge_dy) / edge_length
        start_distance = abs(start_dx * edge_dy - start_dy * edge_dx) / edge_length
        end_distance = abs(end_dx * edge_dy - end_dy * edge_dx) / edge_length
        tolerance = anchor.max_distance_mm + 1e-9
        if (start_distance > tolerance or end_distance > tolerance
                or min(start_offset, end_offset) < -tolerance
                or max(start_offset, end_offset) > edge_length + tolerance
                or abs(abs(end_offset - start_offset) - datum_length) > 2 * tolerance + 1e-9):
            continue
        matches.append((index, start, end, datum_start, datum_end, edge_inward))
    if len(matches) != 1:
        return None
    return matches[0]


def _courtyard_respects_outline_datum(
    courtyard: Sequence[Point],
    pose: Pose,
    outline: Sequence[Point],
    anchor: EdgeAnchor,
    match,
    clearance_mm: float,
) -> bool:
    if match is None or anchor.local_segment is None or anchor.local_inward_normal is None:
        return False
    matched_index, edge_start, edge_end, datum_start, datum_end, inward = match
    datum_dx, datum_dy = datum_end.x_mm - datum_start.x_mm, datum_end.y_mm - datum_start.y_mm
    datum_length = math.hypot(datum_dx, datum_dy)
    datum_unit = Point(datum_dx / datum_length, datum_dy / datum_length)
    local_start, local_end = anchor.local_segment
    local_dx, local_dy = local_end.x_mm - local_start.x_mm, local_end.y_mm - local_start.y_mm
    local_length = math.hypot(local_dx, local_dy)
    local_unit = Point(local_dx / local_length, local_dy / local_length)
    outward_local = Point(-anchor.local_inward_normal.x_mm, -anchor.local_inward_normal.y_mm)
    max_overhang = max(
        0.0,
        *( (point.x_mm - local_start.x_mm) * outward_local.x_mm
            + (point.y_mm - local_start.y_mm) * outward_local.y_mm
            for point in courtyard ),
    )
    minimum_along = min(
        (point.x_mm - local_start.x_mm) * local_unit.x_mm
        + (point.y_mm - local_start.y_mm) * local_unit.y_mm
        for point in courtyard
    )
    maximum_along = max(
        (point.x_mm - local_start.x_mm) * local_unit.x_mm
        + (point.y_mm - local_start.y_mm) * local_unit.y_mm
        for point in courtyard
    )
    outward = Point(-inward.x_mm, -inward.y_mm)
    polygon = transform_polygon(courtyard, pose)
    samples = list(polygon)
    samples.extend(
        Point(left.x_mm * 0.75 + right.x_mm * 0.25,
              left.y_mm * 0.75 + right.y_mm * 0.25)
        for left, right in zip(polygon, (*polygon[1:], polygon[0]))
    )
    samples.extend(
        Point((left.x_mm + right.x_mm) / 2,
              (left.y_mm + right.y_mm) / 2)
        for left, right in zip(polygon, (*polygon[1:], polygon[0]))
    )
    samples.extend(
        Point(left.x_mm * 0.25 + right.x_mm * 0.75,
              left.y_mm * 0.25 + right.y_mm * 0.75)
        for left, right in zip(polygon, (*polygon[1:], polygon[0]))
    )
    outline_edges = tuple(zip(outline, (*outline[1:], outline[0])))
    for point in samples:
        if point_in_polygon(point, outline):
            if any(
                index != matched_index and _point_segment_distance(point, start, end) + 1e-9 < clearance_mm
                for index, (start, end) in enumerate(outline_edges)
            ):
                return False
            continue
        closest_index, closest_distance = min(
            ((index, _point_segment_distance(point, start, end))
             for index, (start, end) in enumerate(outline_edges)),
            key=lambda item: item[1],
        )
        if closest_index != matched_index:
            return False
        relative_x = point.x_mm - edge_start.x_mm
        relative_y = point.y_mm - edge_start.y_mm
        outward_distance = relative_x * outward.x_mm + relative_y * outward.y_mm
        along_datum = (
            (point.x_mm - datum_start.x_mm) * datum_unit.x_mm
            + (point.y_mm - datum_start.y_mm) * datum_unit.y_mm
        )
        if (outward_distance < -anchor.max_distance_mm - 1e-9
                or outward_distance > max_overhang + anchor.max_distance_mm + 1e-9
                or along_datum < minimum_along - anchor.max_distance_mm - 1e-9
                or along_datum > maximum_along + anchor.max_distance_mm + 1e-9
                or closest_distance > max_overhang + anchor.max_distance_mm + 1e-9):
            return False
    return True


@lru_cache(maxsize=8192)
def _is_convex_polygon(points: Sequence[Point]) -> bool:
    points = _open_polygon(points)
    if len(points) < 3:
        return False
    signs = {
        math.copysign(1, _orientation(points[index - 1], points[index], points[(index + 1) % len(points)]))
        for index in range(len(points))
        if abs(_orientation(points[index - 1], points[index], points[(index + 1) % len(points)])) > 1e-9
    }
    return len(signs) == 1


def _signed_polygon_area(points: Sequence[Point]) -> float:
    points = _open_polygon(points)
    return sum(
        left.x_mm * right.y_mm - right.x_mm * left.y_mm
        for left, right in zip(points, (*points[1:], points[0]))
    ) / 2


def _open_polygon(points: Sequence[Point]) -> tuple[Point, ...]:
    vertices = tuple(points)
    if len(vertices) > 3 and math.hypot(
        vertices[0].x_mm - vertices[-1].x_mm,
        vertices[0].y_mm - vertices[-1].y_mm,
    ) <= 1e-9:
        return vertices[:-1]
    return vertices


def _rotation_order(component:Component,variant:int)->tuple[int,...]:
    values=component.allowed_rotations
    offset=variant%len(values)
    return values[offset:]+values[:offset]


def _grid_values(minimum:float,maximum:float,step:float,offset:float)->list[float]:
    if minimum>maximum:return []
    start=minimum+offset
    values=[]
    while start>maximum:start-=step
    while start<minimum:start+=step
    value=start
    while value<=maximum+1e-9:
        values.append(min(maximum,value))
        value+=step
    if not values or values[-1]<maximum-1e-9:
        values.append(maximum)
    return values


def rng_tie(seed:int,reference:str,rotation:int,x:float,y:float)->int:
    raw=f"{seed}:{reference}:{rotation}:{x:.6f}:{y:.6f}".encode("utf-8")
    return int(hashlib.sha256(raw).hexdigest()[:8],16)


def transform_point(point:Point,pose:Pose)->Point:
    angle=math.radians(pose.rotation)
    x=point.x_mm*math.cos(angle)-point.y_mm*math.sin(angle)
    y=point.x_mm*math.sin(angle)+point.y_mm*math.cos(angle)
    if pose.side=="bottom":
        x=-x
    return Point(pose.x_mm+x,pose.y_mm+y)


def transform_polygon(points:Sequence[Point],pose:Pose)->tuple[Point,...]:
    return tuple(transform_point(point,pose) for point in points)


@lru_cache(maxsize=8192)
def polygon_bounds(points:Sequence[Point])->tuple[float,float,float,float]:
    return (min(point.x_mm for point in points),min(point.y_mm for point in points),
            max(point.x_mm for point in points),max(point.y_mm for point in points))


def polygon_area(points:Sequence[Point])->float:
    return abs(sum(left.x_mm*right.y_mm-right.x_mm*left.y_mm
                   for left,right in zip(points,(*points[1:],points[0]))))/2


def _validate_simple_polygon(points: Sequence[Point], label: str) -> None:
    vertices = list(points)
    if len(vertices) > 3 and math.hypot(
        vertices[0].x_mm - vertices[-1].x_mm,
        vertices[0].y_mm - vertices[-1].y_mm,
    ) <= 1e-9:
        vertices.pop()
    if len(vertices) < 3:
        raise ValueError(f"{label} requires at least three distinct vertices.")
    edge_count = len(vertices)
    for index, left in enumerate(vertices):
        right = vertices[(index + 1) % edge_count]
        if math.hypot(left.x_mm - right.x_mm, left.y_mm - right.y_mm) <= 1e-9:
            raise ValueError(f"{label} contains a zero-length edge.")
    for first_index, (first_start, first_end) in enumerate(
        zip(vertices, (*vertices[1:], vertices[0]))
    ):
        for second_index in range(first_index + 1, edge_count):
            if second_index in {first_index, (first_index + 1) % edge_count}:
                continue
            if first_index == 0 and second_index == edge_count - 1:
                continue
            second_start = vertices[second_index]
            second_end = vertices[(second_index + 1) % edge_count]
            if _segments_intersect(first_start, first_end, second_start, second_end):
                raise ValueError(f"{label} self-intersects.")
    if polygon_area(vertices) <= 1e-12:
        raise ValueError(f"{label} has zero area.")


def polygons_intersect(first:Sequence[Point],second:Sequence[Point])->bool:
    first_bounds = polygon_bounds(first)
    second_bounds = polygon_bounds(second)
    if (
        first_bounds[2] < second_bounds[0] - 1e-9
        or second_bounds[2] < first_bounds[0] - 1e-9
        or first_bounds[3] < second_bounds[1] - 1e-9
        or second_bounds[3] < first_bounds[1] - 1e-9
    ):
        return False
    if _is_convex_polygon(first) and _is_convex_polygon(second):
        return not _convex_polygons_separated(first, second)
    if any(_segments_intersect(left,right,other_left,other_right)
           for left,right in zip(first,(*first[1:],first[0]))
           for other_left,other_right in zip(second,(*second[1:],second[0]))):
        return True
    return point_in_polygon(first[0],second) or point_in_polygon(second[0],first)


def _convex_polygons_separated(first: Sequence[Point], second: Sequence[Point]) -> bool:
    for polygon in (first, second):
        for start, end in zip(polygon, (*polygon[1:], polygon[0])):
            axis_x = -(end.y_mm - start.y_mm)
            axis_y = end.x_mm - start.x_mm
            first_projection = [
                point.x_mm * axis_x + point.y_mm * axis_y for point in first
            ]
            second_projection = [
                point.x_mm * axis_x + point.y_mm * axis_y for point in second
            ]
            if (
                max(first_projection) < min(second_projection) - 1e-9
                or max(second_projection) < min(first_projection) - 1e-9
            ):
                return True
    return False


def polygon_distance(first:Sequence[Point],second:Sequence[Point])->float:
    if polygons_intersect(first,second):return 0.0
    return min(_segment_distance(a,b,c,d)
               for a,b in zip(first,(*first[1:],first[0]))
               for c,d in zip(second,(*second[1:],second[0])))


def distance_to_polygon(point:Point,polygon:Sequence[Point])->float:
    return min(_point_segment_distance(point,left,right)
               for left,right in zip(polygon,(*polygon[1:],polygon[0])))


def _segment_distance(a:Point,b:Point,c:Point,d:Point)->float:
    if _segments_intersect(a,b,c,d):return 0.0
    return min(_point_segment_distance(a,c,d),_point_segment_distance(b,c,d),
               _point_segment_distance(c,a,b),_point_segment_distance(d,a,b))


def _point_segment_distance(point:Point,left:Point,right:Point)->float:
    dx=right.x_mm-left.x_mm;dy=right.y_mm-left.y_mm
    length=dx*dx+dy*dy
    if length<=1e-18:return math.hypot(point.x_mm-left.x_mm,point.y_mm-left.y_mm)
    ratio=max(0.0,min(1.0,((point.x_mm-left.x_mm)*dx+(point.y_mm-left.y_mm)*dy)/length))
    return math.hypot(point.x_mm-(left.x_mm+ratio*dx),point.y_mm-(left.y_mm+ratio*dy))


def _point_on_segment(point:Point,left:Point,right:Point)->bool:
    return (_point_segment_distance(point,left,right)<=1e-9 and
            min(left.x_mm,right.x_mm)-1e-9<=point.x_mm<=max(left.x_mm,right.x_mm)+1e-9 and
            min(left.y_mm,right.y_mm)-1e-9<=point.y_mm<=max(left.y_mm,right.y_mm)+1e-9)


def _segments_intersect(a:Point,b:Point,c:Point,d:Point)->bool:
    o1=_orientation(a,b,c);o2=_orientation(a,b,d);o3=_orientation(c,d,a);o4=_orientation(c,d,b)
    if ((o1>0 and o2<0 or o1<0 and o2>0) and (o3>0 and o4<0 or o3<0 and o4>0)):
        return True
    return (_point_on_segment(c,a,b) or _point_on_segment(d,a,b) or
            _point_on_segment(a,c,d) or _point_on_segment(b,c,d))


def _orientation(a:Point,b:Point,c:Point)->float:
    return (b.x_mm-a.x_mm)*(c.y_mm-a.y_mm)-(b.y_mm-a.y_mm)*(c.x_mm-a.x_mm)
