"""Prepare provenance-bound placement operations for JLCEDA's fixed actions."""
from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Mapping

from tools.placement_engine import (
    ALGORITHM_ID,
    ENGINE_ID,
    ENGINE_VERSION,
    OptimizerConfig,
    PlacementProblem,
    Pose,
    Point,
    _candidate_digest,
    hard_violations,
    optimize_placement,
    transform_point,
)
from tools.placement_pad_geometry import placement_pad_geometry_matches as _pad_geometry_matches
from tools.placement_verifier import verify_candidate_geometry


MAX_ACTION_OPERATIONS = 64
MIL_PER_MM = 1 / 0.0254


def _outline_points(value: Any, label: str) -> tuple[tuple[float, float], ...]:
    if not isinstance(value, (list, tuple)) or len(value) < 3:
        raise ValueError(f"{label} must contain a polygon with at least three vertices.")
    points = []
    for index, row in enumerate(value):
        if not isinstance(row, (list, tuple)) or len(row) != 2:
            raise ValueError(f"{label}[{index}] must be an x/y point.")
        points.append((_finite_number(row[0], f"{label}[{index}].x"),
                       _finite_number(row[1], f"{label}[{index}].y")))
    if points[0] == points[-1]:
        points.pop()
    if len(points) < 3 or len(set(points)) != len(points):
        raise ValueError(f"{label} has repeated or insufficient vertices.")
    return tuple(points)


