#!/usr/bin/env python3
"""Run the independent placement optimizer from a provenance-bound JSON problem."""
from __future__ import annotations

import argparse
from dataclasses import fields, replace
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import tempfile
from typing import Any, Mapping

from tools.placement_engine import (
    Component,
    DifferentialPair,
    EdgeAnchor,
    Evidence,
    FixedMechanicalHole,
    FootprintGeometry,
    Keepout,
    Net,
    OptimizerConfig,
    Pad,
    PlacementProblem,
    Point,
    Pose,
    Relation,
    optimize_placement,
)


SCHEMA_VERSION = "pcb-placement-problem/1.6.0"
SUPPORTED_SCHEMA_VERSIONS = {
    "pcb-placement-problem/1.0.0",
    "pcb-placement-problem/1.1.0",
    "pcb-placement-problem/1.2.0",
    "pcb-placement-problem/1.3.0",
    "pcb-placement-problem/1.4.0",
    "pcb-placement-problem/1.5.0",
    SCHEMA_VERSION,
}


def read_problem(path: Path) -> tuple[PlacementProblem, OptimizerConfig]:
    return _read_problem_payload(json.loads(path.read_text(encoding="utf-8")))


def _read_problem_payload(payload: Any) -> tuple[PlacementProblem, OptimizerConfig]:
    if not isinstance(payload, dict) or payload.get("schema_version") not in SUPPORTED_SCHEMA_VERSIONS:
        raise ValueError(f"Input must use one of {sorted(SUPPORTED_SCHEMA_VERSIONS)!r}.")
    source = _mapping(payload.get("source"), "source")
    connectivity = _mapping(payload.get("connectivity"), "connectivity")
    hard_rules = _mapping(payload.get("hard_rules"), "hard_rules")
    constraints = _mapping(payload.get("constraints", {}), "constraints")
    geometries = [
        _read_geometry(row, index)
        for index, row in enumerate(_list(payload.get("geometries"), "geometries"))
    ]
    components = [
        _read_component(row, index)
        for index, row in enumerate(_list(payload.get("components"), "components"))
    ]
    nets = [
        _read_net(row, index)
        for index, row in enumerate(_list(payload.get("nets"), "nets"))
    ]
    keepouts = [
        _read_keepout(row, index)
        for index, row in enumerate(_list(constraints.get("keepouts", []), "constraints.keepouts"))
    ]
    fixed_mechanical_holes = [
        _read_fixed_mechanical_hole(row, index)
        for index, row in enumerate(
            _list(constraints.get("fixed_mechanical_holes", []), "constraints.fixed_mechanical_holes")
        )
    ]
    relations = [
        _read_relation(row, index)
        for index, row in enumerate(_list(constraints.get("relations", []), "constraints.relations"))
    ]
    differential_pairs = [
        _read_differential_pair(row, index)
        for index, row in enumerate(
            _list(constraints.get("differential_pairs", []), "constraints.differential_pairs")
        )
    ]
    edge_anchors = [
        _read_edge_anchor(row, index)
        for index, row in enumerate(
            _list(constraints.get("edge_anchors", []), "constraints.edge_anchors")
        )
    ]

    problem = PlacementProblem(
        problem_id=_text(payload.get("problem_id"), "problem_id"),
        source_project_id=_text(source.get("project_id"), "source.project_id"),
        source_board_id=_text(source.get("board_id"), "source.board_id"),
        source_sha256=_text(source.get("sha256"), "source.sha256"),
        unit=_text(payload.get("unit"), "unit"),
        board_outline=tuple(
            _point(row, f"board_outline_mm[{index}]")
            for index, row in enumerate(_list(payload.get("board_outline_mm"), "board_outline_mm"))
        ),
        outline_evidence=_read_evidence(payload.get("outline_evidence"), "outline_evidence"),
        components=tuple(components),
        geometries={item.geometry_id: item for item in geometries},
        nets=tuple(nets),
        differential_pairs=tuple(differential_pairs),
        keepouts=tuple(keepouts),
        fixed_mechanical_holes=tuple(fixed_mechanical_holes),
        relations=tuple(relations),
        minimum_component_gap_mm=_number(
            constraints.get("minimum_component_gap_mm", 0),
            "constraints.minimum_component_gap_mm",
        ),
        minimum_through_hole_diameter_mm=_optional_number(
            constraints.get("minimum_through_hole_diameter_mm"),
            "constraints.minimum_through_hole_diameter_mm",
        ),
        minimum_hole_gap_mm=_optional_number(
            constraints.get("minimum_hole_gap_mm"), "constraints.minimum_hole_gap_mm"
        ),
        minimum_hole_copper_clearance_mm=_optional_number(
            constraints.get("minimum_hole_copper_clearance_mm"),
            "constraints.minimum_hole_copper_clearance_mm",
        ),
        minimum_copper_edge_clearance_mm=_optional_number(
            constraints.get("minimum_copper_edge_clearance_mm"),
            "constraints.minimum_copper_edge_clearance_mm",
        ),
        minimum_different_net_pad_clearance_mm=_optional_number(
            constraints.get("minimum_different_net_pad_clearance_mm"),
            "constraints.minimum_different_net_pad_clearance_mm",
        ),
        connectivity_verified=_boolean(connectivity.get("verified"), "connectivity.verified"),
        connectivity_evidence=_read_evidence(connectivity.get("evidence"), "connectivity.evidence"),
        hard_rules_verified=_boolean(hard_rules.get("verified"), "hard_rules.verified"),
        hard_rules_evidence=_read_evidence(hard_rules.get("evidence"), "hard_rules.evidence"),
        unknown_hard_constraints=tuple(
            _text(value, f"constraints.unknown_hard_constraints[{index}]")
            for index, value in enumerate(
                _list(constraints.get("unknown_hard_constraints", []),
                      "constraints.unknown_hard_constraints")
            )
        ),
        edge_anchors=tuple(edge_anchors),
        functional_analysis=(
            _mapping(payload["functional_analysis"], "functional_analysis")
            if payload.get("functional_analysis") is not None else None
        ),
    )
    optimizer_values = _mapping(payload.get("optimizer", {}), "optimizer")
    allowed_config_keys = {item.name for item in fields(OptimizerConfig)}
    unknown_config_keys = set(optimizer_values) - allowed_config_keys
    if unknown_config_keys:
        raise ValueError(f"Unknown optimizer settings: {', '.join(sorted(unknown_config_keys))}.")
    config = OptimizerConfig(**optimizer_values)
    config.validate()
    problem.validate(exploratory=config.exploratory_only)
    return problem, config


