"""Independent, backend-neutral placement objective recomputation."""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from tools.placement_engine import OptimizerConfig, PlacementProblem, Pose


_QUALITY_OBJECTIVES = (
    "weighted_hpwl_mm",
    "total_hpwl_mm",
    "differential_pair_hpwl_imbalance_mm",
    "functional_cluster_dispersion_mm",
    "soft_relation_excess_distance_mm",
    "soft_side_mismatch_count",
    "coarse_channel_congestion",
    "occupied_area_ratio",
    "edge_access_cost",
)


def evaluate_candidate_quality(
    problem: PlacementProblem,
    candidate: Mapping[str, Any],
    config: OptimizerConfig | None = None,
) -> dict[str, Any]:
    """Recompute interpretable placement objectives without calling the optimizer scorer."""
    config = config or OptimizerConfig()
    config.validate()
    problem.validate(exploratory=True)
    candidate_id = candidate.get("candidate_id")
    raw_poses = candidate.get("poses")
    if not isinstance(raw_poses, dict):
        raise ValueError("Quality evaluation requires a candidate pose map.")
    components = {component.component_id: component for component in problem.components}
    if set(raw_poses) != set(components):
        raise ValueError("Candidate pose inventory differs from the normalized component inventory.")

    poses = {}
    pad_locations = {}
    courtyard_areas = {}
    for component_id, component in components.items():
        row = raw_poses[component_id]
        if not isinstance(row, dict):
            raise ValueError(f"Candidate pose for {component_id} must be an object.")
        raw_x, raw_y = row.get("x_mm"), row.get("y_mm")
        if type(raw_x) not in {int, float} or type(raw_y) not in {int, float}:
            raise ValueError(f"Candidate coordinates for {component_id} must be JSON numbers.")
        try:
            x_mm, y_mm = float(raw_x), float(raw_y)
        except OverflowError as exc:
            raise ValueError(f"Candidate coordinates for {component_id} exceed the supported range.") from exc
        rotation, side = row.get("rotation"), row.get("side")
        if type(rotation) is not int:
            raise ValueError(f"Candidate rotation for {component_id} must be an integer degree value.")
        if not isinstance(side, str):
            raise ValueError(f"Candidate side for {component_id} must be a string.")
        pose = Pose(x_mm, y_mm, rotation, side)
        pose.validate()
        poses[component_id] = pose
        geometry = problem.geometries[component.geometry_id]
        courtyard_areas[component_id] = _polygon_area(tuple(
            (point.x_mm, point.y_mm) for point in geometry.courtyard
        ))
        for pad in geometry.pads:
            pad_locations[(component_id, pad.primitive_id)] = _transform(
                (pad.local_x_mm, pad.local_y_mm), pose
            )

    total_hpwl = 0.0
    weighted_hpwl = 0.0
    net_lengths = []
    hpwl_by_net_id = {}
    for net in problem.nets:
        endpoints = [pad_locations[(component_id, pad_id)] for component_id, pad_id in net.endpoints]
        if len(endpoints) < 2:
            continue
        hpwl = (
            max(point[0] for point in endpoints) - min(point[0] for point in endpoints)
            + max(point[1] for point in endpoints) - min(point[1] for point in endpoints)
        )
        weight = 0.25 + 0.75 * net.criticality
        total_hpwl += hpwl
        weighted_hpwl += hpwl * weight
        hpwl_by_net_id[net.net_id] = hpwl
        net_lengths.append({
            "net_id": net.net_id,
            "endpoint_count": len(endpoints),
            "hpwl_mm": hpwl,
            "criticality": net.criticality,
            "criticality_status": net.criticality_status,
            "weighted_hpwl_mm": hpwl * weight,
        })
    differential_pairs = []
    for pair in problem.differential_pairs:
        positive_hpwl = hpwl_by_net_id[pair.positive_net_id]
        negative_hpwl = hpwl_by_net_id[pair.negative_net_id]
        differential_pairs.append({
            "pair_id": pair.pair_id,
            "positive_net_id": pair.positive_net_id,
            "negative_net_id": pair.negative_net_id,
            "positive_hpwl_mm": positive_hpwl,
            "negative_hpwl_mm": negative_hpwl,
            "hpwl_imbalance_mm": abs(positive_hpwl - negative_hpwl),
            "trace_width_mm": pair.trace_width_mm,
            "trace_gap_mm": pair.trace_gap_mm,
            "pairing_status": pair.status,
        })
    differential_pair_imbalance = sum(
        item["hpwl_imbalance_mm"] for item in differential_pairs
    )

    clusters = _graph_communities(problem)
    cluster_dispersion = 0.0
    for cluster in clusters:
        if len(cluster) < 2:
            continue
        center_x = sum(poses[item].x_mm for item in cluster) / len(cluster)
        center_y = sum(poses[item].y_mm for item in cluster) / len(cluster)
        cluster_dispersion += sum(
            math.hypot(poses[item].x_mm - center_x, poses[item].y_mm - center_y)
            for item in cluster
        )
    board_area = max(_polygon_area(tuple(
        (point.x_mm, point.y_mm) for point in problem.board_outline
    )), 1e-12)
    occupied_area_ratio = sum(courtyard_areas.values()) / board_area
    xmin = min(point.x_mm for point in problem.board_outline)
    ymin = min(point.y_mm for point in problem.board_outline)
    xmax = max(point.x_mm for point in problem.board_outline)
    ymax = max(point.y_mm for point in problem.board_outline)

    soft_relation_excess_distance = 0.0
    soft_side_mismatch_count = 0
    soft_relation_metrics = []
    for relation in problem.relations:
        if relation.hard:
            continue
        related_poses = [poses[item] for item in relation.components]
        if relation.kind == "near":
            if relation.pad_groups:
                left_pads, right_pads = relation.pad_groups
                distance = min(
                    math.dist(pad_locations[left], pad_locations[right])
                    for left in left_pads for right in right_pads
                )
            else:
                distance = max(
                    math.hypot(left.x_mm - right.x_mm, left.y_mm - right.y_mm)
                    for index, left in enumerate(related_poses)
                    for right in related_poses[index + 1:]
                )
            excess_distance = max(0.0, distance - relation.maximum_distance_mm)
            soft_relation_excess_distance += relation.objective_weight * excess_distance
            soft_relation_metrics.append({
                "relation_id": relation.relation_id,
                "kind": relation.kind,
                "distance_mm": distance,
                "maximum_distance_mm": relation.maximum_distance_mm,
                "excess_distance_mm": excess_distance,
                "objective_weight": relation.objective_weight,
                "pad_anchored": bool(relation.pad_groups),
                "side_mismatch": False,
            })
        else:
            side_mismatch = len({pose.side for pose in related_poses}) > 1
            soft_side_mismatch_count += int(side_mismatch)
            soft_relation_metrics.append({
                "relation_id": relation.relation_id,
                "kind": relation.kind,
                "distance_mm": None,
                "maximum_distance_mm": None,
                "excess_distance_mm": 0.0,
                "pad_anchored": False,
                "side_mismatch": side_mismatch,
            })

    if config.congestion_estimator == "rudy_density_v1":
        coarse_channel_congestion = _rudy_wire_density_proxy(
            problem, pad_locations, config.congestion_min_box_dimension_mm
        )
    else:
        coarse_channel_congestion = _coarse_channel_congestion(
            problem, pad_locations, (xmin, ymin, xmax, ymax), config.congestion_grid_size_mm
        )
    edge_access_cost = 0.0
    for component in problem.components:
        if {"edge_access", "external_interface_candidate"} & set(component.functional_labels):
            pose = poses[component.component_id]
            edge_access_cost += min(
                pose.x_mm - xmin,
                xmax - pose.x_mm,
                pose.y_mm - ymin,
                ymax - pose.y_mm,
            )

    return {
        "status": "quality_metrics_recomputed",
        "candidate_id": candidate_id,
        "component_count": len(poses),
        "connected_net_count": len(net_lengths),
        "total_hpwl_mm": total_hpwl,
        "weighted_hpwl_mm": weighted_hpwl,
        "differential_pair_hpwl_imbalance_mm": differential_pair_imbalance,
        "differential_pairs": differential_pairs,
        "functional_cluster_dispersion_mm": cluster_dispersion,
        "soft_relation_excess_distance_mm": soft_relation_excess_distance,
        "soft_relation_metrics": soft_relation_metrics,
        "soft_side_mismatch_count": float(soft_side_mismatch_count),
        "coarse_channel_congestion": coarse_channel_congestion,
        "congestion_estimator": config.congestion_estimator,
        "occupied_area_ratio": occupied_area_ratio,
        "edge_access_cost": edge_access_cost,
        "net_lengths": net_lengths,
        "functional_clusters": [list(group) for group in clusters],
        "limitations": [
            "HPWL is a wirelength proxy, not actual route length or routability proof.",
            "Graph-derived clusters are not semantic function classifications.",
            "Channel congestion is estimated from net bounding boxes, not a calibrated router model.",
            "This result does not determine hard feasibility.",
        ],
    }


