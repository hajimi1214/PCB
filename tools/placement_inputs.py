"""Build normalized placement input from verified KiCad challenge evidence."""
from __future__ import annotations

import copy
import hashlib
from fnmatch import fnmatchcase
import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

from tools.board_mechanics import extract_rp2040_reference_mechanical_geometry
from tools.circuit_understanding import infer_functional_roles, infer_soft_placement_relations


SCHEMA_VERSION = "pcb-placement-problem/1.6.0"


def add_source_fixed_mechanical_holes(
    problem: Mapping[str, Any],
    source_board_path: str | Path,
) -> dict[str, Any]:
    """Re-extract and attach fixed NPTH geometry from the exact source-board bytes."""
    if not isinstance(problem, Mapping):
        raise ValueError("Placement input must be an object.")
    if problem.get("schema_version") not in {
        "pcb-placement-problem/1.0.0", "pcb-placement-problem/1.1.0",
        "pcb-placement-problem/1.2.0", "pcb-placement-problem/1.3.0",
        "pcb-placement-problem/1.4.0", "pcb-placement-problem/1.5.0", SCHEMA_VERSION,
    }:
        raise ValueError("Fixed mechanical-hole overlay requires a supported placement input schema.")
    if not isinstance(source_board_path, (str, Path)):
        raise ValueError("A local source-board path is required for fixed-hole extraction.")
    try:
        mechanical_geometry = extract_rp2040_reference_mechanical_geometry(source_board_path)
    except (OSError, UnicodeError, ValueError) as exc:
        raise ValueError("Fixed mechanical holes could not be extracted from the source Board.") from exc
    if (mechanical_geometry.get("schema_version") != "pcb-mechanical-geometry/1.2.0"
            or mechanical_geometry.get("status") != "observed"
            or mechanical_geometry.get("units") != "mm"):
        raise ValueError("Mechanical geometry must be an observed millimeter artifact.")

    source = problem.get("source")
    outline_evidence = problem.get("outline_evidence")
    board_outline = problem.get("board_outline_mm")
    constraints = problem.get("constraints")
    artifact_source = mechanical_geometry.get("source")
    artifact_outline = mechanical_geometry.get("board_outline")
    holes = mechanical_geometry.get("mounting_holes")
    if (not isinstance(source, Mapping) or not isinstance(outline_evidence, Mapping)
            or not isinstance(board_outline, list) or not isinstance(constraints, Mapping)
            or not isinstance(artifact_source, Mapping) or not isinstance(artifact_outline, Mapping)
            or not isinstance(holes, list)):
        raise ValueError("Placement and mechanical artifacts lack the required source geometry fields.")
    board_sha256 = artifact_source.get("sha256")
    if (not _is_sha256(board_sha256)
            or source.get("board_id") != board_sha256
            or outline_evidence.get("sha256") != board_sha256):
        raise ValueError("Mechanical geometry must match the exact source Board and outline hashes.")
    if artifact_outline.get("sampled_polygon_mm") != board_outline:
        raise ValueError("Mechanical Edge.Cuts geometry must exactly match the placement board outline.")
    if artifact_source.get("scope") != (
        "KiCad Edge.Cuts, MH1-MH4 NPTH poses, and their F.Cu/B.Cu surface copper keepout zones"
    ):
        raise ValueError("Mechanical geometry artifact scope does not include the registered hole keepouts.")
    if constraints.get("fixed_mechanical_holes", []):
        raise ValueError("Placement input already contains fixed mechanical holes.")
    if len(holes) != 4:
        raise ValueError("The registered RP2040 mechanical source must provide exactly four NPTH holes.")

    expected_feature_ids = [f"mounting-hole-{index}" for index in range(1, 5)]
    expected_keepout_layers = ["F.Cu", "B.Cu"]
    expected_keepout_disallow = ["tracks", "vias", "pads", "copperpour", "footprints"]
    components = problem.get("components")
    geometries = problem.get("geometries")
    if not isinstance(components, list) or not isinstance(geometries, list):
        raise ValueError("Placement input must contain component and footprint geometry arrays.")
    result = copy.deepcopy(dict(problem))
    components = result["components"]
    geometries = result["geometries"]
    components_by_reference = _unique_index(components, "reference", "placement component")
    _unique_index(components, "component_id", "placement component")
    geometries_by_id = _unique_index(geometries, "geometry_id", "placement footprint geometry")
    fixed_holes = []
    bound_component_ids = set()
    bound_pad_ids = set()
    for index, (row, expected_feature_id) in enumerate(zip(holes, expected_feature_ids), start=1):
        if not isinstance(row, Mapping) or row.get("mechanical_feature_id") != expected_feature_id:
            raise ValueError("Mechanical hole inventory does not match the exact RP2040 source feature order.")
        if row.get("plating") != "non-plated-through-hole":
            raise ValueError("Only the observed non-plated mounting holes can enter this fixed-hole model.")
        center = row.get("center_mm")
        diameter = row.get("finished_hole_diameter_mm")
        keepout_diameter = row.get("surface_copper_keepout_diameter_mm")
        keepout_layers = row.get("surface_copper_keepout_layers")
        keepout_disallow = row.get("surface_copper_keepout_disallow")
        keepout_placement_enabled = row.get("surface_copper_keepout_placement_enabled")
        keepout_evidence = row.get("surface_copper_keepout_evidence")
        if (not isinstance(center, list) or len(center) != 2
                or any(not _is_finite_number(value) for value in center)
                or not _is_finite_number(diameter) or diameter <= 0
                or not _is_finite_number(keepout_diameter) or keepout_diameter <= 0):
            raise ValueError("Fixed mounting-hole centers, drill diameters and keepouts must be finite millimeter values.")
        if (keepout_layers != expected_keepout_layers
                or keepout_disallow != expected_keepout_disallow
                or keepout_placement_enabled is not False
                or not isinstance(keepout_evidence, Mapping)
                or keepout_evidence.get("status") != "observed"
                or keepout_evidence.get("source_id") != artifact_source.get("source_id")
                or keepout_evidence.get("sha256") != board_sha256
                or keepout_evidence.get("locator") != f"MH{index} Value/Description and embedded circular zone"):
            raise ValueError("The surface copper keepout must match the exact observed two-layer source zone.")
        component_reference = f"MH{index}"
        component = components_by_reference.get(component_reference)
        if not isinstance(component, Mapping) or component.get("physical_only") is not True:
            raise ValueError(f"Source mounting hole {component_reference} must map to its physical-only component.")
        component_id = component.get("component_id")
        geometry = geometries_by_id.get(component.get("geometry_id"))
        pads = geometry.get("pads") if isinstance(geometry, Mapping) else None
        if not isinstance(component_id, str) or not component_id or not isinstance(pads, list):
            raise ValueError(f"Source mounting hole {component_reference} has no exact component and Pad geometry.")
        matching_pads = [
            pad for pad in pads
            if isinstance(pad, Mapping)
            and pad.get("plated") is False
            and pad.get("hole_diameter_mm") is not None
        ]
        if len(matching_pads) != 1:
            raise ValueError(f"Source mounting hole {component_reference} must have exactly one NPTH Pad.")
        pad = matching_pads[0]
        pad_primitive_id = pad.get("primitive_id")
        if (not isinstance(pad_primitive_id, str) or not pad_primitive_id
                or component_id in bound_component_ids or pad_primitive_id in bound_pad_ids
                or pad.get("number") is not None
                or not _is_finite_number(pad.get("local_x_mm"))
                or not _is_finite_number(pad.get("local_y_mm"))
                or abs(float(pad["local_x_mm"])) > 1e-9
                or abs(float(pad["local_y_mm"])) > 1e-9
                or not _is_finite_number(pad.get("hole_diameter_mm"))
                or not math.isclose(float(pad["hole_diameter_mm"]), float(diameter), rel_tol=0.0, abs_tol=1e-9)):
            raise ValueError(
                f"Source mounting hole {component_reference} NPTH Pad must be unnumbered, centered at the footprint origin, and match the source drill."
            )
        bound_component_ids.add(component_id)
        bound_pad_ids.add(pad_primitive_id)
        source_rotation = row.get("rotation_degrees")
        source_layer = row.get("layer")
        if (not _is_finite_number(source_rotation)
                or source_rotation not in {0, 90, 180, 270}
                or source_layer not in {"F.Cu", "B.Cu"}):
            raise ValueError(f"Source mounting hole {component_reference} pose is unsupported by the placement engine.")
        fixed_side = "top" if source_layer == "F.Cu" else "bottom"
        component["locked"] = True
        component["side"] = fixed_side
        component["fixed_pose"] = {
            "x_mm": float(center[0]),
            "y_mm": float(center[1]),
            "rotation": int(source_rotation),
            "side": fixed_side,
        }
        fixed_holes.append({
            "hole_id": expected_feature_id,
            "center_mm": [float(center[0]), float(center[1])],
            "drill_diameter_mm": float(diameter),
            "source_rotation_degrees": int(source_rotation),
            "source_layer": source_layer,
            "component_id": component_id,
            "pad_primitive_id": pad_primitive_id,
            "surface_copper_keepout_diameter_mm": float(keepout_diameter),
            "surface_copper_keepout_layers": list(keepout_layers),
            "surface_copper_keepout_disallow": list(keepout_disallow),
            "surface_copper_keepout_placement_enabled": False,
            "evidence": {
                "status": "observed",
                "source_id": artifact_source.get("source_id"),
                "locator": f"RP2040 source MH{index} NPTH and outer-copper keepout",
                "sha256": board_sha256,
            },
        })

    result["schema_version"] = SCHEMA_VERSION
    result["constraints"]["fixed_mechanical_holes"] = fixed_holes
    unknown_hard_constraints = result["constraints"].setdefault("unknown_hard_constraints", [])
    if (not isinstance(unknown_hard_constraints, list)
            or any(not isinstance(item, str) or not item for item in unknown_hard_constraints)):
        raise ValueError("Unknown hard constraints must be a list of nonempty source/status descriptions.")
    internal_keepout_unknown = (
        "The source two-layer design does not establish mounting-hole copper keepouts on internal layers of the four-layer target."
    )
    if internal_keepout_unknown not in unknown_hard_constraints:
        unknown_hard_constraints.append(internal_keepout_unknown)
    canonical_holes = json.dumps(fixed_holes, sort_keys=True, separators=(",", ":"), allow_nan=False)
    result["problem_id"] = hashlib.sha256(
        f"{problem.get('problem_id')}:{board_sha256}:{canonical_holes}".encode("utf-8")
    ).hexdigest()[:24]
    return result