def run(input_path: Path) -> dict[str, Any]:
    input_bytes = input_path.read_bytes()
    input_digest = hashlib.sha256(input_bytes).hexdigest()
    input_payload = json.loads(input_bytes.decode("utf-8"))
    problem, config = _read_problem_payload(input_payload)
    result = optimize_placement(problem, config)
    if hashlib.sha256(input_path.read_bytes()).hexdigest() != input_digest:
        raise ValueError("Normalized placement input changed during candidate optimization.")
    result["problem_input_schema_version"] = input_payload["schema_version"]
    result["problem_input_sha256"] = input_digest
    return result


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="Evidence-bound normalized placement problem JSON")
    parser.add_argument("--output", type=Path, help="Write a new result file instead of standard output")
    arguments = parser.parse_args(argv)
    result = run(arguments.input)
    serialized = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if arguments.output is None:
        sys.stdout.write(serialized)
        return 0

    _write_new_file(arguments.output, serialized)
    return 0


def _write_new_file(path: Path, content: str) -> None:
    if not path.parent.is_dir():
        raise ValueError(f"Output directory does not exist: {path.parent}")
    descriptor, temporary_path = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=path.parent,
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary_path, path)
    finally:
        Path(temporary_path).unlink(missing_ok=True)


def _read_geometry(value: Any, label: str) -> FootprintGeometry:
    row = _mapping(value, f"geometries[{label}]")
    return FootprintGeometry(
        geometry_id=_text(row.get("geometry_id"), f"{label}.geometry_id"),
        footprint_id=_text(row.get("footprint_id"), f"{label}.footprint_id"),
        courtyard=tuple(
            _point(point, f"{label}.courtyard[{index}]")
            for index, point in enumerate(_list(row.get("courtyard"), f"{label}.courtyard"))
        ),
        pads=tuple(
            _read_pad(pad, f"{label}.pads[{index}]")
            for index, pad in enumerate(_list(row.get("pads"), f"{label}.pads"))
        ),
        status=_text(row.get("status"), f"{label}.status"),
        evidence=_read_evidence(row.get("evidence"), f"{label}.evidence"),
    )