def compare_candidate_quality(
    problem: PlacementProblem,
    candidates: Sequence[Mapping[str, Any]],
    config: OptimizerConfig | None = None,
) -> dict[str, Any]:
    """Rank a candidate set using independently recomputed soft objectives."""
    config = config or OptimizerConfig()
    evaluated = []
    for candidate in candidates:
        item = evaluate_candidate_quality(problem, candidate, config)
        item["feasible"] = candidate.get("feasible") is True
        item["optimizer_hard_violation_count"] = candidate.get("hard_violation_count")
        evaluated.append(item)
    _assign_pareto_fronts(evaluated)
    _assign_fractional_rank_scores(evaluated)
    evaluated.sort(key=lambda item: (
        not item["feasible"],
        item["optimizer_hard_violation_count"]
        if isinstance(item["optimizer_hard_violation_count"], int)
        else math.inf,
        item["pareto_front"],
        item["fractional_rank_score"],
        _configured_scalar_score(item, config),
        str(item.get("candidate_id")),
    ))
    for rank, item in enumerate(evaluated, start=1):
        item["relative_rank"] = rank
    return {
        "status": "candidate_set_compared",
        "candidate_count": len(evaluated),
        "feasible_candidate_count": sum(item["feasible"] for item in evaluated),
        "pareto_optimal_candidate_count": sum(item["is_pareto_optimal"] for item in evaluated),
        "ranking_scope": (
            "Hard feasibility and violation count take priority. Candidates with equal hard status "
            "are ranked by Pareto front, then mean normalized fractional rank across all independently "
            "recomputed objectives, then the configured weighted scalar score and candidate ID."
        ),
        "fractional_rank_method": "mean_normalized_objective_rank_within_hard_status_and_pareto_front",
        "candidates": evaluated,
        "limitations": [
            "Relative ranking does not prove absolute layout quality or compare against a reference board.",
            "Candidates marked infeasible remain infeasible regardless of soft-objective order.",
        ],
    }


