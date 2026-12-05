"""Compare placement HPWL proxies with routes on a held-out reference PCB."""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
import math
from pathlib import Path
import sys
from typing import Any, Mapping

from tools.board_challenge import (
    compare_kicad_schematic_to_board,
    extract_kicad_footprint_geometry,
    extract_kicad_schematic_connectivity,
    children,
    first,
    read_sexpr,
)
from tools.placement_cli import read_problem, _write_new_file
from tools.placement_evaluator import evaluate_candidate_quality
from tools.placement_engine import ENGINE_ID, Pose, _candidate_digest


def evaluate_reference_route_metrics(
    problem,
    candidate: Mapping[str, Any],
    schematic: Mapping[str, Any],
    board_root: list,
) -> dict[str, Any]:
    """Compute candidate HPWL versus exact-net reference track lengths.

    Reference coordinates and route primitives stay inside the evaluator. Only
    aggregate, hash-bound metrics leave this function.
    """
    if schematic.get("status") != "observed":
        raise ValueError("Reference comparison requires an observed schematic Net graph.")

    candidate_quality = evaluate_candidate_quality(problem, candidate)
    candidate_nets = {
        row["net_id"]: row
        for row in candidate_quality["net_lengths"]
    }
    net_ids_by_name: dict[str, set[str]] = {}
    for component in schematic.get("components", []):
        for pin in component.get("pins", []):
            net_id = pin.get("net_id")
            if not isinstance(net_id, str):
                continue
            for name in pin.get("net_names", []):
                if isinstance(name, str) and name:
                    normalized_name = name[1:] if name.startswith("/") else name
                    net_ids_by_name.setdefault(normalized_name, set()).add(net_id)

    net_ids_by_reference_pin: dict[tuple[str, str], set[str]] = {}
    for component in schematic.get("components", []):
        reference = component.get("reference")
        if not isinstance(reference, str):
            continue
        for pin in component.get("pins", []):
            net_id = pin.get("net_id")
            number = pin.get("number")
            if isinstance(net_id, str) and isinstance(number, str):
                net_ids_by_reference_pin.setdefault((reference, number), set()).add(net_id)

    for footprint in children(board_root, "footprint"):
        properties = {
            row[1]: row[2]
            for row in children(footprint, "property")
            if len(row) > 2 and row[1] == "Reference"
        }
        reference = properties.get("Reference")
        if reference is None:
            reference_text = next(
                (row for row in children(footprint, "fp_text")
                 if len(row) > 2 and row[1] == "reference"),
                None,
            )
            reference = reference_text[2] if reference_text else None
        if not isinstance(reference, str):
            continue
        for pad in children(footprint, "pad"):
            if len(pad) < 2:
                continue
            net = first(pad, "net")
            if not net or len(net) < 2 or not isinstance(net[-1], str):
                continue
            net_name = net[-1]
            if net_name.startswith("unconnected-("):
                continue
            net_ids = net_ids_by_reference_pin.get((reference, str(pad[1])), set())
            if len(net_ids) == 1:
                normalized_name = net_name[1:] if net_name.startswith("/") else net_name
                net_ids_by_name.setdefault(normalized_name, set()).update(net_ids)

    segments_by_net: dict[str, dict[str, Any]] = {}
    unmatched_segment_count = 0
    unrated_segment_count = 0
    copper_layer_segment_counts: dict[str, int] = {}
    for segment in children(board_root, "segment"):
        layer = first(segment, "layer")
        layer_name = str(layer[1]) if layer and len(layer) > 1 else "unknown"
        if not layer_name.endswith(".Cu"):
            continue
        start = first(segment, "start")
        end = first(segment, "end")
        if not start or not end or len(start) < 3 or len(end) < 3:
            raise ValueError("Reference track segment has incomplete endpoints.")
        net = first(segment, "net")
        if not net or len(net) < 2:
            unrated_segment_count += 1
            continue
        net_name = str(net[-1])
        normalized_name = net_name[1:] if net_name.startswith("/") else net_name
        matched_net_ids = net_ids_by_name.get(normalized_name, set())
        if len(matched_net_ids) != 1:
            unmatched_segment_count += 1
            continue
        net_id = next(iter(matched_net_ids))
        if net_id not in candidate_nets:
            unmatched_segment_count += 1
            continue
        x1, y1 = float(start[1]), float(start[2])
        x2, y2 = float(end[1]), float(end[2])
        route = segments_by_net.setdefault(net_id, {
            "track_length_mm": 0.0,
            "segment_count": 0,
            "via_count": 0,
            "copper_layer_segment_counts": {},
        })
        route["track_length_mm"] += ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5
        route["segment_count"] += 1
        route["copper_layer_segment_counts"][layer_name] = (
            route["copper_layer_segment_counts"].get(layer_name, 0) + 1
        )
        copper_layer_segment_counts[layer_name] = copper_layer_segment_counts.get(layer_name, 0) + 1

    unmatched_via_count = 0
    unrated_via_count = 0
    for via in children(board_root, "via"):
        net = first(via, "net")
        if not net or len(net) < 2:
            unrated_via_count += 1
            continue
        net_name = str(net[-1])
        normalized_name = net_name[1:] if net_name.startswith("/") else net_name
        matched_net_ids = net_ids_by_name.get(normalized_name, set())
        if len(matched_net_ids) != 1:
            unmatched_via_count += 1
            continue
        net_id = next(iter(matched_net_ids))
        if net_id not in candidate_nets:
            unmatched_via_count += 1
            continue
        route = segments_by_net.setdefault(net_id, {
            "track_length_mm": 0.0,
            "segment_count": 0,
            "via_count": 0,
            "copper_layer_segment_counts": {},
        })
        route["via_count"] += 1

    net_metrics = []
    for net_id, candidate_net in sorted(candidate_nets.items()):
        reference_route = segments_by_net.get(net_id)
        if reference_route is None:
            continue
        reference_length = reference_route["track_length_mm"]
        net_metrics.append({
            "net_id": net_id,
            "endpoint_count": candidate_net["endpoint_count"],
            "candidate_hpwl_mm": candidate_net["hpwl_mm"],
            "reference_track_length_mm": reference_length,
            "reference_segment_count": reference_route["segment_count"],
            "reference_via_count": reference_route["via_count"],
            "candidate_hpwl_to_reference_track_length_ratio": (
                candidate_net["hpwl_mm"] / reference_length if reference_length > 0 else None
            ),
            "candidate_hpwl_exceeds_reference_track_length": (
                candidate_net["hpwl_mm"] > reference_length + 1e-6
                if reference_length > 0 else None
            ),
        })

    total_reference_length = sum(row["reference_track_length_mm"] for row in net_metrics)
    total_candidate_hpwl = sum(row["candidate_hpwl_mm"] for row in net_metrics)
    routed_nets = [row for row in net_metrics if row["reference_track_length_mm"] > 0]
    return {
        "status": "reference_routes_compared",
        "candidate_id": candidate_quality["candidate_id"],
        "component_count": candidate_quality["component_count"],
        "connected_candidate_net_count": candidate_quality["connected_net_count"],
        "reference_net_count_with_route_segments": len(routed_nets),
        "reference_track_segment_count_mapped": sum(row["reference_segment_count"] for row in net_metrics),
        "reference_via_count_mapped": sum(row["reference_via_count"] for row in net_metrics),
        "reference_track_length_mm_mapped": total_reference_length,
        "candidate_hpwl_mm_on_mapped_nets": total_candidate_hpwl,
        "aggregate_candidate_hpwl_to_reference_track_length_ratio": (
            total_candidate_hpwl / total_reference_length if total_reference_length > 0 else None
        ),
        "candidate_hpwl_exceeds_reference_track_length_count": sum(
            row["candidate_hpwl_exceeds_reference_track_length"] is True
            for row in net_metrics
        ),
        "unmatched_reference_segment_count": unmatched_segment_count,
        "unrated_reference_segment_count": unrated_segment_count,
        "unmatched_reference_via_count": unmatched_via_count,
        "unrated_reference_via_count": unrated_via_count,
        "reference_layer_segment_counts": copper_layer_segment_counts,
        "reference_zone_count": len(children(board_root, "zone")),
        "net_metrics": net_metrics,
        "limitations": [
            "The source board is used only in this post-generation evaluator. Tracks, vias, and component-instance poses are not added to the optimizer input.",
            "Reference track length is a routed-baseline statistic, not an estimate of candidate routed length.",
            "HPWL is a lower-bound-like placement proxy. A ratio below one does not prove candidate routability or quality.",
            "Copper zones are counted but their filled geometry is not converted into route length.",
        ],
    }