def _read_pad(value: Any, label: str) -> Pad:
    row = _mapping(value, label)
    shape = _text(row.get("shape"), f"{label}.shape")
    evidence = _read_evidence(row.get("evidence"), f"{label}.evidence")
    conservative = _boolean(
        row.get("geometry_is_conservative", shape == "custom"),
        f"{label}.geometry_is_conservative",
    )
    if shape == "custom" and "geometry_is_conservative" not in row and evidence.status == "observed":
        evidence = replace(evidence, status="derived")
    return Pad(
        primitive_id=_text(row.get("primitive_id"), f"{label}.primitive_id"),
        number=_optional_text(row.get("number"), f"{label}.number"),
        net_id=_optional_text(row.get("net_id"), f"{label}.net_id"),
        local_x_mm=_number(row.get("local_x_mm"), f"{label}.local_x_mm"),
        local_y_mm=_number(row.get("local_y_mm"), f"{label}.local_y_mm"),
        width_mm=_number(row.get("width_mm"), f"{label}.width_mm"),
        height_mm=_number(row.get("height_mm"), f"{label}.height_mm"),
        shape=shape,
        evidence=evidence,
        local_rotation_degrees=_number(
            row.get("local_rotation_degrees", 0), f"{label}.local_rotation_degrees"
        ),
        plated=_optional_boolean(row.get("plated"), f"{label}.plated"),
        hole_diameter_mm=_optional_number(
            row.get("hole_diameter_mm"), f"{label}.hole_diameter_mm"
        ),
        copper_layers=tuple(
            _text(layer, f"{label}.copper_layers[{index}]")
            for index, layer in enumerate(
                _list(row.get("copper_layers", []), f"{label}.copper_layers")
            )
        ),
        geometry_is_conservative=conservative,
        custom_copper_polygons_local_mm=tuple(
            tuple(
                _xy_pair(
                    point,
                    f"{label}.custom_copper_polygons_local_mm[{polygon_index}][{point_index}]",
                )
                for point_index, point in enumerate(
                    _list(polygon, f"{label}.custom_copper_polygons_local_mm[{polygon_index}]")
                )
            )
            for polygon_index, polygon in enumerate(
                _list(row.get("custom_copper_polygons_local_mm", []),
                      f"{label}.custom_copper_polygons_local_mm")
            )
        ),
    )