def _configured_scalar_score(metrics: Mapping[str, Any], config: OptimizerConfig) -> float:
    """Independently reproduce the optimizer's final scalar tie-breaker."""
    return (
        config.net_length_weight * metrics["weighted_hpwl_mm"]
        + config.differential_pair_weight * metrics["differential_pair_hpwl_imbalance_mm"]
        + config.cluster_compactness_weight * metrics["functional_cluster_dispersion_mm"]
        + config.relation_weight * metrics["soft_relation_excess_distance_mm"]
        + config.relation_weight * metrics["soft_side_mismatch_count"]
        + config.congestion_weight * metrics["coarse_channel_congestion"]
        + config.edge_access_weight * metrics["edge_access_cost"]
        + 0.03 * metrics["occupied_area_ratio"]
    )


def _assign_pareto_fronts(candidates: list[dict[str, Any]]) -> None:
    """Mark nondominated candidates within identical hard-status groups."""
    groups: dict[tuple[bool, int | None], set[int]] = {}
    for index, candidate in enumerate(candidates):
        count = candidate.get("optimizer_hard_violation_count")
        hard_count = count if isinstance(count, int) and count >= 0 else None
        groups.setdefault((candidate["feasible"], hard_count), set()).add(index)

    for remaining in groups.values():
        front = 1
        while remaining:
            nondominated = {
                candidate_index
                for candidate_index in remaining
                if not any(
                    other_index != candidate_index
                    and _dominates(candidates[other_index], candidates[candidate_index])
                    for other_index in remaining
                )
            }
            if not nondominated:
                raise ValueError("Pareto comparison could not identify a nondominated candidate.")
            for candidate_index in nondominated:
                candidates[candidate_index]["pareto_front"] = front
                candidates[candidate_index]["is_pareto_optimal"] = front == 1
            remaining.difference_update(nondominated)
            front += 1


