"""Summarize placement congestion proxies against held-out reference-route metrics."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import sys
from typing import Any, Sequence

from tools.placement_cli import _write_new_file


DIAGNOSTIC_SCHEMA = "pcb-placement-congestion-diagnostic/1.0.0"


def build_congestion_diagnostic(
    runs: Sequence[tuple[str, Path, Path, Path]],
) -> dict[str, Any]:
    """Compare each post-generation reference statistic with placement proxies."""
    if not runs:
        raise ValueError("At least one source-bound candidate run is required.")

    run_ids: set[str] = set()
    source_hashes: set[str] = set()
    run_summaries = []
    for run_id, input_path, candidate_path, reference_path in runs:
        if not isinstance(run_id, str) or not run_id or run_id in run_ids:
            raise ValueError("Run IDs must be non-empty and unique.")
        run_ids.add(run_id)
        input_bytes, input_data = _read_json(input_path, f"{run_id} input")
        candidate_bytes, candidate_data = _read_json(candidate_path, f"{run_id} candidates")
        reference_bytes, reference_data = _read_json(reference_path, f"{run_id} reference evaluation")
        input_sha = _sha256(input_bytes)
        candidate_sha = _sha256(candidate_bytes)
        reference_sha = _sha256(reference_bytes)

        source = _object(input_data.get("source"), f"{run_id} input.source")
        project_sha = _sha256_text(source.get("sha256"), f"{run_id} input.source.sha256")
        board_sha = _sha256_text(source.get("board_id"), f"{run_id} input.source.board_id")
        source_hashes.add(board_sha)
        if (candidate_data.get("problem_id") != input_data.get("problem_id")
                or candidate_data.get("source_sha256") != project_sha
                or candidate_data.get("problem_input_sha256") != input_sha):
            raise ValueError(f"{run_id} candidates are not bound to the supplied input bytes.")
        if reference_data.get("status") != "reference_routes_compared":
            raise ValueError(f"{run_id} does not contain a completed reference-route evaluation.")
        reference_sources = _object(reference_data.get("sources"), f"{run_id} reference.sources")
        if (reference_sources.get("normalized_problem_sha256") != input_sha
                or reference_sources.get("candidate_result_sha256") != candidate_sha
                or reference_sources.get("reference_board_sha256") != board_sha
                or reference_sources.get("schematic_to_physical_pad_comparison") != "pass"):
            raise ValueError(f"{run_id} reference evaluation is not bound to the exact input and candidates.")

        candidates = _unique_rows(candidate_data.get("candidates"), f"{run_id} candidates")
        reference_rows = _unique_rows(
            reference_data.get("candidate_comparisons"),
            f"{run_id} reference candidate comparisons",
        )
        if set(candidates) != set(reference_rows):
            raise ValueError(f"{run_id} reference and optimizer candidate inventories differ.")
        if (candidate_data.get("candidate_count") != len(candidates)
                or reference_data.get("candidate_result", {}).get("candidate_count") != len(candidates)):
            raise ValueError(f"{run_id} candidate counts do not match their inventories.")

        candidate_summaries = []
        congestion_values = []
        hpwl_values = []
        route_ratio_values = []
        for candidate_id in sorted(candidates):
            candidate = candidates[candidate_id]
            reference = reference_rows[candidate_id]
            objectives = _object(candidate.get("objectives"), f"{run_id} {candidate_id}.objectives")
            congestion = _finite_metric(objectives.get("coarse_channel_congestion"),
                                        f"{run_id} {candidate_id}.coarse_channel_congestion")
            hpwl = _finite_metric(objectives.get("total_hpwl_mm"),
                                  f"{run_id} {candidate_id}.total_hpwl_mm")
            weighted_hpwl = _finite_metric(objectives.get("weighted_hpwl_mm"),
                                           f"{run_id} {candidate_id}.weighted_hpwl_mm")
            route_ratio = _finite_metric(
                reference.get("aggregate_candidate_hpwl_to_reference_track_length_ratio"),
                f"{run_id} {candidate_id}.reference route ratio",
            )
            seed = candidate.get("seed")
            if not isinstance(seed, int) or isinstance(seed, bool):
                raise ValueError(f"{run_id} {candidate_id} seed must be an integer.")
            reference_nets = reference.get("reference_net_count_with_route_segments")
            reference_segments = reference.get("reference_track_segment_count_mapped")
            reference_vias = reference.get("reference_via_count_mapped")
            if any(not isinstance(value, int) or isinstance(value, bool) or value < 0
                   for value in (reference_nets, reference_segments, reference_vias)):
                raise ValueError(f"{run_id} {candidate_id} reference inventory counts are invalid.")
            excess_net_count = reference.get("candidate_hpwl_exceeds_reference_track_length_count")
            if (not isinstance(excess_net_count, int) or isinstance(excess_net_count, bool)
                    or not 0 <= excess_net_count <= reference_nets):
                raise ValueError(f"{run_id} {candidate_id} reference excess-net count is invalid.")

            candidate_summaries.append({
                "candidate_id": candidate_id,
                "seed": seed,
                "congestion_proxy": congestion,
                "total_hpwl_mm": hpwl,
                "weighted_hpwl_mm": weighted_hpwl,
                "aggregate_candidate_hpwl_to_reference_track_length_ratio": route_ratio,
                "candidate_hpwl_exceeds_reference_track_length_count": excess_net_count,
                "reference_net_count_with_route_segments": reference_nets,
                "reference_track_segment_count_mapped": reference_segments,
                "reference_via_count_mapped": reference_vias,
            })
            congestion_values.append(congestion)
            hpwl_values.append(hpwl)
            route_ratio_values.append(route_ratio)

        for path, expected_sha256, artifact_label in (
            (input_path, input_sha, "input"),
            (candidate_path, candidate_sha, "candidates"),
            (reference_path, reference_sha, "reference evaluation"),
        ):
            _require_unchanged_artifact(path, expected_sha256, f"{run_id} {artifact_label}")

        run_summaries.append({
            "run_id": run_id,
            "input_sha256": input_sha,
            "candidate_sha256": candidate_sha,
            "reference_evaluation_sha256": reference_sha,
            "source_board_sha256": board_sha,
            "candidate_count": len(candidate_summaries),
            "reference_comparison_sample_count": len(route_ratio_values),
            "congestion_vs_reference_hpwl_ratio": _rank_summary(congestion_values, route_ratio_values),
            "total_hpwl_vs_reference_hpwl_ratio": _rank_summary(hpwl_values, route_ratio_values),
            "candidates": candidate_summaries,
        })

    if len(source_hashes) != 1:
        raise ValueError("All runs must use the same source Board digest for a comparative diagnostic.")

    return {
        "schema_version": DIAGNOSTIC_SCHEMA,
        "status": "descriptive_congestion_proxy_diagnostic",
        "recorded_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source_board_sha256": next(iter(source_hashes)),
        "runs": run_summaries,
        "interpretation": {
            "reference_metrics_are_post_generation_only": True,
            "reference_routes_are_not_optimizer_inputs": True,
            "calibration_status": "not_established",
            "limitations": [
                "Reference track-length and candidate HPWL ratios are placement diagnostics, not candidate route predictions.",
                "The congestion proxy does not model layer capacity, directional channels, obstacles, or router behavior.",
                "Per-run samples are small and repeated seeds or configurations are not independent board examples.",
            "The reference HPWL ratio numerator is itself derived from candidate HPWL, so its rank association with HPWL is not independent evidence.",
                "Correlations are descriptive and do not establish routing quality or feasibility.",
            ],
        },
    }


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--run",
        action="append",
        nargs=4,
        required=True,
        metavar=("RUN_ID", "INPUT", "CANDIDATES", "REFERENCE_EVALUATION"),
        help="Add one hash-bound post-generation evaluation run. Repeat for each run.",
    )
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args(argv)
    runs = [
        (run_id, Path(input_path), Path(candidate_path), Path(reference_path))
        for run_id, input_path, candidate_path, reference_path in arguments.run
    ]
    result = build_congestion_diagnostic(runs)
    _write_new_file(
        arguments.output,
        json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
    )
    sys.stdout.write(json.dumps({
        "status": result["status"],
        "run_count": len(result["runs"]),
        "candidate_counts": {run["run_id"]: run["candidate_count"] for run in result["runs"]},
        "calibration_status": result["interpretation"]["calibration_status"],
        "output": arguments.output.as_posix(),
    }, ensure_ascii=False, indent=2) + "\n")
    return 0


def _rank_summary(first: list[float], second: list[float]) -> dict[str, Any]:
    if len(first) != len(second):
        raise ValueError("Rank-correlation inputs must have equal sample counts.")
    return {
        "sample_count": len(first),
        "spearman_rho": _pearson(_average_ranks(first), _average_ranks(second)),
        "kendall_tau_b": _kendall_tau_b(first, second),
    }


def _average_ranks(values: list[float]) -> list[float]:
    sorted_indices = sorted(range(len(values)), key=values.__getitem__)
    ranks = [0.0] * len(values)
    start = 0
    while start < len(sorted_indices):
        end = start + 1
        while end < len(sorted_indices) and values[sorted_indices[end]] == values[sorted_indices[start]]:
            end += 1
        average_rank = ((start + 1) + end) / 2
        for sorted_index in sorted_indices[start:end]:
            ranks[sorted_index] = average_rank
        start = end
    return ranks


def _pearson(first: list[float], second: list[float]) -> float | None:
    if len(first) != len(second) or len(first) < 2:
        return None
    first_mean = sum(first) / len(first)
    second_mean = sum(second) / len(second)
    first_centered = [value - first_mean for value in first]
    second_centered = [value - second_mean for value in second]
    first_sum_square = sum(value * value for value in first_centered)
    second_sum_square = sum(value * value for value in second_centered)
    denominator = math.sqrt(first_sum_square * second_sum_square)
    if denominator == 0:
        return None
    return sum(a * b for a, b in zip(first_centered, second_centered)) / denominator


def _kendall_tau_b(first: list[float], second: list[float]) -> float | None:
    concordant = discordant = first_ties = second_ties = 0
    for left in range(len(first)):
        for right in range(left + 1, len(first)):
            first_difference = first[left] - first[right]
            second_difference = second[left] - second[right]
            if first_difference == 0 and second_difference == 0:
                continue
            if first_difference == 0:
                first_ties += 1
            elif second_difference == 0:
                second_ties += 1
            elif first_difference * second_difference > 0:
                concordant += 1
            else:
                discordant += 1
    denominator = math.sqrt(
        (concordant + discordant + first_ties)
        * (concordant + discordant + second_ties)
    )
    if denominator == 0:
        return None
    return (concordant - discordant) / denominator


def _read_json(path: Path, label: str) -> tuple[bytes, dict[str, Any]]:
    raw = path.read_bytes()
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f"{label} is not valid UTF-8 JSON: {path}") from error
    return raw, _object(value, label)


def _unique_rows(value: Any, label: str) -> dict[str, dict[str, Any]]:
    if not isinstance(value, list):
        raise ValueError(f"{label} must be a list.")
    rows = {}
    for index, item in enumerate(value):
        row = _object(item, f"{label}[{index}]")
        identifier = row.get("candidate_id")
        if not isinstance(identifier, str) or not identifier or identifier in rows:
            raise ValueError(f"{label} candidate IDs must be present and unique.")
        rows[identifier] = row
    return rows


def _object(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object.")
    return value


def _sha256_text(value: Any, label: str) -> str:
    if not isinstance(value, str) or len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
        raise ValueError(f"{label} must be a lowercase SHA-256 digest.")
    return value


def _finite_metric(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{label} must be a finite number.")
    return float(value)


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _require_unchanged_artifact(path: Path, expected_sha256: str, label: str) -> None:
    try:
        observed_sha256 = _sha256(path.read_bytes())
    except OSError as error:
        raise ValueError(f"{label} disappeared during diagnostic generation.") from error
    if observed_sha256 != expected_sha256:
        raise ValueError(f"{label} changed during diagnostic generation.")


if __name__ == "__main__":
    raise SystemExit(main())