def add_schematic_placement_note_relations(
    problem: Mapping[str, Any],
    note_relations: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Add only source-bound soft schematic-note relations to a verified input."""
    if not isinstance(problem, Mapping):
        raise ValueError("Placement input must be an object.")
    if problem.get("schema_version") not in {
        "pcb-placement-problem/1.0.0", "pcb-placement-problem/1.1.0",
        "pcb-placement-problem/1.2.0", "pcb-placement-problem/1.3.0",
        "pcb-placement-problem/1.4.0", "pcb-placement-problem/1.5.0", SCHEMA_VERSION
    }:
        raise ValueError("Schematic-note overlay requires a supported placement input schema.")
    if not isinstance(note_relations, Sequence) or isinstance(note_relations, (str, bytes)):
        raise ValueError("Schematic-note relations must be a sequence of relation objects.")
    functional_analysis = problem.get("functional_analysis")
    constraints = problem.get("constraints")
    components = problem.get("components")
    geometries = problem.get("geometries")
    nets = problem.get("nets")
    if (not isinstance(functional_analysis, Mapping) or not isinstance(constraints, Mapping)
            or not isinstance(components, list) or not isinstance(geometries, list)
            or not isinstance(nets, list)):
        raise ValueError("Placement input lacks the verified inventories required for note relations.")
    schematic_sha256 = functional_analysis.get("source_schematic_sha256")
    if not _is_sha256(schematic_sha256):
        raise ValueError("Placement input does not identify its exact schematic source hash.")

    component_ids = {
        row.get("component_id") for row in components if isinstance(row, Mapping)
    }
    if len(component_ids) != len(components) or any(not isinstance(value, str) or not value for value in component_ids):
        raise ValueError("Placement component IDs must be present and unique.")
    net_ids = {row.get("net_id") for row in nets if isinstance(row, Mapping)}
    if len(net_ids) != len(nets) or any(not isinstance(value, str) or not value for value in net_ids):
        raise ValueError("Placement Net IDs must be present and unique.")
    endpoints_by_net = {}
    for net in nets:
        endpoints = net.get("endpoints")
        if not isinstance(endpoints, list):
            raise ValueError("Placement Net endpoints must be lists.")
        endpoints_by_net[net["net_id"]] = {
            (endpoint[0], endpoint[1])
            for endpoint in endpoints
            if isinstance(endpoint, list) and len(endpoint) == 2
        }
    pad_ids_by_component: dict[str, set[str]] = {}
    for component in components:
        geometry_id = component.get("geometry_id")
        matching_geometries = [
            row for row in geometries
            if isinstance(row, Mapping) and row.get("geometry_id") == geometry_id
        ]
        if len(matching_geometries) != 1:
            raise ValueError("Every component must bind to one exact footprint geometry.")
        pad_ids = {
            row.get("primitive_id")
            for row in matching_geometries[0].get("pads", [])
            if isinstance(row, Mapping)
        }
        if len(pad_ids) != len(matching_geometries[0].get("pads", [])):
            raise ValueError("Footprint physical Pad IDs must be present and unique.")
        pad_ids_by_component[component["component_id"]] = pad_ids

    result = copy.deepcopy(dict(problem))
    existing_relations = result["constraints"].get("relations")
    if not isinstance(existing_relations, list):
        raise ValueError("Placement constraints must contain a relation list.")
    known_relation_ids = {
        row.get("relation_id") for row in existing_relations if isinstance(row, Mapping)
    }
    if len(known_relation_ids) != len(existing_relations):
        raise ValueError("Existing placement relation IDs must be unique.")

    additions = []
    for index, source in enumerate(note_relations):
        if not isinstance(source, Mapping):
            raise ValueError(f"Schematic-note relation {index} must be an object.")
        relation = copy.deepcopy(dict(source))
        relation_id = relation.get("relation_id")
        relation_components = relation.get("components")
        evidence = relation.get("evidence")
        source_note = relation.get("source_note")
        if (not isinstance(relation_id, str) or not relation_id.startswith("placement-note:")
                or relation_id in known_relation_ids):
            raise ValueError(f"Schematic-note relation {index} has a missing or duplicate identity.")
        if relation.get("kind") != "near" or relation.get("hard") is not False:
            raise ValueError("Schematic-note relations must remain soft proximity relations.")
        if (not isinstance(relation_components, list) or len(relation_components) < 2
                or any(not isinstance(item, str) for item in relation_components)
                or len(set(relation_components)) != len(relation_components)
                or any(item not in component_ids for item in relation_components)):
            raise ValueError(f"Schematic-note relation {relation_id} has invalid component identities.")
        maximum_distance = relation.get("maximum_distance_mm")
        if (type(maximum_distance) not in {int, float}
                or not math.isfinite(maximum_distance) or maximum_distance < 0):
            raise ValueError(f"Schematic-note relation {relation_id} has an invalid distance heuristic.")
        if (not isinstance(evidence, Mapping) or evidence.get("status") != "observed"
                or evidence.get("sha256") != schematic_sha256):
            raise ValueError(f"Schematic-note relation {relation_id} is not bound to the input schematic.")
        if (not isinstance(source_note, Mapping) or not isinstance(source_note.get("note_id"), str)
                or not source_note["note_id"] or not isinstance(source_note.get("text"), str)
                or not source_note["text"].strip()):
            raise ValueError(f"Schematic-note relation {relation_id} lacks its source note identity and text.")
        supporting_net_ids = relation.get("supporting_net_ids", [])
        if (not isinstance(supporting_net_ids, list)
                or any(item not in net_ids for item in supporting_net_ids)):
            raise ValueError(f"Schematic-note relation {relation_id} references an unknown Net.")
        pad_groups = relation.get("pad_groups", [])
        if not isinstance(pad_groups, list):
            raise ValueError(f"Schematic-note relation {relation_id} has invalid physical Pad groups.")
        for group in pad_groups:
            if not isinstance(group, list) or not group:
                raise ValueError(f"Schematic-note relation {relation_id} contains an empty Pad group.")
            for endpoint in group:
                if (not isinstance(endpoint, list) or len(endpoint) != 2
                        or endpoint[0] not in relation_components
                        or endpoint[1] not in pad_ids_by_component.get(endpoint[0], set())):
                    raise ValueError(f"Schematic-note relation {relation_id} references an unknown physical Pad.")
                if supporting_net_ids and not any(
                    (endpoint[0], endpoint[1]) in endpoints_by_net[net_id]
                    for net_id in supporting_net_ids
                ):
                    raise ValueError(
                        f"Schematic-note relation {relation_id} binds a physical Pad outside its supporting Nets."
                    )
        known_relation_ids.add(relation_id)
        additions.append(relation)

    result["constraints"]["relations"].extend(additions)
    overlay_digest = hashlib.sha256(json.dumps(
        additions, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")).hexdigest()
    result["problem_id"] = hashlib.sha256(
        f"{problem.get('problem_id')}:{schematic_sha256}:{overlay_digest}".encode("utf-8")
    ).hexdigest()[:24]
    return result


def bind_soft_relations_to_exact_pin_groups(
    problem: Mapping[str, Any],
    pin_relations: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Refine existing soft relations to exact schematic Pin and physical Pad groups."""
    if not isinstance(problem, Mapping):
        raise ValueError("Placement input must be an object.")
    if problem.get("schema_version") not in {
        "pcb-placement-problem/1.0.0", "pcb-placement-problem/1.1.0",
        "pcb-placement-problem/1.2.0", "pcb-placement-problem/1.3.0",
        "pcb-placement-problem/1.4.0", SCHEMA_VERSION
    }:
        raise ValueError("Pin-group relation binding requires a supported placement input schema.")
    if not isinstance(pin_relations, Sequence) or isinstance(pin_relations, (str, bytes)):
        raise ValueError("Pin-group relation bindings must be a sequence.")
    constraints = problem.get("constraints")
    components = problem.get("components")
    geometries = problem.get("geometries")
    nets = problem.get("nets")
    if (not isinstance(constraints, Mapping) or not isinstance(components, list)
            or not isinstance(geometries, list) or not isinstance(nets, list)):
        raise ValueError("Placement input lacks the exact component, geometry, and Net inventories.")
    relations = constraints.get("relations")
    if not isinstance(relations, list):
        raise ValueError("Placement input has no relation inventory.")

    component_by_reference = {
        component.get("reference"): component
        for component in components
        if isinstance(component, Mapping) and isinstance(component.get("reference"), str)
    }
    if len(component_by_reference) != len(components):
        raise ValueError("Placement component references must be present and unique.")
    component_id_by_reference = {
        reference: component["component_id"]
        for reference, component in component_by_reference.items()
    }
    geometry_by_id = {
        geometry.get("geometry_id"): geometry
        for geometry in geometries
        if isinstance(geometry, Mapping) and isinstance(geometry.get("geometry_id"), str)
    }
    if len(geometry_by_id) != len(geometries):
        raise ValueError("Placement geometry identities must be present and unique.")
    net_by_id = {
        net.get("net_id"): net
        for net in nets
        if isinstance(net, Mapping) and isinstance(net.get("net_id"), str)
    }
    if len(net_by_id) != len(nets):
        raise ValueError("Placement Net identities must be present and unique.")
    endpoint_net = {}
    for net_id, net in net_by_id.items():
        endpoints = net.get("endpoints")
        if not isinstance(endpoints, list):
            raise ValueError("Physical Net endpoint inventory must be a list.")
        for endpoint in endpoints:
            if (not isinstance(endpoint, list) or len(endpoint) != 2
                    or tuple(endpoint) in endpoint_net):
                raise ValueError("Physical Net endpoints must be exact and belong to one Net.")
            endpoint_net[tuple(endpoint)] = net_id

    existing_by_id = {}
    for index, relation in enumerate(relations):
        if not isinstance(relation, Mapping):
            raise ValueError(f"Placement relation {index} must be an object.")
        relation_id = relation.get("relation_id")
        if not isinstance(relation_id, str) or not relation_id or relation_id in existing_by_id:
            raise ValueError("Placement relation identities must be present and unique.")
        existing_by_id[relation_id] = relation

    updated_by_id = {}
    for index, refinement in enumerate(pin_relations):
        if not isinstance(refinement, Mapping):
            raise ValueError(f"Pin-group relation {index} must be an object.")
        relation_id = refinement.get("relation_id")
        existing = existing_by_id.get(relation_id)
        if (not isinstance(relation_id, str) or existing is None
                or not relation_id.startswith("placement-note:")
                or relation_id in updated_by_id):
            raise ValueError("Pin-group binding must update one existing schematic-note relation.")
        refinement_references = refinement.get("components")
        if (not isinstance(refinement_references, list)
                or [component_id_by_reference.get(reference) for reference in refinement_references]
                != existing.get("components")):
            raise ValueError(f"Schematic-note relation {relation_id} changed component identities.")
        if (existing.get("kind") != "near" or existing.get("hard") is not False
                or refinement.get("kind") != "near" or refinement.get("hard") is not False
                or existing.get("source_note") != refinement.get("source_note")
                or not _same_source_evidence(existing.get("evidence"), refinement.get("evidence"))):
            raise ValueError(f"Schematic-note relation {relation_id} changed identity or hard status.")
        source_hash = existing.get("evidence", {}).get("sha256")
        functional = problem.get("functional_analysis")
        expected_hash = functional.get("source_schematic_sha256") if isinstance(functional, Mapping) else None
        if source_hash != expected_hash or not _is_sha256(source_hash):
            raise ValueError(f"Schematic-note relation {relation_id} is not bound to the input schematic.")
        components_for_relation = existing.get("components")
        references_for_relation = set(refinement_references)
        pin_groups = refinement.get("pin_groups")
        supporting_net_ids = refinement.get("shared_net_ids")
        if (not isinstance(components_for_relation, list) or len(components_for_relation) != 2
                or not isinstance(pin_groups, list) or len(pin_groups) != 2
                or not isinstance(supporting_net_ids, list) or len(supporting_net_ids) != 1
                or supporting_net_ids[0] not in net_by_id
                or refinement.get("supporting_net_ids", supporting_net_ids) != supporting_net_ids):
            raise ValueError(f"Schematic-note relation {relation_id} needs two exact Pin groups on one Net.")

        physical_pad_groups = []
        for group_index, pin_group in enumerate(pin_groups):
            if not isinstance(pin_group, list) or len(pin_group) != 1:
                raise ValueError(f"Schematic-note relation {relation_id} requires one exact Pin per side.")
            pin_identity = pin_group[0]
            if (not isinstance(pin_identity, (list, tuple)) or len(pin_identity) != 2
                    or pin_identity[0] not in references_for_relation):
                raise ValueError(f"Schematic-note relation {relation_id} has an invalid Pin identity.")
            reference, pin_number = pin_identity
            component = component_by_reference.get(reference)
            if component is None:
                raise ValueError(f"Schematic-note relation {relation_id} references an unknown component.")
            geometry = geometry_by_id.get(component.get("geometry_id"))
            if geometry is None or not isinstance(geometry.get("pads"), list):
                raise ValueError(f"Schematic-note relation {relation_id} lacks exact physical Pads.")
            matching_pads = [
                pad for pad in geometry["pads"]
                if isinstance(pad, Mapping) and pad.get("number") == pin_number
            ]
            pad_endpoints = [
                [component["component_id"], pad["primitive_id"]]
                for pad in matching_pads
                if isinstance(pad.get("primitive_id"), str)
            ]
            net_id = supporting_net_ids[0]
            if (not pad_endpoints or any(endpoint_net.get(tuple(endpoint)) != net_id
                                         for endpoint in pad_endpoints)):
                raise ValueError(
                    f"Schematic-note relation {relation_id} Pin {reference}/{pin_number} "
                    "does not map exclusively to its exact supporting physical Net."
                )
            physical_pad_groups.append(pad_endpoints)
        if references_for_relation != {
            pin_group[0][0] for pin_group in pin_groups
        }:
            raise ValueError(f"Schematic-note relation {relation_id} Pin groups must cover both components.")
        updated = copy.deepcopy(dict(existing))
        updated["maximum_distance_mm"] = 0.0
        updated["shared_net_ids"] = list(supporting_net_ids)
        updated["supporting_net_ids"] = list(supporting_net_ids)
        updated["pad_groups"] = physical_pad_groups
        objective_weight = refinement.get("objective_weight")
        if objective_weight is not None:
            if (type(objective_weight) not in {int, float} or not math.isfinite(objective_weight)
                    or objective_weight <= 0):
                raise ValueError(f"Schematic-note relation {relation_id} objective weight must be positive and finite.")
            updated["objective_weight"] = float(objective_weight)
        updated_by_id[relation_id] = updated

    if not updated_by_id:
        raise ValueError("At least one exact Pin-group relation refinement is required.")
    result = copy.deepcopy(dict(problem))
    if any("objective_weight" in refinement for refinement in pin_relations):
        result["schema_version"] = SCHEMA_VERSION
    result["constraints"]["relations"] = [
        updated_by_id.get(relation["relation_id"], relation)
        for relation in result["constraints"]["relations"]
    ]
    refinement_digest = hashlib.sha256(json.dumps(
        list(updated_by_id.values()), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")).hexdigest()
    result["problem_id"] = hashlib.sha256(
        f"{problem.get('problem_id')}:{expected_hash}:{refinement_digest}".encode("utf-8")
    ).hexdigest()[:24]
    return result


def apply_single_sided_top_policy(problem: Mapping[str, Any]) -> dict[str, Any]:
    """Return a placement input constrained to top-side component assembly."""
    if not isinstance(problem, Mapping):
        raise ValueError("Placement input must be an object.")
    if problem.get("schema_version") not in {
        "pcb-placement-problem/1.0.0", "pcb-placement-problem/1.1.0",
        "pcb-placement-problem/1.2.0", "pcb-placement-problem/1.3.0",
        "pcb-placement-problem/1.4.0", SCHEMA_VERSION
    }:
        raise ValueError("Single-sided policy requires a supported placement input schema.")
    components = problem.get("components")
    constraints = problem.get("constraints")
    if not isinstance(components, list) or not isinstance(constraints, Mapping):
        raise ValueError("Placement input must contain component and constraint records.")

    result = copy.deepcopy(dict(problem))
    for component in result["components"]:
        if not isinstance(component, dict):
            raise ValueError("Placement components must be objects.")
        fixed_pose = component.get("fixed_pose")
        if isinstance(fixed_pose, Mapping) and fixed_pose.get("side") != "top":
            raise ValueError("A fixed component pose conflicts with the top-side-only policy.")
        component["side"] = "top"

    unknown_constraints = result["constraints"].get("unknown_hard_constraints")
    if not isinstance(unknown_constraints, list):
        raise ValueError("Unknown hard constraints must be a list.")
    residual_constraints = []
    for item in unknown_constraints:
        if not isinstance(item, str):
            raise ValueError("Unknown hard constraint entries must be strings.")
        prefix = "Backside assembly capability, "
        if item.startswith(prefix):
            item = item[len(prefix):]
        if item:
            residual_constraints.append(item)
    result["constraints"]["unknown_hard_constraints"] = residual_constraints
    result["placement_policy"] = {
        "assembly_side": "top_only",
        "status": "selected_policy",
        "rationale": "Constrain component placement to the top side without relying on backside assembly capability.",
    }
    return result


def build_kicad_placement_input(
    schematic: Mapping[str, Any],
    footprints: Sequence[Mapping[str, Any]],
    outline: Mapping[str, Any],
    comparison: Mapping[str, Any],
    library_inventory: Mapping[str, Any],
    native_identity_crosswalk: Mapping[str, Any] | None = None,
    functional_analysis: Mapping[str, Any] | None = None,
    kicad_design_rules: Mapping[str, Any] | None = None,
    *,
    project_id: str,
    project_sha256: str,
    comparison_receipt_path: str,
    comparison_receipt_sha256: str,
    rule_source_id: str,
    rule_source_sha256: str,
    min_hole_gap_mm: float | None,
    min_hole_copper_clearance_mm: float | None,
    edge_clearance_mm: float,
    unknown_hard_constraints: Sequence[str],
    optimizer: Mapping[str, Any] | None = None,
    mechanical_edge_datum_sources: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Create an evidence-bound schema payload without reference placements/routes."""
    if comparison.get("status") != "pass":
        raise ValueError("Schematic-to-physical-pad comparison must pass before input construction.")
    if schematic.get("status") != "observed" or outline.get("status") != "observed":
        raise ValueError("Exact schematic pins and the source board outline must be observed.")
    if not _is_sha256(project_sha256) or not _is_sha256(comparison_receipt_sha256):
        raise ValueError("Project and comparison receipt SHA-256 values are required.")
    if not _is_sha256(rule_source_sha256):
        raise ValueError("A SHA-256 digest for the mechanical rule source is required.")
    if kicad_design_rules is not None and (
        kicad_design_rules.get("source_id") != rule_source_id
        or kicad_design_rules.get("source_sha256") != rule_source_sha256
    ):
        raise ValueError("KiCad design-rule values must use the exact declared rule source and digest.")
    if kicad_design_rules is not None:
        sourced_hole_rules = (
            ("minimum_hole_gap_mm", min_hole_gap_mm),
            ("minimum_hole_clearance_mm", min_hole_copper_clearance_mm),
        )
        for rule_name, selected_value in sourced_hole_rules:
            if (rule_name in kicad_design_rules
                    and kicad_design_rules[rule_name] != selected_value):
                raise ValueError(f"{rule_name} must match the exact hash-bound KiCad project rule.")
    if functional_analysis is None:
        functional_analysis = infer_functional_roles(schematic, footprints)
    if functional_analysis.get("status") not in {"derived", "observed"}:
        raise ValueError("Functional role analysis must be marked derived or observed.")
    if functional_analysis.get("source_sha256") != schematic.get("source_sha256"):
        raise ValueError("Functional role inference must use the exact source schematic revision.")
    soft_relations = infer_soft_placement_relations(
        schematic,
        functional_analysis,
        outline.get("outline_local_mm", []),
        placement_notes=schematic.get("placement_notes", []),
    )
    unknown_constraint_rows = list(unknown_hard_constraints)
    minimum_different_net_pad_clearance_mm = None
    minimum_copper_edge_clearance_mm = None
    minimum_through_hole_diameter_mm = None
    if kicad_design_rules is not None:
        through_hole_minimum = kicad_design_rules.get("minimum_through_hole_diameter_mm")
        if (type(through_hole_minimum) in {int, float}
                and math.isfinite(through_hole_minimum) and through_hole_minimum >= 0):
            minimum_through_hole_diameter_mm = float(through_hole_minimum)
        else:
            unknown_constraint_rows.append(
                "Minimum plated through-hole drill diameter is missing from the source board rules."
            )
        copper_edge_clearance = kicad_design_rules.get("minimum_copper_edge_clearance_mm")
        if (type(copper_edge_clearance) in {int, float}
                and math.isfinite(copper_edge_clearance) and copper_edge_clearance >= 0):
            minimum_copper_edge_clearance_mm = copper_edge_clearance
        else:
            unknown_constraint_rows.append(
                "Copper-to-board-edge clearance is missing from the source board rules."
            )
        clearances = [
            item.get("clearance_mm")
            for item in kicad_design_rules.get("net_classes", [])
            if isinstance(item, dict)
        ]
        if (clearances and all(
            type(value) in {int, float} and math.isfinite(value) and value >= 0
            for value in clearances
        )):
            minimum_different_net_pad_clearance_mm = min(clearances)
            if len(set(clearances)) > 1:
                unknown_constraint_rows.append(
                    "Class-specific copper clearance between arbitrary net pairs requires a resolved netclass pair matrix."
                )
        else:
            unknown_constraint_rows.append(
                "Different-net pad copper clearance is missing from one or more source net classes."
            )
    else:
        unknown_constraint_rows.append(
            "Minimum plated through-hole drill diameter is missing from the source board rules."
        )
        unknown_constraint_rows.append(
            "Copper-to-board-edge clearance is missing from the source board rules."
        )
    if min_hole_copper_clearance_mm is not None:
        unknown_constraint_rows = [
            item for item in unknown_constraint_rows
            if not any(
                marker in item.casefold()
                for marker in ("hole-to-copper", "hole to copper", "hole clearance")
            )
        ]

    schematic_by_reference = _unique_index(schematic.get("components", []), "reference", "schematic")
    inventory_by_reference = _unique_index(
        library_inventory.get("components", []), "reference", "library inventory"
    )
    native_by_reference = {}
    if native_identity_crosswalk is not None:
        if native_identity_crosswalk.get("status") != "observed" or not _is_sha256(
            native_identity_crosswalk.get("receipt_sha256")
        ):
            raise ValueError("Native library identity crosswalk requires a hash-pinned observed receipt.")
        if native_identity_crosswalk.get("connectivity_comparison_status") != "pass":
            raise ValueError("Native schematic-to-pad connectivity comparison must pass before library binding.")
        if native_identity_crosswalk.get("footprint_resolution_status") != "observed":
            raise ValueError("Exact native Footprint resolution must be observed for challenge binding.")
        native_by_reference = _unique_index(
            native_identity_crosswalk.get("components", []),
            "reference",
            "native library crosswalk",
        )
        if set(native_by_reference) != set(schematic_by_reference):
            raise ValueError("Native library crosswalk references must equal the verified schematic inventory.")
    comparison_mechanics = {
        item["reference"]
        for item in comparison.get("physical_only_components", [])
        if item.get("classification") == "observed_unplated_mechanical"
    }
    pin_nets = {}
    net_names = {}
    for reference, component in schematic_by_reference.items():
        for pin in component.get("pins", []):
            key = (reference, pin.get("number"))
            if key in pin_nets and pin_nets[key] != pin.get("net_id"):
                raise ValueError(f"Schematic pin {reference}/{key[1]} has conflicting net records.")
            pin_nets[key] = pin.get("net_id")
            if pin.get("net_id") is not None:
                net_names.setdefault(pin["net_id"], set()).update(pin.get("net_names", []))

    geometries = []
    components = []
    net_endpoints = {}
    pad_endpoints_by_pin = {}
    edge_anchors_for_engine = []
    for footprint in footprints:
        reference = footprint.get("reference")
        if not isinstance(reference, str) or not reference:
            raise ValueError("Every source footprint requires an exact reference.")
        schematic_component = schematic_by_reference.get(reference)
        if schematic_component is None:
            raise ValueError(f"Board footprint {reference} is absent from the verified schematic model.")
        if footprint.get("geometry_status") != "observed":
            raise ValueError(
                f"Footprint-local geometry for {reference} is {footprint.get('geometry_status')}."
            )
        component_id = schematic_component.get("schematic_component_id")
        inventory_item = inventory_by_reference.get(reference)
        footprint_id = inventory_item.get("source_footprint_uuid") if inventory_item else None
        if not component_id or not footprint_id:
            raise ValueError(f"Exact schematic and source-library identities are required for {reference}.")
        if inventory_item.get("resolved", {}).get("footprint_found") is not True:
            raise ValueError(f"Exact source Footprint library item did not resolve for {reference}.")
        native_item = native_by_reference.get(reference)
        device_id = None
        device_library_status = "unknown"
        footprint_library_status = "observed"
        native_binding_evidence = None
        inferred_roles = next(
            row["roles"] for row in functional_analysis["component_roles"]
            if row["reference"] == reference
        )
        functional_labels = [role["name"] for role in inferred_roles]
        functional_evidence = ({
            "status": "derived",
            "source_id": schematic["source_id"],
            "locator": f"Graph-derived functional role candidates for {reference}",
            "sha256": schematic["source_sha256"],
        } if functional_labels else None)
        if native_identity_crosswalk is not None:
            if native_item is None:
                raise ValueError(f"Native library crosswalk is missing exact reference {reference}.")
            if (native_item.get("footprint_uuid") != footprint_id or
                    native_item.get("footprint_name") != schematic_component.get("footprint")):
                raise ValueError(f"Native Device/Footprint identity conflicts with source schematic for {reference}.")
            device_id = native_item.get("device_uuid")
            if not isinstance(device_id, str) or not device_id:
                raise ValueError(f"Native Device UUID is missing for {reference}.")
            device_library_status = native_item.get("device_library_status", "unknown")
            if device_library_status not in {"observed", "unknown", "unresolved"}:
                raise ValueError(f"Native Device library status is invalid for {reference}.")
            native_binding_evidence = {
                "status": "observed",
                "source_id": native_identity_crosswalk["source_id"],
                "locator": f"Native SCH-netlist Device/Footprint binding for {reference}",
                "sha256": native_identity_crosswalk["receipt_sha256"],
            }

        pad_rows = []
        for pad in footprint.get("pads", []):
            number = pad.get("number") or None
            net_id = pin_nets.get((reference, number))
            primitive_id = pad.get("primitive_id")
            if not primitive_id:
                raise ValueError(f"Physical pad on {reference} has no exact primitive identity.")
            pad_evidence_status = "observed"
            if (pad.get("shape") == "custom"
                    or pad.get("hole_diameter_mm") is not None and pad.get("shape") == "oval"):
                pad_evidence_status = "derived"
            pad_rows.append({
                "primitive_id": primitive_id,
                "number": number,
                "net_id": net_id,
                "local_x_mm": pad["local_x_mm"],
                "local_y_mm": pad["local_y_mm"],
                "width_mm": pad["width_mm"],
                "height_mm": pad["height_mm"],
                "shape": pad["shape"],
                "evidence": {
                    "status": pad_evidence_status,
                    "source_id": footprint["source_id"],
                    "locator": f"{reference} physical pad {primitive_id}",
                    "sha256": footprint["source_sha256"],
                },
                "local_rotation_degrees": pad["local_rotation_degrees"],
                "plated": pad["plated"],
                "hole_diameter_mm": pad["hole_diameter_mm"],
                "copper_layers": list(pad.get("layers", [])),
                "geometry_is_conservative": pad.get("shape") == "custom",
                "custom_copper_polygons_local_mm": pad.get("custom_copper_polygons_local_mm", []),
            })
            if net_id is not None:
                endpoint = [component_id, primitive_id]
                net_endpoints.setdefault(net_id, []).append(endpoint)
                pad_endpoints_by_pin.setdefault((reference, number), []).append(endpoint)

        geometry_status = "conservative" if footprint.get("courtyard_is_conservative") else "observed"
        geometry_evidence_status = "derived" if geometry_status == "conservative" else "observed"
        geometries.append({
            "geometry_id": footprint["geometry_id"],
            "footprint_id": footprint_id,
            "courtyard": footprint["courtyard_local_mm"],
            "pads": pad_rows,
            "status": geometry_status,
            "evidence": {
                "status": geometry_evidence_status,
                "source_id": footprint["source_id"],
                "locator": f"{reference} footprint-local courtyard and pads",
                "sha256": footprint["source_sha256"],
            },
        })
        edge_datums = footprint.get("board_edge_datums", [])
        if not isinstance(edge_datums, list):
            raise ValueError(f"Board-edge datum inventory for {reference} must be a list.")
        for datum_index, datum in enumerate(edge_datums):
            if (not isinstance(datum, Mapping) or not isinstance(datum.get("name"), str)
                    or datum["name"].casefold() != "pcb edge"):
                continue
            datum_id = f"board-edge:{reference}:{datum_index}"
            datum_evidence = datum.get("evidence")
            local_segment = datum.get("local_segment_mm")
            if (datum.get("status") != "observed" or not isinstance(local_segment, list)
                    or len(local_segment) != 2 or not isinstance(datum_evidence, Mapping)
                    or datum_evidence.get("status") != "observed"
                    or datum_evidence.get("sha256") != footprint.get("source_sha256")):
                unknown_constraint_rows.append(
                    f"{reference} has an unresolved PCB Edge datum in its exact source footprint."
                )
                continue
            segment_points = _valid_segment_points(local_segment, reference)
            inward_normal = _inward_normal_from_pad_geometry(segment_points, pad_rows)
            if inward_normal is None:
                unknown_constraint_rows.append(
                    f"{reference} PCB Edge datum has no unique interior side supported by the physical pad layout."
                )
                continue
            supporting = []
            source_row = (mechanical_edge_datum_sources or {}).get(reference)
            tolerance_mm = 0.0
            anchor_status = "unknown"
            manufacturer_part_number = None
            schematic_value = schematic_component.get("value")
            if source_row is not None:
                if not isinstance(source_row, Mapping):
                    raise ValueError(f"Mechanical edge-datum source for {reference} must be an object.")
                tolerance_mm = source_row.get("tolerance_mm")
                manufacturer_part_number = source_row.get("manufacturer_part_number")
                source_evidence = source_row.get("evidence")
                part_number_evidence = source_row.get("part_number_evidence")
                if (type(tolerance_mm) not in {int, float} or not math.isfinite(tolerance_mm)
                        or tolerance_mm < 0 or not isinstance(source_evidence, Mapping)
                        or source_evidence.get("status") != "observed"
                        or not isinstance(source_evidence.get("source_id"), str)
                        or not _is_sha256(source_evidence.get("sha256"))
                        or not isinstance(part_number_evidence, Mapping)
                        or part_number_evidence.get("status") != "observed"
                        or not isinstance(part_number_evidence.get("source_id"), str)
                        or not _is_sha256(part_number_evidence.get("sha256"))
                        or not isinstance(manufacturer_part_number, str)
                        or schematic_value != manufacturer_part_number):
                    raise ValueError(f"Mechanical edge-datum source for {reference} is incomplete.")
                supporting.append(dict(part_number_evidence))
                supporting.append(dict(source_evidence))
                anchor_status = "derived"
            else:
                unknown_constraint_rows.append(
                    f"{reference} PCB Edge datum lacks a source-confirmed alignment tolerance."
                )
            edge_anchors_for_engine.append({
                "anchor_id": datum_id,
                "component_id": component_id,
                "edge": "outline",
                "max_distance_mm": tolerance_mm,
                "hard": True,
                "status": anchor_status,
                "evidence": {
                    "status": "observed",
                    "source_id": datum_evidence["source_id"],
                    "locator": datum_evidence["locator"],
                    "sha256": datum_evidence["sha256"],
                },
                "local_segment_mm": local_segment,
                "local_inward_normal": inward_normal,
                "supporting_evidence": supporting,
                **({
                    "manufacturer_part_number": manufacturer_part_number,
                    "schematic_value": schematic_value,
                } if anchor_status != "unknown" else {}),
            })
        physical_only = (
            reference in comparison_mechanics
            and not schematic_component.get("pins")
            and bool(pad_rows)
            and all(row["plated"] is False and row["net_id"] is None for row in pad_rows)
        )
        components.append({
            "component_id": component_id,
            "reference": reference,
            "device_id": device_id,
            "device_library_status": device_library_status,
            "footprint_library_status": footprint_library_status,
            "footprint_id": footprint_id,
            "geometry_id": footprint["geometry_id"],
            "locked": False,
            "allowed_rotations": [0, 90, 180, 270],
            "side": "fixed",
            "functional_labels": functional_labels,
            "semantic_status": "unknown",
            "functional_label_status": "derived" if functional_labels else "unknown",
            "functional_evidence": functional_evidence,
            "fixed_pose": None,
            "evidence": {
                "status": "observed",
                "source_id": schematic["source_id"],
                "locator": f"schematic component {reference}",
                "sha256": schematic["source_sha256"],
            },
            "library_binding_evidence": native_binding_evidence,
            "physical_only": physical_only,
            "physical_classification_evidence": ({
                "status": "observed",
                "source_id": comparison_receipt_path,
                "locator": f"{reference} verified as unplated mechanical component",
                "sha256": comparison_receipt_sha256,
            } if physical_only else None),
        })

    nets = []
    for net_id, endpoints in sorted(net_endpoints.items()):
        criticality, criticality_status = _net_criticality(net_names.get(net_id, set()))
        nets.append({
            "net_id": net_id,
            "endpoints": endpoints,
            "criticality": criticality,
            "status": "observed",
            "criticality_status": criticality_status,
            "evidence": {
                "status": "observed",
                "source_id": schematic["source_id"],
                "locator": f"Schematic connected endpoint set {net_id}",
                "sha256": schematic["source_sha256"],
            },
        })

    component_ids_by_reference = {
        component["reference"]: component["component_id"]
        for component in components
    }
    relations_for_engine = []
    for relation in soft_relations:
        if any(reference not in component_ids_by_reference for reference in relation["components"]):
            raise ValueError(f"Derived relation {relation['relation_id']} references an unknown component.")
        pin_groups = relation.get("pin_groups", [])
        pad_groups = []
        for group in pin_groups:
            pad_group = []
            for pin in group:
                endpoints = pad_endpoints_by_pin.get(pin)
                if not endpoints:
                    raise ValueError(f"Derived relation {relation['relation_id']} lacks verified pads for {pin}.")
                pad_group.extend(endpoints)
            pad_groups.append(pad_group)
        relations_for_engine.append({
            **{key: value for key, value in relation.items() if key != "pin_groups"},
            "components": [component_ids_by_reference[reference] for reference in relation["components"]],
            "supporting_net_ids": relation.get("shared_net_ids", []),
            **({"pad_groups": pad_groups} if pad_groups else {}),
        })
    differential_pairs = derive_kicad_differential_pairs(
        schematic,
        kicad_design_rules,
    )

    problem_functional_analysis = {
        **functional_analysis,
        "source_project_id": project_id,
        "source_sha256": project_sha256,
        "source_schematic_sha256": schematic["source_sha256"],
    }
    edge_anchor_sha256 = hashlib.sha256(json.dumps(
        edge_anchors_for_engine, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")).hexdigest()
    problem_id = hashlib.sha256(
        f"{project_id}:{project_sha256}:{comparison_receipt_sha256}:{edge_anchor_sha256}".encode("utf-8")
    ).hexdigest()[:24]
    return {
        "schema_version": SCHEMA_VERSION,
        "problem_id": problem_id,
        "source": {
            "project_id": project_id,
            "board_id": footprint["source_sha256"],
            "sha256": project_sha256,
        },
        "unit": "mm",
        "board_outline_mm": outline["outline_local_mm"],
        "outline_evidence": {
            "status": "observed",
            "source_id": outline["source_id"],
            "locator": "KiCad Edge.Cuts outline",
            "sha256": outline["source_sha256"],
        },
        "components": components,
        "geometries": geometries,
        "nets": nets,
        "functional_analysis": problem_functional_analysis,
        "connectivity": {
            "verified": True,
            "evidence": {
                "status": "observed",
                "source_id": comparison_receipt_path,
                "locator": "Schematic-to-physical-pad declaration comparison passed",
                "sha256": comparison_receipt_sha256,
            },
        },
        "hard_rules": {
            "verified": False,
            "evidence": {
                "status": "observed",
                "source_id": rule_source_id,
                "locator": "KiCad mechanical and board design rule inputs",
                "sha256": rule_source_sha256,
            },
        },
        "constraints": {
            "minimum_component_gap_mm": 0,
            "minimum_through_hole_diameter_mm": minimum_through_hole_diameter_mm,
            "minimum_hole_gap_mm": min_hole_gap_mm,
            "minimum_hole_copper_clearance_mm": min_hole_copper_clearance_mm,
            "fixed_mechanical_holes": [],
            "minimum_copper_edge_clearance_mm": minimum_copper_edge_clearance_mm,
            "minimum_different_net_pad_clearance_mm": minimum_different_net_pad_clearance_mm,
            "keepouts": [],
            "relations": relations_for_engine,
            "differential_pairs": differential_pairs,
            "relations_source_status": "derived",
            "edge_anchors": edge_anchors_for_engine,
            "unknown_hard_constraints": unknown_constraint_rows,
        },
        "optimizer": {
            "candidate_count": 3,
            "iterations_per_candidate": 800,
            "random_seed": 37,
            "grid_step_mm": 0.5,
            "initial_grid_step_mm": 3.0,
            "edge_clearance_mm": edge_clearance_mm,
            "exploratory_only": True,
            **dict(optimizer or {}),
        },
    }


def _unique_index(rows, field, label):
    if not isinstance(rows, list):
        raise ValueError(f"{label} input must be an array.")
    index = {}
    for row in rows:
        key = row.get(field)
        if not isinstance(key, str) or not key:
            raise ValueError(f"{label} entry has no exact {field}.")
        if key in index:
            raise ValueError(f"{label} repeats {field} {key}.")
        index[key] = row
    return index


def _is_sha256(value):
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(character in "0123456789abcdef" for character in value)
    )


def _is_finite_number(value):
    return type(value) in {int, float} and math.isfinite(value)


def _net_criticality(names):
    normalized = {_normalize_net_name(name) for name in names if isinstance(name, str)}
    if not normalized:
        return 0.0, "unknown"
    if any(name.startswith("usb_d") or name in {"usb_dp", "usb_dm"} for name in normalized):
        return 1.0, "derived"
    if any(name.startswith("qspi") or name in {"xin", "xout", "clk", "clock"}
           for name in normalized):
        return 0.85, "derived"
    if any(name in {"gnd", "vbus", "vcc", "vdd", "3v3", "5v"}
           or name.startswith(("+", "vdd", "vcc")) for name in normalized):
        return 0.75, "derived"
    if any(any(token in name for token in ("adc", "analog", "ain", "vref"))
           for name in normalized):
        return 0.7, "derived"
    return 0.0, "unknown"


def _normalize_net_name(value):
    while value.startswith("/"):
        value = value[1:]
    return value.casefold()


def read_kicad_design_rules(path: Path) -> dict[str, Any]:
    """Read fixed KiCad board predicates needed by the placement preflight."""
    raw_bytes = path.read_bytes()
    project = json.loads(raw_bytes)
    board = project.get("board", {})
    design_settings = board.get("design_settings", {})
    rules = design_settings.get("rules", {})
    net_settings = project.get("net_settings", {})
    net_classes = net_settings.get("classes", [])
    netclass_patterns = net_settings.get("netclass_patterns", [])
    if (not isinstance(rules, dict) or not isinstance(net_classes, list)
            or not isinstance(netclass_patterns, list)):
        raise ValueError("KiCad project does not contain a recognized design-rule structure.")
    clearances = [
        item.get("clearance")
        for item in net_classes
        if isinstance(item, dict)
        and isinstance(item.get("clearance"), (int, float))
        and not isinstance(item.get("clearance"), bool)
        and math.isfinite(item["clearance"])
    ]
    return {
        "source_id": path.as_posix(),
        "source_sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "minimum_copper_edge_clearance_mm": _optional_rule(
            rules.get("min_copper_edge_clearance")
        ),
        "minimum_hole_gap_mm": _optional_rule(rules.get("min_hole_to_hole")),
        "minimum_hole_clearance_mm": _optional_rule(rules.get("min_hole_clearance")),
        "minimum_through_hole_diameter_mm": _optional_rule(
            rules.get("min_through_hole_diameter")
        ),
        "minimum_netclass_clearance_mm": min(clearances) if clearances else None,
        "net_classes": [
            {
                "name": item.get("name"),
                "clearance_mm": item.get("clearance"),
                "track_width_mm": item.get("track_width"),
                "diff_pair_gap_mm": item.get("diff_pair_gap"),
                "diff_pair_width_mm": item.get("diff_pair_width"),
            }
            for item in net_classes if isinstance(item, dict)
        ],
        "netclass_patterns": [
            {"netclass": item["netclass"], "pattern": item["pattern"]}
            for item in netclass_patterns
            if isinstance(item, dict)
            and isinstance(item.get("netclass"), str)
            and item["netclass"]
            and isinstance(item.get("pattern"), str)
            and item["pattern"]
        ],
    }


def derive_kicad_differential_pairs(
    schematic: Mapping[str, Any],
    design_rules: Mapping[str, Any] | None,
) -> list[dict[str, Any]]:
    """Bind explicit KiCad differential-pair class patterns to exact schematic Nets."""
    if design_rules is None:
        return []
    source_id = design_rules.get("source_id")
    source_sha256 = design_rules.get("source_sha256")
    classes = design_rules.get("net_classes")
    patterns = design_rules.get("netclass_patterns")
    if (not isinstance(source_id, str) or not source_id
            or not _is_sha256(source_sha256)
            or not isinstance(classes, list)
            or not isinstance(patterns, list)):
        raise ValueError("Differential-pair rules require a hash-bound KiCad design-rule inventory.")

    class_by_name = {
        item["name"]: item
        for item in classes
        if isinstance(item, dict) and isinstance(item.get("name"), str) and item["name"]
    }
    net_ids_by_name: dict[str, set[str]] = {}
    for component in schematic.get("components", []):
        if not isinstance(component, dict):
            continue
        for pin in component.get("pins", []):
            if not isinstance(pin, dict) or not isinstance(pin.get("net_id"), str):
                continue
            for net_name in pin.get("net_names", []):
                if isinstance(net_name, str) and net_name:
                    net_ids_by_name.setdefault(net_name, set()).add(pin["net_id"])

    assigned_pairs: dict[tuple[str, str], dict[str, set[str]]] = {}
    rule_patterns: dict[tuple[str, str], set[str]] = {}
    for assignment in patterns:
        if not isinstance(assignment, dict):
            continue
        class_name = assignment.get("netclass")
        pattern = assignment.get("pattern")
        if (not isinstance(class_name, str) or class_name not in class_by_name
                or not isinstance(pattern, str) or not pattern.endswith(("+", "-"))):
            continue
        class_row = class_by_name[class_name]
        width = class_row.get("diff_pair_width_mm")
        gap = class_row.get("diff_pair_gap_mm")
        if (type(width) not in {int, float} or not math.isfinite(width) or width <= 0
                or type(gap) not in {int, float} or not math.isfinite(gap) or gap < 0):
            continue
        matched_net_ids = {
            net_id
            for net_name, net_ids in net_ids_by_name.items()
            if any(fnmatchcase(candidate, pattern) for candidate in (
                net_name,
                f"/{net_name}" if not net_name.startswith("/") else net_name,
            ))
            for net_id in net_ids
        }
        if len(matched_net_ids) != 1:
            continue
        polarity = pattern[-1]
        key = (class_name, pattern[:-1])
        assigned_pairs.setdefault(key, {}).setdefault(polarity, set()).update(matched_net_ids)
        rule_patterns.setdefault(key, set()).add(pattern)

    output = []
    for (class_name, stem), polarities in sorted(assigned_pairs.items()):
        positive = polarities.get("+", set())
        negative = polarities.get("-", set())
        if len(positive) != 1 or len(negative) != 1:
            continue
        positive_net_id = next(iter(positive))
        negative_net_id = next(iter(negative))
        if positive_net_id == negative_net_id:
            continue
        class_row = class_by_name[class_name]
        patterns_for_pair = sorted(rule_patterns[(class_name, stem)])
        pair_digest = hashlib.sha256(
            f"{class_name}:{stem}:{positive_net_id}:{negative_net_id}".encode("utf-8")
        ).hexdigest()[:24]
        output.append({
            "pair_id": f"differential-pair:{pair_digest}",
            "positive_net_id": positive_net_id,
            "negative_net_id": negative_net_id,
            "trace_width_mm": class_row["diff_pair_width_mm"],
            "trace_gap_mm": class_row["diff_pair_gap_mm"],
            "netclass_name": class_name,
            "status": "derived",
            "pairing_evidence": {
                "status": "derived",
                "source_id": schematic.get("source_id", "KiCad schematic"),
                "locator": f"Connected schematic Net names matched KiCad pair patterns {patterns_for_pair}",
                "sha256": schematic.get("source_sha256"),
            },
            "rule_evidence": {
                "status": "observed",
                "source_id": source_id,
                "locator": f"net_settings class {class_name} and patterns {patterns_for_pair}",
                "sha256": source_sha256,
            },
        })
    return output


def build_native_library_identity_crosswalk(
    native_netlist: Mapping[str, Any],
    native_connectivity_comparison: Mapping[str, Any],
    native_library_probe: Mapping[str, Any],
    *,
    source_id: str,
    native_netlist_sha256: str,
    library_probe_sha256: str,
) -> dict[str, Any]:
    """Bind exact native Device/Footprint UUID declarations to verified references.

    Connectivity partition agreement and Footprint library resolution are
    mandatory. A missing Device library object remains explicitly unresolved.
    """
    if native_connectivity_comparison.get("status") != "pass":
        raise ValueError("Native Pro SCH connectivity comparison must pass before building the crosswalk.")
    if not _is_sha256(native_netlist_sha256) or not _is_sha256(library_probe_sha256):
        raise ValueError("Native netlist and library probe hashes are required.")
    if native_library_probe.get("status") != "observed":
        raise ValueError("A bounded observed Pro library probe is required.")
    native_components = native_netlist.get("components")
    resolved_pairs = native_library_probe.get("resolved_pairs")
    if not isinstance(native_components, dict) or not isinstance(resolved_pairs, list):
        raise ValueError("Native SCH netlist or bounded Pro library probe is malformed.")
    library_by_pair = {}
    for row in resolved_pairs:
        if not isinstance(row, dict):
            raise ValueError("Native library probe contains a malformed Device/Footprint row.")
        pair = (row.get("device_uuid"), row.get("footprint_uuid"))
        if pair in library_by_pair:
            raise ValueError("Native library probe repeats a Device/Footprint identity pair.")
        library_by_pair[pair] = row

    components = []
    seen_references = set()
    for component_key, native_component in native_components.items():
        properties = native_component.get("props") if isinstance(native_component, dict) else None
        if not isinstance(properties, dict):
            raise ValueError("Native SCH netlist component has no property map.")
        reference = properties.get("Designator") or component_key
        if not isinstance(reference, str) or not reference:
            raise ValueError("Native SCH netlist component has no exact reference.")
        convert = properties.get("Convert to PCB")
        if convert is False or isinstance(convert, str) and convert.strip().casefold() in {"false", "no", "0"}:
            continue
        if reference in seen_references:
            raise ValueError(f"Native SCH netlist repeats reference {reference}.")
        seen_references.add(reference)
        device_uuid = properties.get("Device")
        footprint_uuid = properties.get("Footprint")
        footprint_name = properties.get("FootprintName")
        if not all(isinstance(value, str) and value for value in (device_uuid, footprint_uuid, footprint_name)):
            raise ValueError(f"Native SCH component {reference} lacks exact Device/Footprint identities.")
        probe = library_by_pair.get((device_uuid, footprint_uuid))
        if probe is None or probe.get("footprint_found") is not True:
            raise ValueError(f"Exact Footprint library item did not resolve for {reference}.")
        if probe.get("footprint_name") != footprint_name:
            raise ValueError(f"Resolved native Footprint name differs from the schematic declaration for {reference}.")
        device_status = "observed" if probe.get("device_found") is True else "unresolved"
        components.append({
            "reference": reference,
            "device_uuid": device_uuid,
            "footprint_uuid": footprint_uuid,
            "footprint_name": footprint_name,
            "device_library_status": device_status,
            "device_name": probe.get("device_name"),
            "footprint_library_status": "observed",
        })

    return {
        "status": "observed",
        "source_id": source_id,
        "receipt_sha256": library_probe_sha256,
        "native_netlist_sha256": native_netlist_sha256,
        "connectivity_comparison_status": "pass",
        "connectivity_comparison_sha256": native_connectivity_comparison.get("comparison_sha256"),
        "footprint_resolution_status": "observed",
        "component_count": len(components),
        "device_library_resolved_count": sum(row["device_library_status"] == "observed" for row in components),
        "footprint_library_resolved_count": len(components),
        "components": components,
    }


def _optional_rule(value):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("KiCad mechanical rule value must be a finite number.")
    if value < 0:
        raise ValueError("KiCad mechanical rule value cannot be negative.")
    return float(value)


def _valid_segment_points(value, reference):
    points = []
    for index, item in enumerate(value):
        if (not isinstance(item, list) or len(item) != 2
                or any(type(coordinate) not in {int, float} or not math.isfinite(coordinate)
                       for coordinate in item)):
            raise ValueError(f"{reference} PCB Edge datum endpoint {index} is invalid.")
        points.append([float(item[0]), float(item[1])])
    if math.dist(points[0], points[1]) <= 1e-9:
        raise ValueError(f"{reference} PCB Edge datum has zero length.")
    return points


def _same_source_evidence(first, second):
    if not isinstance(first, Mapping) or not isinstance(second, Mapping):
        return False
    return all(first.get(key) == second.get(key) for key in ("status", "locator", "sha256"))


def _inward_normal_from_pad_geometry(segment, pads):
    start, end = segment
    dx, dy = end[0] - start[0], end[1] - start[1]
    length = math.hypot(dx, dy)
    left_normal = (-dy / length, dx / length)
    midpoint = ((start[0] + end[0]) / 2, (start[1] + end[1]) / 2)
    signed_distances = []
    for pad in pads:
        signed_distance = (
            (pad["local_x_mm"] - midpoint[0]) * left_normal[0]
            + (pad["local_y_mm"] - midpoint[1]) * left_normal[1]
        )
        if abs(signed_distance) > 1e-6:
            signed_distances.append(signed_distance)
    sides = {1 if value > 0 else -1 for value in signed_distances}
    if not signed_distances or len(sides) != 1:
        return None
    direction = next(iter(sides))
    for pad, signed_distance in zip(pads, (
        (pad["local_x_mm"] - midpoint[0]) * left_normal[0]
        + (pad["local_y_mm"] - midpoint[1]) * left_normal[1]
        for pad in pads
    )):
        angle = math.radians(pad.get("local_rotation_degrees", 0.0))
        width_axis = (math.cos(angle), math.sin(angle))
        height_axis = (-math.sin(angle), math.cos(angle))
        half_extent = (
            (abs(left_normal[0] * width_axis[0] + left_normal[1] * width_axis[1])
             * pad["width_mm"] / 2)
            + (abs(left_normal[0] * height_axis[0] + left_normal[1] * height_axis[1])
               * pad["height_mm"] / 2)
        )
        if direction * signed_distance <= half_extent + 1e-6:
            return None
    return [left_normal[0] * direction, left_normal[1] * direction]