def _assign_fractional_rank_scores(candidates: list[dict[str, Any]]) -> None:
    """Assign scale-free mean objective ranks within identical hard and Pareto status."""
    groups: dict[tuple[bool, int | None, int], list[dict[str, Any]]] = {}
    for candidate in candidates:
        hard_count = candidate.get("optimizer_hard_violation_count")
        group_key = (
            candidate["feasible"],
            hard_count if isinstance(hard_count, int) and not isinstance(hard_count, bool) else None,
            candidate["pareto_front"],
        )
        groups.setdefault(group_key, []).append(candidate)

    for group in groups.values():
        candidate_count = len(group)
        rank_totals = {id(candidate): 0.0 for candidate in group}
        for objective_key in _QUALITY_OBJECTIVES:
            ordered = sorted(
                group,
                key=lambda candidate: (
                    candidate[objective_key],
                    str(candidate.get("candidate_id")),
                ),
            )
            first = 0
            while first < candidate_count:
                value = ordered[first][objective_key]
                end = first + 1
                while end < candidate_count and abs(ordered[end][objective_key] - value) <= 1e-12:
                    end += 1
                normalized_rank = (
                    ((first + 1 + end) / 2 - 1) / (candidate_count - 1)
                    if candidate_count > 1
                    else 0.0
                )
                for candidate in ordered[first:end]:
                    rank_totals[id(candidate)] += normalized_rank
                first = end
        for candidate in group:
            candidate["fractional_rank_score"] = rank_totals[id(candidate)] / len(_QUALITY_OBJECTIVES)