def _outline_sha256(points: tuple[tuple[float, float], ...]) -> str:
    normalized = tuple((float(x), float(y)) for x, y in points)
    canonical = json.dumps(normalized, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _native_pad_geometry(pad, *, scale_x: float, scale_y: float) -> dict[str, Any]:
    """Normalize a source primitive to the verified native Pro pad-state shape."""
    if pad.shape == "custom" or pad.geometry_is_conservative:
        raise ValueError("Custom or conservative source Pad geometry cannot be crosswalked to native shape data.")
    shape_names = {"rect": "RECT", "circle": "ROUND", "oval": "OVAL"}
    native_shape = shape_names.get(pad.shape)
    if native_shape is None:
        raise ValueError("Source Pad shape has no verified native Pro representation.")
    if type(pad.plated) is not bool:
        raise ValueError("Source Pad metallization must be explicitly observed.")
    size = sorted((round(pad.width_mm * abs(scale_x), 4),
                   round(pad.height_mm * abs(scale_y), 4)))
    hole_diameter = (None if pad.hole_diameter_mm is None else
                     round(pad.hole_diameter_mm * min(abs(scale_x), abs(scale_y)), 4))
    return {
        "shape": native_shape,
        "size_mil": size,
        "hole_diameter_mil": hole_diameter,
        "metallization": pad.plated,
    }


def _bind_native_pad_geometry(
    source_pads: list[dict[str, Any]],
    native_pads: Any,
    *,
    component_reference: str,
    component_x: float,
    component_y: float,
    component_rotation: float,
    component_layer: int,
    scale_x: float,
    scale_y: float,
) -> None:
    if not isinstance(native_pads, list) or len(native_pads) != len(source_pads):
        raise ValueError(f"Native physical Pad inventory is incomplete for {component_reference}.")
    if (not math.isclose(component_rotation, 0, rel_tol=0, abs_tol=1e-6)
            or component_layer != 1
            or not math.isclose(abs(scale_x), MIL_PER_MM, rel_tol=1e-6)
            or not math.isclose(abs(scale_y), MIL_PER_MM, rel_tol=1e-6)):
        raise ValueError(
            f"Native Pad-center crosswalk requires a zero-angle top-side target component and calibrated mm-to-mil scale for {component_reference}."
        )
    native_by_number: dict[str | None, list[dict[str, Any]]] = {}
    native_ids: set[str] = set()
    for native in native_pads:
        if not isinstance(native, dict) or not isinstance(native.get("id"), str) or not native["id"]:
            raise ValueError(f"Native physical Pad identity is missing for {component_reference}.")
        if native["id"] in native_ids:
            raise ValueError(f"Native physical Pad identity is duplicated for {component_reference}.")
        native_ids.add(native["id"])
        number = native.get("number")
        if number == "":
            number = None
        if number is not None and not isinstance(number, str):
            raise ValueError(f"Native Pad number is invalid for {component_reference}.")
        native_by_number.setdefault(number, []).append(native)
    source_by_number: dict[str | None, list[dict[str, Any]]] = {}
    for source in source_pads:
        source_by_number.setdefault(source.get("number"), []).append(source)
    if {key: len(rows) for key, rows in source_by_number.items()} != {
        key: len(rows) for key, rows in native_by_number.items()
    }:
        raise ValueError(f"Source and native Pad-number multisets differ for {component_reference}.")
    for number, source_rows in source_by_number.items():
        native_rows = native_by_number[number]
        unmatched = set(range(len(native_rows)))
        for source in source_rows:
            local_x = _finite_number(source.get("local_x_mm"), "source Pad local X")
            local_y = _finite_number(source.get("local_y_mm"), "source Pad local Y")
            expected_x = component_x + local_x * scale_x
            expected_y = component_y + local_y * scale_y
            matches = [
                index for index in unmatched
                if _pad_geometry_matches(source["geometry"], native_rows[index])
                and type(native_rows[index].get("x")) in {int, float}
                and type(native_rows[index].get("y")) in {int, float}
                and math.hypot(
                    native_rows[index]["x"] - expected_x,
                    native_rows[index]["y"] - expected_y,
                ) <= 0.15
            ]
            if len(matches) != 1:
                raise ValueError(
                    f"Source shape/size/hole/metallization and local center do not uniquely match a native Pad for "
                    f"{component_reference}/{number}."
                )
            native_index = matches[0]
            unmatched.remove(native_index)
            source["native_pad_id"] = native_rows[native_index]["id"]


def _matches_outline_transform(
    source: tuple[tuple[float, float], ...],
    target: tuple[tuple[float, float], ...],
    *,
    scale_x: float,
    scale_y: float,
    offset_x: float,
    offset_y: float,
    tolerance_mil: float = 0.15,
) -> bool:
    residual = _outline_transform_residual(
        source, target, scale_x=scale_x, scale_y=scale_y,
        offset_x=offset_x, offset_y=offset_y,
    )
    return residual is not None and residual <= tolerance_mil


def _outline_transform_residual(
    source: tuple[tuple[float, float], ...],
    target: tuple[tuple[float, float], ...],
    *,
    scale_x: float,
    scale_y: float,
    offset_x: float,
    offset_y: float,
) -> float | None:
    if len(source) != len(target):
        return None
    transformed = tuple((offset_x + x * scale_x, offset_y + y * scale_y) for x, y in source)
    count = len(target)
    return min(
        max(math.hypot(
            point[0] - target[(offset + direction * index) % count][0],
            point[1] - target[(offset + direction * index) % count][1],
        ) for index, point in enumerate(transformed))
        for offset in range(count)
        for direction in (1, -1)
    )


def _outline_axis_transform_candidates(
    source_mm: Any,
    target_mil: Any,
    *,
    tolerance_mil: float = 0.15,
) -> tuple[dict[str, float | int], ...]:
    """Enumerate axis-sign rigid transforms consistent with two polygon rings.

    The target ring must be explicitly closed as read back from the native
    editor. This is a geometry-only check and does not establish the origin of
    either outline or coordinate.
    """
    source = _outline_points(source_mm, "source outline")
    if (not isinstance(target_mil, (list, tuple)) or len(target_mil) < 4
            or target_mil[0] != target_mil[-1]):
        raise ValueError("Target native outline must be explicitly closed.")
    target = _outline_points(target_mil, "target outline")
    tolerance_mil = _finite_number(tolerance_mil, "tolerance_mil")
    if tolerance_mil < 0:
        raise ValueError("Outline matching tolerance cannot be negative.")
    source_x = [point[0] for point in source]
    source_y = [point[1] for point in source]
    target_x = [point[0] for point in target]
    target_y = [point[1] for point in target]
    source_bounds = (min(source_x), max(source_x), min(source_y), max(source_y))
    target_bounds = (min(target_x), max(target_x), min(target_y), max(target_y))
    candidates = []
    for sign_x in (1, -1):
        for sign_y in (1, -1):
            offset_x = target_bounds[0] - MIL_PER_MM * (
                source_bounds[0] if sign_x == 1 else -source_bounds[1]
            )
            offset_y = target_bounds[2] - MIL_PER_MM * (
                source_bounds[2] if sign_y == 1 else -source_bounds[3]
            )
            residual = _outline_transform_residual(
                source, target,
                scale_x=sign_x * MIL_PER_MM,
                scale_y=sign_y * MIL_PER_MM,
                offset_x=offset_x,
                offset_y=offset_y,
            )
            if residual is not None and residual <= tolerance_mil:
                candidates.append({
                    "sign_x": sign_x,
                    "sign_y": sign_y,
                    "offset_x_mil": offset_x,
                    "offset_y_mil": offset_y,
                    "outline_max_residual_mil": residual,
                })
    return tuple(candidates)


def _resolve_outline_axis_transform(
    source_mm: Any,
    target_mil: Any,
    *,
    named_datums: Any = (),
    tolerance_mil: float = 0.15,
) -> dict[str, float | int]:
    """Resolve one outline transform, using concrete named datum pairs if needed.

    Datum provenance must be authenticated by the caller. This function accepts
    coordinates only and deliberately has no "verified" flag or path loader.
    """
    candidates = list(_outline_axis_transform_candidates(
        source_mm, target_mil, tolerance_mil=tolerance_mil,
    ))
    if not isinstance(named_datums, (list, tuple)) or len(named_datums) > 64:
        raise ValueError("Named datum pairs must be a bounded list.")
    if named_datums:
        if len(named_datums) < 3:
            raise ValueError("At least three independent named datum pairs are required.")
        names = set()
        source_points = []
        target_points = []
        parsed = []
        for index, datum in enumerate(named_datums):
            if not isinstance(datum, Mapping) or set(datum) != {
                "name", "source_point_mm", "target_point_mil"
            }:
                raise ValueError("Datum pairs require only a name and source/target coordinates.")
            name = datum["name"]
            if not isinstance(name, str) or not name.strip() or name in names:
                raise ValueError("Datum names must be nonempty and unique.")
            names.add(name)
            source_coordinates = datum["source_point_mm"]
            target_coordinates = datum["target_point_mil"]
            if (not isinstance(source_coordinates, (list, tuple)) or len(source_coordinates) != 2
                    or not isinstance(target_coordinates, (list, tuple)) or len(target_coordinates) != 2):
                raise ValueError("Each datum pair must contain two numeric x/y coordinates.")
            source_point = tuple(
                _finite_number(value, f"datum[{index}].source coordinate")
                for value in source_coordinates
            )
            target_point = tuple(
                _finite_number(value, f"datum[{index}].target coordinate")
                for value in target_coordinates
            )
            source_points.append(source_point)
            target_points.append(target_point)
            parsed.append((source_point, target_point))
        if len(set(source_points)) != len(source_points) or len(set(target_points)) != len(target_points):
            raise ValueError("Independent datum pairs must identify distinct point coordinates.")

        def non_collinear(points: list[tuple[float, float]]) -> bool:
            origin = points[0]
            span = max(
                max(point[0] for point in points) - min(point[0] for point in points),
                max(point[1] for point in points) - min(point[1] for point in points),
            )
            threshold = max(span * span * 1e-10, 1e-12)
            for first in range(1, len(points)):
                for second in range(first + 1, len(points)):
                    area_twice = (
                        (points[first][0] - origin[0]) * (points[second][1] - origin[1])
                        - (points[first][1] - origin[1]) * (points[second][0] - origin[0])
                    )
                    if abs(area_twice) > threshold:
                        return True
            return False

        if not non_collinear(source_points) or not non_collinear(target_points):
            raise ValueError("Named datum points must be non-collinear on both boards.")
        candidates = [
            candidate for candidate in candidates
            if all(
                math.hypot(
                    candidate["offset_x_mil"] + source[0] * candidate["sign_x"] * MIL_PER_MM - target[0],
                    candidate["offset_y_mil"] + source[1] * candidate["sign_y"] * MIL_PER_MM - target[1],
                ) <= tolerance_mil
                for source, target in parsed
            )
        ]
    if len(candidates) != 1:
        basis = "outline geometry" if not named_datums else "outline and named datum coordinates"
        raise ValueError(
            f"Coordinate-frame direction remains ambiguous under {basis} ({len(candidates)} candidates)."
        )
    return candidates[0]


def _component_layers(native_layers: Any) -> dict[str, int]:
    layers = _mapping_rows(native_layers, "layers", "id", allow_integer_key=True)
    result = {}
    # Pro reports outer and internal copper as SIGNAL. EPCB_LayerId identifies the surface.
    for side, layer_id in (("top", 1), ("bottom", 2)):
        row = layers.get(str(layer_id), {})
        if (type(row.get("id")) is not int or row.get("type") not in {side.upper(), "SIGNAL"}
                or row.get("locked") is not False or type(row.get("layerStatus")) is not int
                or row["layerStatus"] not in (1, 2)):
            raise ValueError(f"An enabled, unlocked {side} component layer with ID {layer_id} is required.")
        result[side] = layer_id
    return result


def prepare_jlceda_placement_batches(
    problem: PlacementProblem,
    candidate: Mapping[str, Any],
    geometry_check: Mapping[str, Any],
    native_target: Mapping[str, Any],
    footprint_crosswalk: Mapping[str, Any],
    coordinate_frame: Mapping[str, Any],
    *,
    constraints: Mapping[str, Any],
    optimizer_config: OptimizerConfig,
    max_operations: int = MAX_ACTION_OPERATIONS,
) -> dict[str, Any]:
    """Build fixed-action batches without invoking EDA or modifying a board."""
    if not isinstance(optimizer_config, OptimizerConfig):
        raise ValueError("The exact optimizer configuration is required to verify candidate identity.")
    optimizer_config.validate()
    if optimizer_config.exploratory_only:
        raise ValueError("EDA placement does not accept exploratory optimizer runs.")
    problem.validate()
    if not 1 <= max_operations <= MAX_ACTION_OPERATIONS:
        raise ValueError(f"Action batches must contain 1..{MAX_ACTION_OPERATIONS} operations.")
    if candidate.get("feasible") is not True or type(candidate.get("hard_violation_count")) is not int:
        raise ValueError("EDA placement requires a candidate that passes all hard constraints.")
    if (type(candidate.get("iteration")) is not int
            or not 0 <= candidate["iteration"] <= optimizer_config.iterations_per_candidate):
        raise ValueError("Candidate identity requires a bounded integer completed iteration count.")
    if candidate.get("problem_id") != problem.problem_id or candidate.get("source_sha256") != problem.source_sha256:
        raise ValueError("Candidate provenance does not match the normalized placement problem.")
    if (candidate.get("engine_id") != ENGINE_ID
            or candidate.get("engine_version") != ENGINE_VERSION
            or candidate.get("algorithm") != ALGORITHM_ID):
        raise ValueError("EDA placement requires a candidate from the current verified placement engine.")
    poses = _candidate_poses(problem, candidate)
    candidate_seed = candidate.get("seed")
    if type(candidate_seed) is not int:
        raise ValueError("Candidate identity requires its exact integer random seed.")
    seed_offset = candidate_seed - optimizer_config.random_seed
    if seed_offset < 0 or seed_offset % 104729:
        raise ValueError("Candidate random seed does not match the optimizer configuration.")
    candidate_index = seed_offset // 104729
    if candidate_index >= optimizer_config.candidate_count:
        raise ValueError("Candidate index is outside the configured candidate inventory.")
    expected_candidate_id = _candidate_digest(
        problem, poses, optimizer_config, candidate_index
    )[:20]
    if candidate.get("candidate_id") != expected_candidate_id:
        raise ValueError("Candidate identity digest does not match its exact pose map.")
    actual_hard_violations = hard_violations(
        problem, poses, optimizer_config.edge_clearance_mm
    )
    if (candidate["hard_violation_count"] != len(actual_hard_violations)
            or actual_hard_violations):
        raise ValueError("Recomputed hard constraints do not pass for the candidate pose map.")

    recomputed_geometry = verify_candidate_geometry(
        problem, candidate, edge_clearance_mm=optimizer_config.edge_clearance_mm
    )
    if (recomputed_geometry["status"] != "geometric_checks_pass"
            or recomputed_geometry["independent_geometry_violation_count"] != 0):
        raise ValueError("Recomputed independent geometry does not pass for the candidate pose map.")
    receipt_fields = (
        "candidate_id", "problem_id", "source_sha256", "pose_sha256",
        "edge_clearance_mm", "status", "independent_geometry_violation_count",
    )
    if any(geometry_check.get(field) != recomputed_geometry[field] for field in receipt_fields):
        raise ValueError("Independent geometry receipt is stale or belongs to different candidate poses.")

    # Digests bind the pose bytes, so replay the search to verify their optimizer origin.
    replayed_candidates = optimize_placement(problem, optimizer_config).get("candidates", [])
    matching_runs = [
        replayed for replayed in replayed_candidates
        if isinstance(replayed, Mapping) and replayed.get("seed") == candidate_seed
    ]
    if len(matching_runs) != 1 or _canonical_json(candidate) != _canonical_json(matching_runs[0]):
        raise ValueError("Candidate does not match an exact deterministic optimizer replay.")

    required_target = ("copy_id", "project_uuid", "pcb_uuid", "source_pcb_uuid", "source_sha256")
    if any(not isinstance(native_target.get(key), str) or not native_target[key] for key in required_target):
        raise ValueError("Exact saved-copy identity and source baseline are required.")
    if native_target.get("saved_native_copy") is not True:
        raise ValueError("JLCEDA placement is restricted to a saved native engineering copy.")
    if not _is_sha256(native_target["source_sha256"]):
        raise ValueError("Saved native-copy baseline must have an exact source SHA-256.")
    if native_target["pcb_uuid"] == native_target["source_pcb_uuid"]:
        raise ValueError("The target PCB must be distinct from its original source PCB.")

    frame_required = (
        "status", "source_id", "source_sha256", "target_pcb_uuid",
        "source_board_id", "source_project_sha256", "scale_x_mil_per_mm",
        "scale_y_mil_per_mm", "offset_x_mil", "offset_y_mil",
        "rotation_sign", "rotation_offset_degrees", "top_layer_id", "bottom_layer_id",
        "source_outline_sha256", "target_outline_sha256",
    )
    if any(key not in coordinate_frame for key in frame_required):
        raise ValueError("A complete measured source-to-EDA coordinate-frame receipt is required.")
    if coordinate_frame.get("status") != "observed":
        raise ValueError("Coordinate-frame transform must be observed in the target EDA copy.")
    if coordinate_frame.get("target_pcb_uuid") != native_target["pcb_uuid"]:
        raise ValueError("Coordinate-frame receipt belongs to a different target PCB.")
    if coordinate_frame.get("source_board_id") != problem.source_board_id:
        raise ValueError("Coordinate-frame receipt belongs to a different source Board identity.")
    if coordinate_frame.get("source_project_sha256") != problem.source_sha256:
        raise ValueError("Coordinate-frame receipt belongs to a different source project version.")
    if not _is_sha256(coordinate_frame.get("source_sha256")):
        raise ValueError("Coordinate-frame receipt must carry its exact source SHA-256.")
    scale_x = _finite_number(coordinate_frame["scale_x_mil_per_mm"], "scale_x_mil_per_mm")
    scale_y = _finite_number(coordinate_frame["scale_y_mil_per_mm"], "scale_y_mil_per_mm")
    offset_x = _finite_number(coordinate_frame["offset_x_mil"], "offset_x_mil")
    offset_y = _finite_number(coordinate_frame["offset_y_mil"], "offset_y_mil")
    rotation_sign = coordinate_frame["rotation_sign"]
    if not all(math.isclose(abs(scale), MIL_PER_MM, rel_tol=1e-6) for scale in (scale_x, scale_y)):
        raise ValueError("Coordinate-frame axis scales must preserve the physical mm-to-mil conversion.")
    if type(rotation_sign) is not int or rotation_sign not in {-1, 1}:
        raise ValueError("Coordinate-frame rotation_sign must be +/-1.")
    rotation_offset = _finite_number(
        coordinate_frame["rotation_offset_degrees"], "rotation_offset_degrees"
    )
    if not 0 <= rotation_offset < 360:
        raise ValueError("Coordinate-frame rotation offset must be within [0, 360).")

    raw_source_outline = tuple((point.x_mm, point.y_mm) for point in problem.board_outline)
    source_outline = _outline_points(raw_source_outline, "problem.board_outline")
    raw_target_outline = native_target.get("board_outline_geometry")
    if (not isinstance(raw_target_outline, (list, tuple)) or len(raw_target_outline) < 4
            or raw_target_outline[-1] != raw_target_outline[0]):
        raise ValueError("The live target board outline must explicitly close at its first vertex.")
    target_outline = _outline_points(raw_target_outline, "native_target.board_outline_geometry")
    if coordinate_frame.get("source_outline_sha256") != _outline_sha256(source_outline):
        raise ValueError("Coordinate-frame receipt is not bound to the placement problem board outline.")
    if coordinate_frame.get("target_outline_sha256") != _outline_sha256(target_outline):
        raise ValueError("Coordinate-frame receipt is not bound to the live target board outline.")
    if not _matches_outline_transform(source_outline, target_outline, scale_x=scale_x, scale_y=scale_y,
                                      offset_x=offset_x, offset_y=offset_y):
        raise ValueError("Observed target board outline does not match the source outline under the measured coordinate frame.")
    axis_transform = _resolve_outline_axis_transform(
        raw_source_outline, raw_target_outline,
        named_datums=coordinate_frame.get("axis_basis", ()),
    )
    if (axis_transform["sign_x"] != (1 if scale_x > 0 else -1)
            or axis_transform["sign_y"] != (1 if scale_y > 0 else -1)
            or abs(axis_transform["offset_x_mil"] - offset_x) > 0.15
            or abs(axis_transform["offset_y_mil"] - offset_y) > 0.15):
        raise ValueError("Coordinate-frame transform differs from the uniquely oriented outline and datum fit.")

    if footprint_crosswalk.get("status") != "observed":
        raise ValueError("Exact source-to-native Footprint crosswalk must be observed.")
    if footprint_crosswalk.get("project_uuid") != native_target["project_uuid"]:
        raise ValueError("Footprint crosswalk belongs to a different native project.")
    if footprint_crosswalk.get("pcb_uuid") != native_target["pcb_uuid"]:
        raise ValueError("Footprint crosswalk belongs to a different target PCB.")
    if not _is_sha256(footprint_crosswalk.get("receipt_sha256")):
        raise ValueError("Footprint crosswalk requires a hash-pinned EDA readback receipt.")
    if (footprint_crosswalk.get("connectivity_comparison_status") != "pass"
            or footprint_crosswalk.get("footprint_resolution_status") != "observed"
            or not _is_sha256(footprint_crosswalk.get("native_netlist_sha256"))
            or not _is_sha256(footprint_crosswalk.get("connectivity_comparison_sha256"))):
        raise ValueError("Footprint crosswalk requires passing native-connectivity and exact-library evidence.")

    side_layer = _component_layers(native_target.get("layers"))
    source_side_layers = {
        "top": str(coordinate_frame["top_layer_id"]),
        "bottom": str(coordinate_frame["bottom_layer_id"]),
    }
    if source_side_layers != {key: str(value) for key, value in side_layer.items()}:
        raise ValueError("Observed source-side mapping differs from the exact enabled target copper-layer IDs.")

    native_components = _mapping_rows(native_target.get("components"), "components", "designator")
    crosswalk = _mapping_rows(footprint_crosswalk.get("components"), "crosswalk components", "reference")
    expected_references = {component.reference for component in problem.components}
    if set(native_components) != expected_references or set(crosswalk) != expected_references:
        raise ValueError("Schematic, native PCB and exact footprint-crosswalk inventories must match.")
    footprint_sources = _mapping_rows(
        native_target.get("footprint_geometry_sources"), "native Footprint geometry sources", "uuid"
    )
    expected_footprints = {row.get("footprint_uuid") for row in native_components.values()}
    if set(footprint_sources) != expected_footprints:
        raise ValueError("Every exact target Footprint must have one source-bound native geometry receipt.")
    for footprint_uuid, source_row in footprint_sources.items():
        if (source_row.get("status") != "observed"
                or not isinstance(source_row.get("library_uuid"), str)
                or not source_row["library_uuid"]
                or not _is_sha256(source_row.get("source_sha256"))):
            raise ValueError(f"Native Footprint source geometry is incomplete for {footprint_uuid}.")
    component_by_reference = {component.reference: component for component in problem.components}
    operations = []
    for reference in sorted(expected_references):
        component = component_by_reference[reference]
        native = native_components[reference]
        binding = crosswalk[reference]
        if not isinstance(native.get("id"), str) or not native["id"]:
            raise ValueError(f"Native component {reference} has no exact primitive identity.")
        if binding.get("status") != "observed" or binding.get("device_library_status") != "observed":
            raise ValueError(f"Component {reference} footprint crosswalk is not observed.")
        if binding.get("evidence_sha256") != footprint_crosswalk["receipt_sha256"]:
            raise ValueError(f"Component {reference} footprint identity is not bound to the crosswalk receipt.")
        if binding.get("source_footprint_id") != component.footprint_id:
            raise ValueError(f"Component {reference} source Footprint identity does not match the crosswalk.")
        if binding.get("native_footprint_uuid") != native.get("footprint_uuid"):
            raise ValueError(f"Component {reference} native Footprint UUID differs from the crosswalk.")
        if footprint_sources[native["footprint_uuid"]]["library_uuid"] != native.get("footprint_library_uuid"):
            raise ValueError(f"Component {reference} Footprint geometry came from a different native library.")
        if binding.get("native_device_uuid") != native.get("device_uuid"):
            raise ValueError(f"Component {reference} native Device UUID differs from the crosswalk.")
        if component.device_id is None or binding.get("source_device_id") != component.device_id:
            raise ValueError(f"Component {reference} has no exact source Device-to-native Device mapping.")
        if component.device_library_status != "observed" or component.footprint_library_status != "observed":
            raise ValueError(f"Component {reference} Device/Footprint library mapping is not fully observed.")
        pose = poses[component.component_id]
        side = pose.side
        if side not in side_layer:
            raise ValueError(f"Component {reference} candidate side has no exact target copper layer.")
        if pose.rotation not in component.allowed_rotations:
            raise ValueError(f"Component {reference} rotation is absent from the verified allowed set.")
        geometry = problem.geometries[component.geometry_id]
        expected_pad_positions = []
        source_pad_bindings = []
        for pad in geometry.pads:
            world_center = transform_point(
                Point(pad.local_x_mm, pad.local_y_mm), pose
            )
            pad_geometry = _native_pad_geometry(pad, scale_x=scale_x, scale_y=scale_y)
            expected_pad_positions.append({
                "source_pad_id": pad.primitive_id,
                "number": pad.number,
                "x": round(offset_x + world_center.x_mm * scale_x, 4),
                "y": round(offset_y + world_center.y_mm * scale_y, 4),
                "geometry": pad_geometry,
            })
            source_pad_bindings.append({
                "source_pad_id": pad.primitive_id,
                "number": pad.number,
                "local_x_mm": pad.local_x_mm,
                "local_y_mm": pad.local_y_mm,
                "geometry": pad_geometry,
            })
        _bind_native_pad_geometry(
            source_pad_bindings,
            native.get("pads"),
            component_reference=reference,
            component_x=_finite_number(native.get("x"), f"{reference}.native_x"),
            component_y=_finite_number(native.get("y"), f"{reference}.native_y"),
            component_rotation=_finite_number(native.get("rotation"), f"{reference}.native_rotation"),
            component_layer=native.get("layer"),
            scale_x=scale_x,
            scale_y=scale_y,
        )
        for expected, binding in zip(expected_pad_positions, source_pad_bindings):
            expected["native_pad_id"] = binding["native_pad_id"]
        operations.append({
            "kind": "place_on_layer",
            "component_id": native["id"],
            "x": round(offset_x + pose.x_mm * scale_x, 4),
            "y": round(offset_y + pose.y_mm * scale_y, 4),
            "rotation": round((rotation_sign * pose.rotation + rotation_offset) % 360, 4),
            "layer": side_layer[side],
            "expected_pad_positions": expected_pad_positions,
        })

    batches = []
    for offset in range(0, len(operations), max_operations):
        batch_operations = operations[offset:offset + max_operations]
        canonical = json.dumps(
            batch_operations, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
        batches.append({
            "copy_id": native_target["copy_id"],
            "pcb_uuid": native_target["pcb_uuid"],
            "operation_offset": offset,
            "operation_count": len(batch_operations),
            "operations_sha256": hashlib.sha256(canonical).hexdigest(),
            "operations": batch_operations,
            "constraints": dict(constraints),
        })
    return {
        "status": "preview_batches_prepared",
        "writes_performed": False,
        "target_project_uuid": native_target["project_uuid"],
        "target_pcb_uuid": native_target["pcb_uuid"],
        "source_pcb_uuid": native_target["source_pcb_uuid"],
        "coordinate_frame_source_id": coordinate_frame["source_id"],
        "component_count": len(operations),
        "batch_count": len(batches),
        "batches": batches,
        "limitation": "Batches require a fresh native EDA preview, source-hash check, application, full readback, save and independent reopen verification.",
    }


def _mapping_rows(
    value: Any,
    label: str,
    key_field: str,
    *,
    allow_integer_key: bool = False,
) -> dict[str, Mapping[str, Any]]:
    if not isinstance(value, list):
        raise ValueError(f"{label} must be a JSON array.")
    result = {}
    for row in value:
        if not isinstance(row, dict):
            raise ValueError(f"{label} contains a non-object row.")
        key = row.get(key_field)
        if allow_integer_key and type(key) is int:
            key = str(key)
        if not isinstance(key, str) or not key or key in result:
            raise ValueError(f"{label} has a missing or duplicate {key_field}.")
        result[key] = row
    return result


def _candidate_poses(
    problem: PlacementProblem,
    candidate: Mapping[str, Any],
) -> dict[str, Pose]:
    raw_poses = candidate.get("poses")
    expected_ids = {component.component_id for component in problem.components}
    if not isinstance(raw_poses, dict) or set(raw_poses) != expected_ids:
        raise ValueError("Candidate poses must cover the full exact component inventory.")

    poses = {}
    for component_id, row in raw_poses.items():
        if not isinstance(row, dict):
            raise ValueError(f"Candidate pose for {component_id} must be an object.")
        pose = Pose(
            _finite_number(row.get("x_mm"), f"{component_id}.x_mm"),
            _finite_number(row.get("y_mm"), f"{component_id}.y_mm"),
            row.get("rotation"),
            row.get("side"),
        )
        pose.validate()
        poses[component_id] = pose
    return poses


def _finite_number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{label} must be a finite number.")
    return float(value)


def _is_sha256(value: Any) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(
        character in "0123456789abcdef" for character in value
    )


def _canonical_json(value: Mapping[str, Any]) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