def _validate_candidate_result(problem, config, result: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """Bind every evaluated pose to the exact normalized problem and optimizer digest."""
    if result.get("problem_id") != problem.problem_id:
        raise ValueError("Candidate result problem identity differs from the normalized input.")
    if result.get("source_sha256") != problem.source_sha256:
        raise ValueError("Candidate result source hash differs from the normalized input.")
    if result.get("engine_id") != ENGINE_ID:
        raise ValueError("Candidate result optimizer identity is unsupported.")

    engine_version = result.get("engine_version")
    algorithm = result.get("algorithm")
    if not isinstance(engine_version, str) or not engine_version or not isinstance(algorithm, str) or not algorithm:
        raise ValueError("Candidate result optimizer version or algorithm is missing.")

    candidates = result.get("candidates")
    candidate_count = result.get("candidate_count")
    requested_candidate_count = result.get("requested_candidate_count")
    if (not isinstance(candidates, list)
            or type(candidate_count) is not int
            or candidate_count != len(candidates)
            or type(requested_candidate_count) is not int
            or requested_candidate_count != config.candidate_count):
        raise ValueError("Candidate result inventory differs from the optimizer configuration.")

    component_ids = {component.component_id for component in problem.components}
    seen_indices: set[int] = set()
    seen_ids: set[str] = set()
    for candidate in candidates:
        if not isinstance(candidate, Mapping):
            raise ValueError("Candidate result contains a malformed candidate.")
        if (candidate.get("problem_id") != problem.problem_id
                or candidate.get("source_sha256") != problem.source_sha256
                or candidate.get("engine_id") != ENGINE_ID
                or candidate.get("engine_version") != engine_version
                or candidate.get("algorithm") != algorithm):
            raise ValueError("Candidate metadata differs from its normalized problem or optimizer result.")

        candidate_id = candidate.get("candidate_id")
        if not isinstance(candidate_id, str) or candidate_id in seen_ids:
            raise ValueError("Candidate IDs must be present and unique.")
        seen_ids.add(candidate_id)

        seed = candidate.get("seed")
        if not isinstance(seed, int) or isinstance(seed, bool):
            raise ValueError("Candidate seed must be an integer.")
        seed_offset = seed - config.random_seed
        if seed_offset < 0 or seed_offset % 104729 != 0:
            raise ValueError("Candidate seed does not belong to the configured optimizer sequence.")
        candidate_index = seed_offset // 104729
        if candidate_index >= config.candidate_count or candidate_index in seen_indices:
            raise ValueError("Candidate seed does not identify a unique requested candidate index.")
        seen_indices.add(candidate_index)

        raw_poses = candidate.get("poses")
        if not isinstance(raw_poses, Mapping) or set(raw_poses) != component_ids:
            raise ValueError("Candidate pose inventory differs from the normalized component inventory.")
        poses = {}
        for component_id, raw_pose in raw_poses.items():
            if not isinstance(raw_pose, Mapping):
                raise ValueError(f"Candidate pose for {component_id} is malformed.")
            x_mm = raw_pose.get("x_mm")
            y_mm = raw_pose.get("y_mm")
            rotation = raw_pose.get("rotation")
            side = raw_pose.get("side")
            if (type(x_mm) not in {int, float} or not math.isfinite(x_mm)
                    or type(y_mm) not in {int, float} or not math.isfinite(y_mm)
                    or not isinstance(rotation, int) or isinstance(rotation, bool)
                    or not isinstance(side, str)):
                raise ValueError(f"Candidate pose for {component_id} has invalid values.")
            pose = Pose(float(x_mm), float(y_mm), rotation, side)
            pose.validate()
            poses[component_id] = pose

        expected_candidate_id = _candidate_digest(
            problem,
            poses,
            config,
            candidate_index,
            engine_version=engine_version,
        )[:20]
        if candidate_id != expected_candidate_id:
            raise ValueError("Candidate ID does not match its optimizer-owned pose digest.")

    failed_starts = result.get("failed_starts")
    if not isinstance(failed_starts, list):
        raise ValueError("Candidate result failed-start inventory is malformed.")
    for failed_start in failed_starts:
        if not isinstance(failed_start, Mapping):
            raise ValueError("Candidate result contains a malformed failed start.")
        candidate_index = failed_start.get("candidate_index")
        if (not isinstance(candidate_index, int) or isinstance(candidate_index, bool)
                or not 0 <= candidate_index < config.candidate_count
                or candidate_index in seen_indices):
            raise ValueError("Failed-start index is invalid or duplicates a candidate index.")
        seen_indices.add(candidate_index)
    if seen_indices != set(range(config.candidate_count)):
        raise ValueError("Candidate and failed-start inventories do not cover every requested start.")
    return candidates


def evaluate_files(
    *,
    problem_path: Path,
    candidate_path: Path,
    schematic_path: Path,
    reference_board_path: Path,
) -> dict[str, Any]:
    input_hash = hashlib.sha256(problem_path.read_bytes()).hexdigest()
    problem, config = read_problem(problem_path)
    if hashlib.sha256(problem_path.read_bytes()).hexdigest() != input_hash:
        raise ValueError("Normalized placement input changed while it was being read.")
    result_bytes = candidate_path.read_bytes()
    result = json.loads(result_bytes)
    if not isinstance(result, Mapping):
        raise ValueError("Candidate result must be a JSON object.")
    if result.get("problem_input_sha256") != input_hash:
        raise ValueError("Candidate result is not bound to the supplied normalized input.")
    candidates = _validate_candidate_result(problem, config, result)
    if problem.source_board_id != hashlib.sha256(reference_board_path.read_bytes()).hexdigest():
        raise ValueError("Reference Board digest differs from the Board bound into the placement input.")

    expected_schematic_hash = None
    if isinstance(problem.functional_analysis, Mapping):
        expected_schematic_hash = problem.functional_analysis.get("source_schematic_sha256")
    schematic_hash = hashlib.sha256(schematic_path.read_bytes()).hexdigest()
    if schematic_hash != expected_schematic_hash:
        raise ValueError("Reference schematic digest differs from the placement input's circuit-analysis source.")

    references = [component.reference for component in problem.components]
    schematic = extract_kicad_schematic_connectivity(
        schematic_path,
        component_references=references,
        source_id=schematic_path.as_posix(),
    )
    footprints = extract_kicad_footprint_geometry(
        reference_board_path,
        references=references,
        source_id=reference_board_path.as_posix(),
    )
    comparison = compare_kicad_schematic_to_board(schematic, footprints)
    if comparison.get("status") != "pass":
        raise ValueError("Reference schematic-to-pad declaration comparison must pass before route comparison.")

    board_root = read_sexpr(reference_board_path)
    comparisons = [
        evaluate_reference_route_metrics(problem, candidate, schematic, board_root)
        for candidate in candidates
    ]
    return {
        "format": "Source-bound independent reference-route placement evaluation v1",
        "status": "reference_routes_compared",
        "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "sources": {
            "normalized_problem_sha256": input_hash,
            "candidate_result_sha256": hashlib.sha256(result_bytes).hexdigest(),
            "reference_schematic_sha256": schematic_hash,
            "reference_board_sha256": problem.source_board_id,
            "schematic_to_physical_pad_comparison": "pass",
        },
        "candidate_result": {
            "engine_id": result.get("engine_id"),
            "engine_version": result.get("engine_version"),
            "algorithm": result.get("algorithm"),
            "candidate_count": len(candidates),
            "feasible_candidate_count": result.get("feasible_candidate_count"),
        },
        "candidate_comparisons": comparisons,
        "scope": "Post-generation comparison only. Reference copper routes are not passed to placement generation.",
    }


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="Hash-bound normalized placement problem JSON")
    parser.add_argument("candidates", type=Path, help="Optimizer result with matching problem-input digest")
    parser.add_argument("schematic", type=Path, help="Held-out source KiCad schematic")
    parser.add_argument("reference_board", type=Path, help="Held-out source KiCad reference Board")
    parser.add_argument("--output", type=Path, help="Write a new result file rather than stdout")
    args = parser.parse_args(argv)
    result = evaluate_files(
        problem_path=args.input,
        candidate_path=args.candidates,
        schematic_path=args.schematic,
        reference_board_path=args.reference_board,
    )
    serialized = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if args.output is None:
        sys.stdout.write(serialized)
    else:
        _write_new_file(args.output, serialized)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