def _dominates(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    no_worse = all(
        left[key] <= right[key] + 1e-12
        for key in _QUALITY_OBJECTIVES
    )
    strictly_better = any(
        left[key] < right[key] - 1e-12
        for key in _QUALITY_OBJECTIVES
    )
    return no_worse and strictly_better


def _coarse_channel_congestion(problem, pad_locations, bounds, grid_size_mm=5.0):
    xmin, ymin, xmax, ymax = bounds
    usage: dict[tuple[int, int], float] = {}
    max_x_index = int(math.ceil((xmax - xmin) / grid_size_mm))
    max_y_index = int(math.ceil((ymax - ymin) / grid_size_mm))
    for net in problem.nets:
        points = [pad_locations[endpoint] for endpoint in net.endpoints]
        if len(points) < 2:
            continue
        x0 = max(0, int((min(point[0] for point in points) - xmin) / grid_size_mm))
        x1 = max(0, int((max(point[0] for point in points) - xmin) / grid_size_mm))
        y0 = max(0, int((min(point[1] for point in points) - ymin) / grid_size_mm))
        y1 = max(0, int((max(point[1] for point in points) - ymin) / grid_size_mm))
        cell_count = max(1, (x1 - x0 + 1) * (y1 - y0 + 1))
        demand = 0.5 + 0.5 * net.criticality
        for x_index in range(x0, min(x1 + 1, max_x_index + 1)):
            for y_index in range(y0, min(y1 + 1, max_y_index + 1)):
                cell = (x_index, y_index)
                usage[cell] = usage.get(cell, 0.0) + demand / cell_count
    if not usage:
        return 0.0
    overflow = sum(max(0.0, value - 1.0) ** 2 for value in usage.values())
    average_concentration = sum(value * value for value in usage.values()) / len(usage)
    return overflow + average_concentration


def _rudy_wire_density_proxy(problem, pad_locations, minimum_box_dimension_mm=0.25):
    """Independently integrate squared RUDY-style net-box density over Board area."""
    if not math.isfinite(minimum_box_dimension_mm) or minimum_box_dimension_mm <= 0:
        raise ValueError("RUDY minimum box dimension must be positive millimeters.")
    density_boxes = []
    total_wire_demand = 0.0
    for net in problem.nets:
        endpoints = [pad_locations[endpoint] for endpoint in net.endpoints if endpoint in pad_locations]
        if len(endpoints) < 2:
            continue
        minimum_x = min(point[0] for point in endpoints)
        maximum_x = max(point[0] for point in endpoints)
        minimum_y = min(point[1] for point in endpoints)
        maximum_y = max(point[1] for point in endpoints)
        hpwl = maximum_x - minimum_x + maximum_y - minimum_y
        wire_demand = hpwl * (0.5 + 0.5 * net.criticality)
        if wire_demand <= 0:
            continue
        width = max(maximum_x - minimum_x, minimum_box_dimension_mm)
        height = max(maximum_y - minimum_y, minimum_box_dimension_mm)
        center_x = (minimum_x + maximum_x) / 2
        center_y = (minimum_y + maximum_y) / 2
        left = center_x - width / 2
        bottom = center_y - height / 2
        density_boxes.append((left, bottom, left + width, bottom + height,
                              wire_demand / (width * height)))
        total_wire_demand += wire_demand
    if not density_boxes or total_wire_demand <= 0:
        return 0.0

    integrated_density_squared = 0.0
    for index, first in enumerate(density_boxes):
        area = (first[2] - first[0]) * (first[3] - first[1])
        integrated_density_squared += first[4] * first[4] * area
        for second in density_boxes[index + 1:]:
            overlap_x = max(0.0, min(first[2], second[2]) - max(first[0], second[0]))
            overlap_y = max(0.0, min(first[3], second[3]) - max(first[1], second[1]))
            integrated_density_squared += 2 * first[4] * second[4] * overlap_x * overlap_y
    board_area = max(_polygon_area(tuple((point.x_mm, point.y_mm) for point in problem.board_outline)), 1e-12)
    return board_area * integrated_density_squared / (total_wire_demand * total_wire_demand)


def _graph_communities(problem: PlacementProblem) -> tuple[tuple[str, ...], ...]:
    nodes = {component.component_id for component in problem.components}
    adjacency = {node: {} for node in nodes}
    for net in problem.nets:
        endpoints = sorted({component_id for component_id, _ in net.endpoints})
        if len(endpoints) < 2:
            continue
        weight = max(0.01, net.criticality) / (len(endpoints) - 1)
        for index, left in enumerate(endpoints):
            for right in endpoints[index + 1:]:
                adjacency[left][right] = adjacency[left].get(right, 0.0) + weight
                adjacency[right][left] = adjacency[right].get(left, 0.0) + weight
    labels = {node: node for node in nodes}
    for _ in range(max(1, len(nodes) * 2)):
        changed = False
        for node in sorted(nodes):
            votes = {}
            for neighbor, weight in adjacency[node].items():
                label = labels[neighbor]
                votes[label] = votes.get(label, 0.0) + weight
            if not votes:
                continue
            best = min(votes, key=lambda label: (-votes[label], label))
            if votes[best] > votes.get(labels[node], 0.0) + 1e-12:
                labels[node] = best
                changed = True
        if not changed:
            break
    groups = {}
    for node, label in labels.items():
        groups.setdefault(label, []).append(node)
    return tuple(sorted(
        (tuple(sorted(group)) for group in groups.values()),
        key=lambda group: group[0],
    ))


def _transform(point, pose: Pose):
    angle = math.radians(pose.rotation)
    x = point[0] * math.cos(angle) - point[1] * math.sin(angle)
    y = point[0] * math.sin(angle) + point[1] * math.cos(angle)
    if pose.side == "bottom":
        x = -x
    return pose.x_mm + x, pose.y_mm + y


def _polygon_area(points):
    vertices = list(points)
    if len(vertices) > 3 and vertices[0] == vertices[-1]:
        vertices.pop()
    return abs(sum(
        left[0] * right[1] - right[0] * left[1]
        for left, right in zip(vertices, (*vertices[1:], vertices[0]))
    )) / 2