def _read_component(value: Any, label: str) -> Component:
    row = _mapping(value, label)
    fixed_pose = row.get("fixed_pose")
    return Component(
        component_id=_text(row.get("component_id"), f"{label}.component_id"),
        reference=_text(row.get("reference"), f"{label}.reference"),
        device_id=_optional_text(row.get("device_id"), f"{label}.device_id"),
        footprint_id=_text(row.get("footprint_id"), f"{label}.footprint_id"),
        geometry_id=_text(row.get("geometry_id"), f"{label}.geometry_id"),
        locked=_boolean(row.get("locked"), f"{label}.locked"),
        allowed_rotations=tuple(
            _integer(rotation, f"{label}.allowed_rotations[{index}]")
            for index, rotation in enumerate(
                _list(row.get("allowed_rotations"), f"{label}.allowed_rotations")
            )
        ),
        side=_text(row.get("side"), f"{label}.side"),
        functional_labels=tuple(
            _text(item, f"{label}.functional_labels[{index}]")
            for index, item in enumerate(
                _list(row.get("functional_labels", []), f"{label}.functional_labels")
            )
        ),
        functional_label_status=_text(
            row.get("functional_label_status", "unknown"), f"{label}.functional_label_status"
        ),
        functional_evidence=(
            _read_evidence(row.get("functional_evidence"), f"{label}.functional_evidence")
            if row.get("functional_evidence") is not None else None
        ),
        semantic_status=_text(row.get("semantic_status", "unknown"), f"{label}.semantic_status"),
        device_library_status=_text(
            row.get("device_library_status", "unknown"), f"{label}.device_library_status"
        ),
        footprint_library_status=_text(
            row.get("footprint_library_status", "unknown"), f"{label}.footprint_library_status"
        ),
        fixed_pose=_read_pose(fixed_pose, f"{label}.fixed_pose") if fixed_pose is not None else None,
        evidence=(
            _read_evidence(row.get("evidence"), f"{label}.evidence")
            if row.get("evidence") is not None else None
        ),
        physical_only=_boolean(row.get("physical_only", False), f"{label}.physical_only"),
        physical_classification_evidence=(
            _read_evidence(
                row.get("physical_classification_evidence"),
                f"{label}.physical_classification_evidence",
            )
            if row.get("physical_classification_evidence") is not None else None
        ),
    )


def _read_net(value: Any, label: str) -> Net:
    row = _mapping(value, label)
    return Net(
        net_id=_text(row.get("net_id"), f"{label}.net_id"),
        endpoints=_read_pad_endpoints(row.get("endpoints"), f"{label}.endpoints"),
        criticality=_number(row.get("criticality"), f"{label}.criticality"),
        status=_text(row.get("status"), f"{label}.status"),
        evidence=_read_evidence(row.get("evidence"), f"{label}.evidence"),
        criticality_status=_text(
            row.get("criticality_status", "unknown"), f"{label}.criticality_status"
        ),
    )


def _read_pad_endpoints(value: Any, label: str) -> tuple[tuple[str, str], ...]:
    endpoints = []
    for index, endpoint in enumerate(_list(value, label)):
        endpoint_label = f"{label}[{index}]"
        values = _list(endpoint, endpoint_label)
        if len(values) != 2:
            raise ValueError(f"{endpoint_label} must contain a component and pad ID.")
        endpoints.append((
            _text(values[0], f"{endpoint_label}[0]"),
            _text(values[1], f"{endpoint_label}[1]"),
        ))
    return tuple(endpoints)


def _read_keepout(value: Any, label: str) -> Keepout:
    row = _mapping(value, label)
    return Keepout(
        keepout_id=_text(row.get("keepout_id"), f"{label}.keepout_id"),
        polygon=tuple(
            _point(point, f"{label}.polygon[{index}]")
            for index, point in enumerate(_list(row.get("polygon"), f"{label}.polygon"))
        ),
        clearance_mm=_number(row.get("clearance_mm"), f"{label}.clearance_mm"),
        source=_read_evidence(row.get("source"), f"{label}.source"),
    )


