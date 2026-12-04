"""Independent convex-polygon check for normalized placement candidates."""
from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Mapping, Sequence

from tools.placement_engine import PlacementProblem


Point2 = tuple[float, float]
Polygon = tuple[Point2, ...]


def verify_candidate_geometry(
    problem: PlacementProblem,
    candidate: Mapping[str, Any],
    *,
    edge_clearance_mm: float,
) -> dict[str, Any]:
    """Recheck board containment, courtyard spacing, keepouts, holes, and relations."""
    if (isinstance(edge_clearance_mm, bool)
            or not isinstance(edge_clearance_mm, (int, float))
            or not math.isfinite(edge_clearance_mm) or edge_clearance_mm < 0):
        raise ValueError("Edge clearance must be a finite non-negative millimeter value.")
    raw_poses = candidate.get("poses")
    if not isinstance(raw_poses, dict):
        raise ValueError("Candidate has no pose map.")
    component_by_id = {item.component_id: item for item in problem.components}
    expected_ids = set(component_by_id)
    if set(raw_poses) != expected_ids:
        raise ValueError("Candidate pose identities do not equal the full component inventory.")

    board = _open_polygon(tuple((point.x_mm, point.y_mm) for point in problem.board_outline))
    _require_simple(board, "Board outline")
    poses = {}
    polygons = {}
    violations = []
    fixed_hole_pad_bindings = {
        (hole.component_id, hole.pad_primitive_id)
        for hole in problem.fixed_mechanical_holes
        if hole.component_id is not None and hole.pad_primitive_id is not None
    }
    if problem.minimum_through_hole_diameter_mm is not None:
        for component in problem.components:
            for pad in problem.geometries[component.geometry_id].pads:
                if pad.plated is False:
                    continue
                if pad.plated is not True:
                    if pad.hole_diameter_mm is not None:
                        violations.append({
                            "code": "unknown_through_hole_diameter",
                            "objects": [component.component_id, pad.primitive_id],
                        })
                    continue
                if pad.hole_diameter_mm is None:
                    violations.append({
                        "code": "unknown_through_hole_diameter",
                        "objects": [component.component_id, pad.primitive_id],
                    })
                elif pad.hole_diameter_mm + 1e-9 < problem.minimum_through_hole_diameter_mm:
                    violations.append({
                        "code": "through_hole_diameter",
                        "objects": [component.component_id, pad.primitive_id],
                    })
    for component_id, component in component_by_id.items():
        row = raw_poses[component_id]
        if not isinstance(row, dict):
            violations.append({"code": "invalid_pose", "objects": [component_id]})
            continue
        raw_x, raw_y = row.get("x_mm"), row.get("y_mm")
        if type(raw_x) not in {int, float} or type(raw_y) not in {int, float}:
            violations.append({"code": "invalid_pose", "objects": [component_id]})
            continue
        try:
            x_mm, y_mm = float(raw_x), float(raw_y)
        except OverflowError:
            violations.append({"code": "invalid_pose", "objects": [component_id]})
            continue
        rotation, side = row.get("rotation"), row.get("side")
        if type(rotation) is not int or not isinstance(side, str):
            violations.append({"code": "invalid_pose", "objects": [component_id]})
            continue
        pose = (x_mm, y_mm, rotation, side)
        if not math.isfinite(pose[0]) or not math.isfinite(pose[1]):
            violations.append({"code": "nonfinite_pose", "objects": [component_id]})
            continue
        if pose[2] not in {0, 90, 180, 270} or pose[3] not in {"top", "bottom"}:
            violations.append({"code": "invalid_pose", "objects": [component_id]})
            continue
        if component.side in {"top", "bottom"} and pose[3] != component.side:
            violations.append({"code": "side_constraint", "objects": [component_id]})
        if pose[2] not in component.allowed_rotations:
            violations.append({"code": "rotation_constraint", "objects": [component_id]})
        if component.locked and component.fixed_pose is not None:
            fixed = component.fixed_pose
            if (pose[0], pose[1], pose[2], pose[3]) != (
                fixed.x_mm, fixed.y_mm, fixed.rotation, fixed.side
            ):
                violations.append({"code": "locked_pose_changed", "objects": [component_id]})
        poses[component_id] = pose
        geometry = problem.geometries[component.geometry_id]
        courtyard = _transform_polygon(
            tuple((point.x_mm, point.y_mm) for point in geometry.courtyard),
            pose,
        )
        _require_simple(courtyard, f"Courtyard {component.reference}")
        polygons[component_id] = courtyard
        datum_anchors = tuple(
            item for item in problem.edge_anchors
            if item.hard and item.component_id == component_id and item.edge == "outline"
        )
        datum = datum_anchors[0] if len(datum_anchors) == 1 else None
        match = (
            _independent_edge_datum_match(problem, datum, pose)
            if datum is not None and datum.status != "unknown" else None
        )
        if datum is not None:
            if datum.status == "unknown":
                violations.append({"code": "unknown_board_edge_datum", "objects": [datum.anchor_id]})
            elif match is None:
                violations.append({"code": "board_edge_datum", "objects": [datum.anchor_id]})
            elif not _independent_courtyard_respects_edge_datum(
                geometry.courtyard, pose, board, datum, match, edge_clearance_mm,
            ):
                violations.append({"code": "outside_board", "objects": [component_id]})
        if datum is None or datum.status == "unknown":
            if not _inside_polygon(courtyard, board):
                violations.append({"code": "outside_board", "objects": [component_id]})
            elif edge_clearance_mm > 0 and any(
                _distance_to_boundary(point, board) + 1e-9 < edge_clearance_mm
                for point in courtyard
            ):
                violations.append({"code": "board_edge_clearance", "objects": [component_id]})

    component_ids = list(polygons)
    for index, left_id in enumerate(component_ids):
        for right_id in component_ids[index + 1:]:
            left, right = polygons[left_id], polygons[right_id]
            gap = problem.minimum_component_gap_mm
            if _polygons_intersect(left, right) or (
                gap > 0 and _polygon_distance(left, right) + 1e-9 < gap
            ):
                violations.append({"code": "courtyard_collision", "objects": [left_id, right_id]})

    for component_id, polygon in polygons.items():
        for keepout in problem.keepouts:
            keepout_polygon = _open_polygon(tuple(
                (point.x_mm, point.y_mm) for point in keepout.polygon
            ))
            _require_simple(keepout_polygon, f"Keepout {keepout.keepout_id}")
            if _polygons_intersect(polygon, keepout_polygon) or (
                keepout.clearance_mm > 0
                and _polygon_distance(polygon, keepout_polygon) + 1e-9 < keepout.clearance_mm
            ):
                violations.append({
                    "code": "keepout_collision",
                    "objects": [component_id, keepout.keepout_id],
                })

    if problem.minimum_different_net_pad_clearance_mm is not None:
        copper_pads = []
        for component in problem.components:
            pose = poses.get(component.component_id)
            if pose is None:
                continue
            geometry = problem.geometries[component.geometry_id]
            for pad in geometry.pads:
                has_copper = not (pad.hole_diameter_mm is not None and pad.plated is False)
                has_copper = has_copper and (
                    _independent_pad_copper_layer_mapping_unknown(pad)
                    or any(layer.endswith(".Cu") for layer in pad.copper_layers)
                )
                if has_copper:
                    for polygon in _independent_pad_copper_primitive_polygons(pad, pose):
                        bounds = (
                            min(point[0] for point in polygon),
                            min(point[1] for point in polygon),
                            max(point[0] for point in polygon),
                            max(point[1] for point in polygon),
                        )
                        copper_pads.append((component.component_id, pad, polygon, bounds))
        for index, left in enumerate(copper_pads):
            for right in copper_pads[index + 1:]:
                left_component, left_pad, left_polygon, left_bounds = left
                right_component, right_pad, right_polygon, right_bounds = right
                if left_pad.net_id is not None and left_pad.net_id == right_pad.net_id:
                    continue
                if _bounds_distance(left_bounds, right_bounds) >= problem.minimum_different_net_pad_clearance_mm:
                    continue
                if (_independent_pad_copper_layer_mapping_unknown(left_pad)
                        or _independent_pad_copper_layer_mapping_unknown(right_pad)):
                    violations.append({
                        "code": "unknown_pad_copper_layer",
                        "objects": [left_component, left_pad.primitive_id,
                                    right_component, right_pad.primitive_id],
                    })
                    continue
                if not _independent_copper_layers_overlap(
                    left_pad.copper_layers,
                    poses[left_component][3],
                    right_pad.copper_layers,
                    poses[right_component][3],
                ):
                    continue
                distance = _polygon_distance(left_polygon, right_polygon)
                if distance + 1e-9 < problem.minimum_different_net_pad_clearance_mm:
                    violations.append({
                        "code": "different_net_pad_clearance",
                        "objects": [left_component, left_pad.primitive_id,
                                    right_component, right_pad.primitive_id],
                    })

    for component_id, pose in poses.items():
        geometry = problem.geometries[component_by_id[component_id].geometry_id]
        for pad in geometry.pads:
            is_npth = pad.hole_diameter_mm is not None and pad.plated is False
            copper_layer_unknown = _independent_pad_copper_layer_mapping_unknown(pad)
            if is_npth:
                continue
            for hole in problem.fixed_mechanical_holes:
                if (hole.surface_copper_keepout_diameter_mm is None
                        or not _independent_pad_may_intersect_keepout(pad, pose[3], hole)):
                    continue
                center = (hole.center.x_mm, hole.center.y_mm)
                keepout_radius = hole.surface_copper_keepout_diameter_mm / 2
                for polygon in _independent_pad_copper_primitive_polygons(pad, pose):
                    distance = (
                        0.0 if _point_in_polygon(center, polygon)
                        else _distance_to_boundary(center, polygon)
                    )
                    if distance >= keepout_radius - 1e-9:
                        continue
                    code = (
                        "unknown_pad_copper_layer"
                        if copper_layer_unknown
                        else "fixed_hole_surface_copper_keepout"
                    )
                    violations.append({
                        "code": code,
                        "objects": [hole.hole_id, component_id, pad.primitive_id],
                    })
                    break

    if problem.minimum_copper_edge_clearance_mm is not None:
        required_clearance = problem.minimum_copper_edge_clearance_mm
        for component in problem.components:
            pose = poses.get(component.component_id)
            if pose is None:
                continue
            for pad in problem.geometries[component.geometry_id].pads:
                if pad.hole_diameter_mm is not None and pad.plated is False:
                    continue
                if pad.copper_layers and not any(layer.endswith(".Cu") for layer in pad.copper_layers):
                    continue
                for polygon in _independent_pad_copper_primitive_polygons(pad, pose):
                    if (not _inside_polygon(polygon, board)
                            or _polygon_boundary_distance(polygon, board) + 1e-9 < required_clearance):
                        violations.append({
                            "code": "copper_edge_clearance",
                            "objects": [component.component_id, pad.primitive_id],
                        })
                        break

    if problem.minimum_hole_gap_mm is not None:
        holes = []
        for component in problem.components:
            pose = poses.get(component.component_id)
            if pose is None:
                continue
            geometry = problem.geometries[component.geometry_id]
            for pad in geometry.pads:
                if (pad.hole_diameter_mm is not None
                        and (component.component_id, pad.primitive_id) not in fixed_hole_pad_bindings):
                    center = _transform_point((pad.local_x_mm, pad.local_y_mm), pose)
                    holes.append((
                        component.component_id,
                        pad.primitive_id,
                        center,
                        pad.hole_diameter_mm,
                    ))
        holes.extend(
            (hole.hole_id, "drill", (hole.center.x_mm, hole.center.y_mm), hole.drill_diameter_mm)
            for hole in problem.fixed_mechanical_holes
        )
        for index, left in enumerate(holes):
            for right in holes[index + 1:]:
                required = (left[3] + right[3]) / 2 + problem.minimum_hole_gap_mm
                if _distance(left[2], right[2]) + 1e-9 < required:
                    violations.append({
                        "code": "hole_clearance",
                        "objects": [left[0], left[1], right[0], right[1]],
                    })
    if problem.minimum_hole_copper_clearance_mm is not None:
        holes = []
        copper_pads = []
        for component in problem.components:
            pose = poses.get(component.component_id)
            if pose is None:
                continue
            for pad in problem.geometries[component.geometry_id].pads:
                if (pad.hole_diameter_mm is not None
                        and (component.component_id, pad.primitive_id) not in fixed_hole_pad_bindings):
                    holes.append((
                        component.component_id,
                        pad.primitive_id,
                        _transform_point((pad.local_x_mm, pad.local_y_mm), pose),
                        pad.hole_diameter_mm,
                        pad.net_id,
                    ))
                has_copper = not (pad.hole_diameter_mm is not None and pad.plated is False)
                if pad.copper_layers:
                    has_copper = has_copper and any(
                        layer.endswith(".Cu") for layer in pad.copper_layers
                    )
                if has_copper:
                    copper_pads.append((
                        component.component_id,
                        pad.primitive_id,
                        _independent_pad_copper_polygon(pad, pose),
                        pad.net_id,
                    ))
        holes.extend(
            (
                hole.hole_id,
                "drill",
                (hole.center.x_mm, hole.center.y_mm),
                hole.drill_diameter_mm,
                None,
            )
            for hole in problem.fixed_mechanical_holes
        )
        for hole_component, hole_id, center, diameter, hole_net in holes:
            for copper_component, copper_id, polygon, copper_net in copper_pads:
                if (
                    hole_component == copper_component and hole_id == copper_id
                ) or (
                    hole_net is not None and hole_net == copper_net
                ):
                    continue
                distance = 0.0 if _point_in_polygon(center, polygon) else _distance_to_boundary(center, polygon)
                required = diameter / 2 + problem.minimum_hole_copper_clearance_mm
                if distance < required - 1e-9:
                    violations.append({
                        "code": "hole_to_copper_clearance",
                        "objects": [hole_component, hole_id, copper_component, copper_id],
                    })

    for relation in problem.relations:
        if not relation.hard:
            continue
        if relation.status == "unknown":
            violations.append({
                "code": "unknown_hard_relation",
                "objects": [relation.relation_id],
            })
            continue
        related = [poses[item] for item in relation.components if item in poses]
        if len(related) != len(relation.components):
            continue
        if relation.kind == "same_side" and len({item[3] for item in related}) != 1:
            violations.append({"code": "hard_side_relation", "objects": [relation.relation_id]})
        if relation.kind == "near":
            maximum = max(
                _distance((left[0], left[1]), (right[0], right[1]))
                for index, left in enumerate(related)
                for right in related[index + 1:]
            )
            if maximum > relation.maximum_distance_mm + 1e-9:
                violations.append({"code": "hard_near_relation", "objects": [relation.relation_id]})

    xmin = min(point[0] for point in board)
    ymin = min(point[1] for point in board)
    xmax = max(point[0] for point in board)
    ymax = max(point[1] for point in board)
    for anchor in problem.edge_anchors:
        if not anchor.hard or anchor.edge == "outline":
            continue
        pose = poses.get(anchor.component_id)
        polygon = polygons.get(anchor.component_id)
        if pose is None or polygon is None:
            continue
        if anchor.status == "unknown":
            violations.append({"code": "unknown_hard_edge_anchor", "objects": [anchor.anchor_id]})
            continue
        if anchor.edge == "left":
            distance = min(point[0] for point in polygon) - xmin
        elif anchor.edge == "right":
            distance = xmax - max(point[0] for point in polygon)
        elif anchor.edge == "top":
            distance = ymax - max(point[1] for point in polygon)
        else:
            distance = min(point[1] for point in polygon) - ymin
        if distance > anchor.max_distance_mm + 1e-9:
            violations.append({"code": "hard_edge_anchor", "objects": [anchor.anchor_id]})

    pose_sha256 = None
    if set(poses) == expected_ids:
        canonical_poses = {
            component_id: {
                "x_mm": pose[0],
                "y_mm": pose[1],
                "rotation": pose[2],
                "side": pose[3],
            }
            for component_id, pose in sorted(poses.items())
        }
        canonical_bytes = json.dumps(
            canonical_poses, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
        pose_sha256 = hashlib.sha256(canonical_bytes).hexdigest()

    return {
        "status": "geometric_checks_pass" if not violations else "geometric_checks_fail",
        "candidate_id": candidate.get("candidate_id"),
        "problem_id": problem.problem_id,
        "source_sha256": problem.source_sha256,
        "pose_sha256": pose_sha256,
        "edge_clearance_mm": float(edge_clearance_mm),
        "component_count": len(poses),
        "independent_geometry_violation_count": len(violations),
        "violations": violations,
        "limitations": [
            "This independent check covers supplied simple courtyards, board outline and edge datums, pad copper edge clearance, keepouts, hole gaps, different-net pad clearances, and hard relations.",
            "It does not evaluate copper connectivity, routing, native EDA DRC, or unverified hard constraints.",
        ],
    }


def _transform_polygon(points: Polygon, pose) -> Polygon:
    return tuple(_transform_point(point, pose) for point in points)


def _transform_point(point: Point2, pose) -> Point2:
    x, y = point
    angle = math.radians(pose[2])
    rotated_x = x * math.cos(angle) - y * math.sin(angle)
    rotated_y = x * math.sin(angle) + y * math.cos(angle)
    if pose[3] == "bottom":
        rotated_x = -rotated_x
    return pose[0] + rotated_x, pose[1] + rotated_y


def _independent_edge_datum_match(problem, anchor, pose):
    if anchor.local_segment is None or anchor.local_inward_normal is None:
        return None
    local_start = (anchor.local_segment[0].x_mm, anchor.local_segment[0].y_mm)
    local_end = (anchor.local_segment[1].x_mm, anchor.local_segment[1].y_mm)
    datum_start = _transform_point(local_start, pose)
    datum_end = _transform_point(local_end, pose)
    datum_dx, datum_dy = datum_end[0] - datum_start[0], datum_end[1] - datum_start[1]
    datum_length = math.hypot(datum_dx, datum_dy)
    normal = (anchor.local_inward_normal.x_mm, anchor.local_inward_normal.y_mm)
    origin_pose = (0.0, 0.0, pose[2], pose[3])
    zero = _transform_point((0.0, 0.0), origin_pose)
    mapped_normal = _transform_point(normal, origin_pose)
    inward = (mapped_normal[0] - zero[0], mapped_normal[1] - zero[1])
    outline = tuple((point.x_mm, point.y_mm) for point in problem.board_outline)
    orientation = 1 if _signed_area(outline) > 0 else -1
    matches = []
    for index, (start, end) in enumerate(_edges(outline)):
        edge_dx, edge_dy = end[0] - start[0], end[1] - start[1]
        edge_length = math.hypot(edge_dx, edge_dy)
        if edge_length <= 1e-9 or edge_length + anchor.max_distance_mm < datum_length:
            continue
        if abs(datum_dx * edge_dy - datum_dy * edge_dx) > datum_length * edge_length * 1e-7:
            continue
        edge_inward = (-orientation * edge_dy / edge_length,
                       orientation * edge_dx / edge_length)
        if inward[0] * edge_inward[0] + inward[1] * edge_inward[1] < 1 - 1e-7:
            continue
        start_dx, start_dy = datum_start[0] - start[0], datum_start[1] - start[1]
        end_dx, end_dy = datum_end[0] - start[0], datum_end[1] - start[1]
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
    return matches[0] if len(matches) == 1 else None


def _independent_courtyard_respects_edge_datum(courtyard, pose, board, anchor, match, clearance):
    courtyard = tuple((point.x_mm, point.y_mm) for point in courtyard)
    edge_index, edge_start, edge_end, datum_start, datum_end, inward = match
    datum_dx, datum_dy = datum_end[0] - datum_start[0], datum_end[1] - datum_start[1]
    datum_length = math.hypot(datum_dx, datum_dy)
    datum_unit = (datum_dx / datum_length, datum_dy / datum_length)
    local_start = (anchor.local_segment[0].x_mm, anchor.local_segment[0].y_mm)
    local_end = (anchor.local_segment[1].x_mm, anchor.local_segment[1].y_mm)
    local_dx, local_dy = local_end[0] - local_start[0], local_end[1] - local_start[1]
    local_length = math.hypot(local_dx, local_dy)
    local_unit = (local_dx / local_length, local_dy / local_length)
    outward_local = (-anchor.local_inward_normal.x_mm, -anchor.local_inward_normal.y_mm)
    max_overhang = max(0.0, *(
        (point[0] - local_start[0]) * outward_local[0]
        + (point[1] - local_start[1]) * outward_local[1]
        for point in courtyard
    ))
    along_values = [
        (point[0] - local_start[0]) * local_unit[0]
        + (point[1] - local_start[1]) * local_unit[1]
        for point in courtyard
    ]
    min_along, max_along = min(along_values), max(along_values)
    outward = (-inward[0], -inward[1])
    polygon = _transform_polygon(courtyard, pose)
    samples = list(polygon)
    for left, right in _edges(polygon):
        samples.extend((
            (left[0] * 0.75 + right[0] * 0.25, left[1] * 0.75 + right[1] * 0.25),
            ((left[0] + right[0]) / 2, (left[1] + right[1]) / 2),
            (left[0] * 0.25 + right[0] * 0.75, left[1] * 0.25 + right[1] * 0.75),
        ))
    board_edges = tuple(_edges(board))
    for point in samples:
        if _point_in_polygon(point, board):
            if any(
                index != edge_index and _point_segment_distance(point, start, end) + 1e-9 < clearance
                for index, (start, end) in enumerate(board_edges)
            ):
                return False
            continue
        closest_index, closest_distance = min(
            ((index, _point_segment_distance(point, start, end))
             for index, (start, end) in enumerate(board_edges)),
            key=lambda item: item[1],
        )
        if closest_index != edge_index:
            return False
        relative = (point[0] - edge_start[0], point[1] - edge_start[1])
        outward_distance = relative[0] * outward[0] + relative[1] * outward[1]
        along_datum = (
            (point[0] - datum_start[0]) * datum_unit[0]
            + (point[1] - datum_start[1]) * datum_unit[1]
        )
        if (outward_distance < -anchor.max_distance_mm - 1e-9
                or outward_distance > max_overhang + anchor.max_distance_mm + 1e-9
                or along_datum < min_along - anchor.max_distance_mm - 1e-9
                or along_datum > max_along + anchor.max_distance_mm + 1e-9
                or closest_distance > max_overhang + anchor.max_distance_mm + 1e-9):
            return False
    return True


def _independent_pad_copper_polygon(pad, pose) -> Polygon:
    polygons = _independent_pad_copper_primitive_polygons(pad, pose)
    if len(polygons) == 1:
        return polygons[0]
    return tuple(_convex_hull_points([point for polygon in polygons for point in polygon]))


def _independent_pad_copper_primitive_polygons(pad, pose):
    local_rotation = math.radians(pad.local_rotation_degrees)
    local_polygons = (
        pad.custom_copper_polygons_local_mm
        if pad.shape == "custom" and pad.custom_copper_polygons_local_mm
        else (_independent_pad_local_boundary(pad),)
    )
    polygons=[]
    for local_polygon in local_polygons:
        points=[]
        for offset_x, offset_y in local_polygon:
            local = (
                pad.local_x_mm + offset_x * math.cos(local_rotation) - offset_y * math.sin(local_rotation),
                pad.local_y_mm + offset_x * math.sin(local_rotation) + offset_y * math.cos(local_rotation),
            )
            points.append(_transform_point(local, pose))
        polygons.append(tuple(points))
    return tuple(polygons)


def _convex_hull_points(points):
    unique = sorted(set(points))
    if len(unique) < 3:
        raise ValueError("Custom pad copper primitives do not form a usable hull.")
    lower=[]
    for point in unique:
        while len(lower) >= 2 and _cross(lower[-2],lower[-1],point) <= 1e-12:
            lower.pop()
        lower.append(point)
    upper=[]
    for point in reversed(unique):
        while len(upper) >= 2 and _cross(upper[-2],upper[-1],point) <= 1e-12:
            upper.pop()
        upper.append(point)
    return tuple(lower[:-1]+upper[:-1])


def _cross(origin, left, right):
    return ((left[0]-origin[0])*(right[1]-origin[1])
            -(left[1]-origin[1])*(right[0]-origin[0]))


def _independent_pad_local_boundary(pad):
    half_width, half_height = pad.width_mm / 2, pad.height_mm / 2
    if pad.shape in {"rect", "custom"}:
        return (
            (-half_width, -half_height),
            (half_width, -half_height),
            (half_width, half_height),
            (-half_width, half_height),
        )
    if pad.shape == "circle":
        count = 24
        expanded_radius = half_width / math.cos(math.pi / count)
        return tuple(
            (expanded_radius * math.cos(2 * math.pi * index / count),
             expanded_radius * math.sin(2 * math.pi * index / count))
            for index in range(count)
        )
    if pad.shape == "custom":
        return (
            (-half_width, -half_height),
            (half_width, -half_height),
            (half_width, half_height),
            (-half_width, half_height),
        )
    count = 8
    radius = min(half_width, half_height)
    expanded_radius = radius / math.cos(math.pi / (2 * count))
    straight_half_length = abs(half_width - half_height)
    points = []
    for center_x, start_angle in (
        (straight_half_length, -math.pi / 2),
        (-straight_half_length, math.pi / 2),
    ):
        for index in range(count + 1):
            angle = start_angle + math.pi * index / count
            x = center_x + expanded_radius * math.cos(angle)
            y = expanded_radius * math.sin(angle)
            points.append((x, y) if half_width >= half_height else (-y, x))
    return tuple(points)


def _independent_copper_layers_overlap(first_layers, first_side, second_layers, second_side):
    if not first_layers or not second_layers:
        return True
    first_copper = {layer for layer in first_layers if layer.endswith(".Cu")}
    second_copper = {layer for layer in second_layers if layer.endswith(".Cu")}
    if first_side == "bottom":
        first_copper = {"B.Cu" if layer == "F.Cu" else "F.Cu" if layer == "B.Cu" else layer
                        for layer in first_copper}
    if second_side == "bottom":
        second_copper = {"B.Cu" if layer == "F.Cu" else "F.Cu" if layer == "B.Cu" else layer
                         for layer in second_copper}
    if not first_copper or not second_copper:
        return False
    if "*.Cu" in first_copper or "*.Cu" in second_copper:
        return True
    return bool(first_copper & second_copper)


def _independent_pad_copper_layer_mapping_unknown(pad):
    return not pad.copper_layers and not (
        pad.hole_diameter_mm is not None and pad.plated is False
    )


def _independent_pad_may_intersect_keepout(pad, side, keepout):
    if "pads" not in keepout.surface_copper_keepout_disallow:
        return False
    if _independent_pad_copper_layer_mapping_unknown(pad):
        return True
    copper_layers = {layer for layer in pad.copper_layers if layer.endswith(".Cu")}
    if side == "bottom":
        copper_layers = {
            "B.Cu" if layer == "F.Cu" else "F.Cu" if layer == "B.Cu" else layer
            for layer in copper_layers
        }
    return "*.Cu" in copper_layers or bool(copper_layers & set(keepout.surface_copper_keepout_layers))


def _bounds_distance(first, second):
    delta_x = max(first[0] - second[2], second[0] - first[2], 0.0)
    delta_y = max(first[1] - second[3], second[1] - first[3], 0.0)
    return math.hypot(delta_x, delta_y)


def _open_polygon(points: Polygon) -> Polygon:
    if len(points) > 3 and _distance(points[0], points[-1]) <= 1e-9:
        return points[:-1]
    return points


def _require_simple(polygon: Polygon, label: str) -> None:
    if len(polygon) < 3:
        raise ValueError(f"{label} must contain at least three vertices.")
    if abs(_signed_area(polygon)) <= 1e-12:
        raise ValueError(f"{label} has zero area.")
    edges = _edges(polygon)
    for index, (start, end) in enumerate(edges):
        if _distance(start, end) <= 1e-9:
            raise ValueError(f"{label} contains a zero-length edge.")
        for other_index in range(index + 1, len(edges)):
            if other_index == index + 1 or index == 0 and other_index == len(edges) - 1:
                continue
            if _segments_intersect(start, end, *edges[other_index]):
                raise ValueError(f"{label} self-intersects.")


def _inside_polygon(inner: Polygon, outer: Polygon) -> bool:
    return (
        all(_point_in_polygon(point, outer) for point in inner)
        and not any(
            _segments_intersect(inner_start, inner_end, outer_start, outer_end)
            for inner_start, inner_end in _edges(inner)
            for outer_start, outer_end in _edges(outer)
        )
    )


def _point_in_polygon(point: Point2, polygon: Polygon) -> bool:
    inside = False
    previous = polygon[-1]
    for current in polygon:
        if _point_segment_distance(point, previous, current) <= 1e-9:
            return True
        if (current[1] > point[1]) != (previous[1] > point[1]):
            crossing_x = (
                (previous[0] - current[0]) * (point[1] - current[1])
                / (previous[1] - current[1]) + current[0]
            )
            if point[0] < crossing_x:
                inside = not inside
        previous = current
    return inside


def _polygons_intersect(first: Polygon, second: Polygon) -> bool:
    return (
        any(
            _segments_intersect(first_start, first_end, second_start, second_end)
            for first_start, first_end in _edges(first)
            for second_start, second_end in _edges(second)
        )
        or _point_in_polygon(first[0], second)
        or _point_in_polygon(second[0], first)
    )


def _polygon_distance(first: Polygon, second: Polygon) -> float:
    if _polygons_intersect(first, second):
        return 0.0
    return min(
        _segment_distance(a, b, c, d)
        for a, b in _edges(first)
        for c, d in _edges(second)
    )


def _polygon_boundary_distance(first: Polygon, second: Polygon) -> float:
    return min(
        _segment_distance(a, b, c, d)
        for a, b in _edges(first)
        for c, d in _edges(second)
    )


def _distance_to_boundary(point: Point2, polygon: Polygon) -> float:
    return min(
        _point_segment_distance(point, start, end)
        for start, end in _edges(polygon)
    )


def _point_segment_distance(point, start, end):
    delta_x, delta_y = end[0] - start[0], end[1] - start[1]
    length_squared = delta_x * delta_x + delta_y * delta_y
    ratio = max(0.0, min(1.0, (
        (point[0] - start[0]) * delta_x + (point[1] - start[1]) * delta_y
    ) / length_squared))
    return _distance(point, (start[0] + ratio * delta_x, start[1] + ratio * delta_y))


def _segment_distance(first_start, first_end, second_start, second_end):
    if _segments_intersect(first_start, first_end, second_start, second_end):
        return 0.0
    return min(
        _point_segment_distance(first_start, second_start, second_end),
        _point_segment_distance(first_end, second_start, second_end),
        _point_segment_distance(second_start, first_start, first_end),
        _point_segment_distance(second_end, first_start, first_end),
    )


def _segments_intersect(a, b, c, d):
    first = _cross(a, b, c)
    second = _cross(a, b, d)
    third = _cross(c, d, a)
    fourth = _cross(c, d, b)
    return (
        (first > 1e-9 and second < -1e-9 or first < -1e-9 and second > 1e-9)
        and (third > 1e-9 and fourth < -1e-9 or third < -1e-9 and fourth > 1e-9)
    )


def _cross(origin, left, right):
    return (
        (left[0] - origin[0]) * (right[1] - origin[1])
        - (left[1] - origin[1]) * (right[0] - origin[0])
    )


def _signed_area(polygon):
    return sum(
        left[0] * right[1] - right[0] * left[1]
        for left, right in _edges(polygon)
    ) / 2


def _edges(polygon):
    return tuple(zip(polygon, (*polygon[1:], polygon[0])))


def _distance(left, right):
    return math.hypot(left[0] - right[0], left[1] - right[1])