def _read_fixed_mechanical_hole(value: Any, index: int) -> FixedMechanicalHole:
    label = f"constraints.fixed_mechanical_holes[{index}]"
    row = _mapping(value, label)
    return FixedMechanicalHole(
        hole_id=_text(row.get("hole_id"), f"{label}.hole_id"),
        center=_point(row.get("center_mm"), f"{label}.center_mm"),
        drill_diameter_mm=_number(row.get("drill_diameter_mm"), f"{label}.drill_diameter_mm"),
        evidence=_read_evidence(row.get("evidence"), f"{label}.evidence"),
        surface_copper_keepout_diameter_mm=_optional_number(
            row.get("surface_copper_keepout_diameter_mm"),
            f"{label}.surface_copper_keepout_diameter_mm",
        ),
        surface_copper_keepout_layers=tuple(
            _text(item, f"{label}.surface_copper_keepout_layers[{item_index}]")
            for item_index, item in enumerate(_list(
                row.get("surface_copper_keepout_layers", []),
                f"{label}.surface_copper_keepout_layers",
            ))
        ),
        surface_copper_keepout_disallow=tuple(
            _text(item, f"{label}.surface_copper_keepout_disallow[{item_index}]")
            for item_index, item in enumerate(_list(
                row.get("surface_copper_keepout_disallow", []),
                f"{label}.surface_copper_keepout_disallow",
            ))
        ),
        surface_copper_keepout_placement_enabled=(
            _optional_boolean(
                row.get("surface_copper_keepout_placement_enabled"),
                f"{label}.surface_copper_keepout_placement_enabled",
            )
        ),
        component_id=_optional_text(row.get("component_id"), f"{label}.component_id"),
        pad_primitive_id=_optional_text(
            row.get("pad_primitive_id"), f"{label}.pad_primitive_id"
        ),
    )


def _read_relation(value: Any, label: str) -> Relation:
    row = _mapping(value, label)
    return Relation(
        relation_id=_text(row.get("relation_id"), f"{label}.relation_id"),
        kind=_text(row.get("kind"), f"{label}.kind"),
        components=tuple(
            _text(item, f"{label}.components[{index}]")
            for index, item in enumerate(_list(row.get("components"), f"{label}.components"))
        ),
        maximum_distance_mm=_number(
            row.get("maximum_distance_mm"), f"{label}.maximum_distance_mm"
        ),
        hard=_boolean(row.get("hard"), f"{label}.hard"),
        status=_text(row.get("status"), f"{label}.status"),
        evidence=_read_evidence(row.get("evidence"), f"{label}.evidence"),
        rationale=tuple(
            _text(item, f"{label}.rationale[{index}]")
            for index, item in enumerate(
                _list(row.get("rationale", []), f"{label}.rationale")
            )
        ),
        supporting_net_ids=tuple(
            _text(item, f"{label}.supporting_net_ids[{index}]")
            for index, item in enumerate(
                _list(row.get("supporting_net_ids", []), f"{label}.supporting_net_ids")
            )
        ),
        pad_groups=tuple(
            _read_pad_endpoints(group, f"{label}.pad_groups[{index}]")
            for index, group in enumerate(_list(row.get("pad_groups", []), f"{label}.pad_groups"))
        ),
        objective_weight=_number(row.get("objective_weight", 1.0), f"{label}.objective_weight"),
    )


def _read_differential_pair(value: Any, label: str) -> DifferentialPair:
    row = _mapping(value, label)
    return DifferentialPair(
        pair_id=_text(row.get("pair_id"), f"{label}.pair_id"),
        positive_net_id=_text(row.get("positive_net_id"), f"{label}.positive_net_id"),
        negative_net_id=_text(row.get("negative_net_id"), f"{label}.negative_net_id"),
        trace_width_mm=_number(row.get("trace_width_mm"), f"{label}.trace_width_mm"),
        trace_gap_mm=_number(row.get("trace_gap_mm"), f"{label}.trace_gap_mm"),
        status=_text(row.get("status"), f"{label}.status"),
        pairing_evidence=_read_evidence(row.get("pairing_evidence"), f"{label}.pairing_evidence"),
        rule_evidence=_read_evidence(row.get("rule_evidence"), f"{label}.rule_evidence"),
    )


def _read_edge_anchor(value: Any, label: str) -> EdgeAnchor:
    row = _mapping(value, label)
    local_segment_value = row.get("local_segment_mm")
    local_segment = None
    if local_segment_value is not None:
        local_segment_rows = _list(local_segment_value, f"{label}.local_segment_mm")
        if len(local_segment_rows) != 2:
            raise ValueError(f"{label}.local_segment_mm must contain two endpoints.")
        local_segment = tuple(
            _point(item, f"{label}.local_segment_mm[{index}]")
            for index, item in enumerate(local_segment_rows)
        )
    local_inward_value = row.get("local_inward_normal")
    local_inward_normal = (
        _point(local_inward_value, f"{label}.local_inward_normal")
        if local_inward_value is not None else None
    )
    return EdgeAnchor(
        anchor_id=_text(row.get("anchor_id"), f"{label}.anchor_id"),
        component_id=_text(row.get("component_id"), f"{label}.component_id"),
        edge=_text(row.get("edge"), f"{label}.edge"),
        max_distance_mm=_number(row.get("max_distance_mm"), f"{label}.max_distance_mm"),
        hard=_boolean(row.get("hard"), f"{label}.hard"),
        status=_text(row.get("status"), f"{label}.status"),
        evidence=_read_evidence(row.get("evidence"), f"{label}.evidence"),
        local_segment=local_segment,
        local_inward_normal=local_inward_normal,
        supporting_evidence=tuple(
            _read_evidence(item, f"{label}.supporting_evidence[{index}]")
            for index, item in enumerate(_list(row.get("supporting_evidence", []), f"{label}.supporting_evidence"))
        ),
        manufacturer_part_number=(
            _text(row.get("manufacturer_part_number"), f"{label}.manufacturer_part_number")
            if row.get("manufacturer_part_number") is not None else None
        ),
        schematic_value=(
            _text(row.get("schematic_value"), f"{label}.schematic_value")
            if row.get("schematic_value") is not None else None
        ),
    )


def _read_pose(value: Any, label: str) -> Pose:
    row = _mapping(value, label)
    return Pose(
        x_mm=_number(row.get("x_mm"), f"{label}.x_mm"),
        y_mm=_number(row.get("y_mm"), f"{label}.y_mm"),
        rotation=_integer(row.get("rotation"), f"{label}.rotation"),
        side=_text(row.get("side"), f"{label}.side"),
    )


def _point(value: Any, label: str) -> Point:
    if isinstance(value, list) and len(value) == 2:
        return Point(_number(value[0], f"{label}[0]"), _number(value[1], f"{label}[1]"))
    row = _mapping(value, label)
    return Point(
        x_mm=_number(row.get("x_mm"), f"{label}.x_mm"),
        y_mm=_number(row.get("y_mm"), f"{label}.y_mm"),
    )


def _xy_pair(value: Any, label: str) -> tuple[float, float]:
    values = _list(value, label)
    if len(values) != 2:
        raise ValueError(f"{label} must contain exactly two coordinates.")
    return (
        _number(values[0], f"{label}[0]"),
        _number(values[1], f"{label}[1]"),
    )


def _read_evidence(value: Any, label: str) -> Evidence:
    row = _mapping(value, label)
    return Evidence(
        status=_text(row.get("status"), f"{label}.status"),
        source_id=_text(row.get("source_id"), f"{label}.source_id"),
        locator=_text(row.get("locator"), f"{label}.locator"),
        sha256=_optional_text(row.get("sha256"), f"{label}.sha256"),
    )


def _mapping(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object.")
    return value


def _list(value: Any, label: str) -> list[Any]:
    if not isinstance(value, list):
        raise ValueError(f"{label} must be a JSON array.")
    return value


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string.")
    return value


def _optional_text(value: Any, label: str) -> str | None:
    return None if value in (None, "") else _text(value, label)


def _number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{label} must be a finite number.")
    return float(value)


def _optional_number(value: Any, label: str) -> float | None:
    return None if value is None else _number(value, label)


def _integer(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{label} must be an integer.")
    return value


def _boolean(value: Any, label: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{label} must be true or false.")
    return value


def _optional_boolean(value: Any, label: str) -> bool | None:
    return None if value is None else _boolean(value, label)


if __name__ == "__main__":
    raise SystemExit(main())
