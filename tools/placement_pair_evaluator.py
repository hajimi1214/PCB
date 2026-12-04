"""Compare matched placement runs under a shared independent objective model."""
from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import sys
from typing import Any, Mapping

from tools.placement_cli import _read_problem_payload, _write_new_file, read_problem
from tools.placement_evaluator import evaluate_candidate_quality
from tools.placement_verifier import verify_candidate_geometry
from tools.placement_engine import ENGINE_ID, OptimizerConfig, PlacementProblem, Pose, _candidate_digest


_METRIC_NAMES = (
    "total_hpwl_mm",
    "weighted_hpwl_mm",
    "differential_pair_hpwl_imbalance_mm",
    "functional_cluster_dispersion_mm",
    "soft_relation_excess_distance_mm",
    "soft_side_mismatch_count",
    "coarse_channel_congestion",
    "occupied_area_ratio",
    "edge_access_cost",
)


def evaluate_placement_pair(
    baseline_input_path: Path,
    baseline_candidate_path: Path,
    baseline_verification_path: Path,
    treatment_input_path: Path,
    treatment_candidate_path: Path,
    treatment_verification_path: Path,
) -> dict[str, Any]:
    """Verify a relation-only input pair and compare same-seed candidate poses."""
    baseline_input_bytes, baseline_input = _read_json(baseline_input_path, "baseline input")
    baseline_candidate_bytes, baseline_candidates = _read_json(baseline_candidate_path, "baseline candidates")
    baseline_verification_bytes, baseline_verification = _read_json(
        baseline_verification_path, "baseline verification"
    )
    treatment_input_bytes, treatment_input = _read_json(treatment_input_path, "treatment input")
    treatment_candidate_bytes, treatment_candidates = _read_json(
        treatment_candidate_path, "treatment candidates"
    )
    treatment_verification_bytes, treatment_verification = _read_json(
        treatment_verification_path, "treatment verification"
    )

    baseline_input_sha = _sha256(baseline_input_bytes)
    baseline_candidate_sha = _sha256(baseline_candidate_bytes)
    treatment_input_sha = _sha256(treatment_input_bytes)
    treatment_candidate_sha = _sha256(treatment_candidate_bytes)
    relation_changes = _validate_relation_only_input_pair(baseline_input, treatment_input)
    baseline_problem, baseline_config = _read_problem_payload(baseline_input)
    treatment_problem, treatment_config = _read_problem_payload(treatment_input)
    if baseline_config != treatment_config:
        raise ValueError("Paired placement inputs must use identical optimizer parameters.")
    if baseline_problem.source_sha256 != treatment_problem.source_sha256:
        raise ValueError("Paired placement inputs must use the same source-board digest.")

    _validate_candidate_set(
        baseline_candidates,
        input_data=baseline_input,
        input_sha256=baseline_input_sha,
        verification=baseline_verification,
        verification_input_sha=baseline_input_sha,
        verification_candidate_sha=baseline_candidate_sha,
        label="baseline",
    )
    _validate_candidate_set(
        treatment_candidates,
        input_data=treatment_input,
        input_sha256=treatment_input_sha,
        verification=treatment_verification,
        verification_input_sha=treatment_input_sha,
        verification_candidate_sha=treatment_candidate_sha,
        label="treatment",
    )
    if (baseline_candidates.get("engine_version") != treatment_candidates.get("engine_version")
            or baseline_candidates.get("algorithm") != treatment_candidates.get("algorithm")):
        raise ValueError("Paired placement runs must use the same optimizer implementation.")

    baseline_by_seed = _candidates_by_seed(baseline_candidates, "baseline")
    treatment_by_seed = _candidates_by_seed(treatment_candidates, "treatment")
    if set(baseline_by_seed) != set(treatment_by_seed):
        raise ValueError("Paired placement runs must contain the same candidate seeds.")

    geometry_edge_clearance = treatment_config.edge_clearance_mm
    comparisons = []
    for seed in sorted(baseline_by_seed):
        baseline_candidate = baseline_by_seed[seed]
        treatment_candidate = treatment_by_seed[seed]
        baseline_quality = evaluate_candidate_quality(treatment_problem, baseline_candidate, treatment_config)
        treatment_quality = evaluate_candidate_quality(treatment_problem, treatment_candidate, treatment_config)
        baseline_geometry = verify_candidate_geometry(
            treatment_problem,
            baseline_candidate,
            edge_clearance_mm=geometry_edge_clearance,
        )
        treatment_geometry = verify_candidate_geometry(
            treatment_problem,
            treatment_candidate,
            edge_clearance_mm=geometry_edge_clearance,
        )
        _require_same_component_inventory(baseline_quality, treatment_quality, seed)
        note_metrics = _compare_note_relations(
            baseline_quality.get("soft_relation_metrics", []),
            treatment_quality.get("soft_relation_metrics", []),
        )
        metric_deltas = {
            name: treatment_quality[name] - baseline_quality[name]
            for name in _METRIC_NAMES
        }
        comparisons.append({
            "seed": seed,
            "baseline_candidate_id": baseline_candidate["candidate_id"],
            "treatment_candidate_id": treatment_candidate["candidate_id"],
            "changed_component_pose_count": _changed_pose_count(baseline_candidate, treatment_candidate),
            "baseline_search_diagnostics": _validated_search_diagnostics(
                baseline_candidate, "baseline", seed
            ),
            "treatment_search_diagnostics": _validated_search_diagnostics(
                treatment_candidate, "treatment", seed
            ),
            "baseline_geometry_status": baseline_geometry["status"],
            "baseline_geometry_violation_count": baseline_geometry["independent_geometry_violation_count"],
            "treatment_geometry_status": treatment_geometry["status"],
            "treatment_geometry_violation_count": treatment_geometry["independent_geometry_violation_count"],
            "baseline_metrics_under_shared_treatment_objectives": _metrics(baseline_quality),
            "treatment_metrics_under_shared_treatment_objectives": _metrics(treatment_quality),
            "metric_deltas_treatment_minus_baseline": metric_deltas,
            "schematic_note_relation_comparisons": note_metrics,
        })

    return {
        "schema_version": "pcb-placement-paired-evaluation/1.1.0",
        "status": "matched_seed_pair_evaluated",
        "recorded_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "baseline": {
            "input_sha256": baseline_input_sha,
            "candidate_sha256": baseline_candidate_sha,
            "verification_sha256": _sha256(baseline_verification_bytes),
            "engine_version": baseline_candidates.get("engine_version"),
            "optimizer_parameters": asdict(baseline_config),
        },
        "treatment": {
            "input_sha256": treatment_input_sha,
            "candidate_sha256": treatment_candidate_sha,
            "verification_sha256": _sha256(treatment_verification_bytes),
            "engine_version": treatment_candidates.get("engine_version"),
            "optimizer_parameters": asdict(treatment_config),
        },
        "added_soft_relation_ids": [
            relation["relation_id"]
            for relation in treatment_input["constraints"]["relations"]
            if relation["relation_id"] not in {
                row["relation_id"] for row in baseline_input["constraints"]["relations"]
            }
        ],
        "refined_soft_relation_ids": relation_changes["refined"],
        "removed_soft_relation_ids": relation_changes["removed"],
        "candidate_pair_count": len(comparisons),
        "optimizer_hard_feasible_candidate_count": {
            "baseline": baseline_candidates.get("feasible_candidate_count"),
            "treatment": treatment_candidates.get("feasible_candidate_count"),
        },
        "independent_geometry_feasible_candidate_count": {
            "baseline": sum(row["baseline_geometry_violation_count"] == 0 for row in comparisons),
            "treatment": sum(row["treatment_geometry_violation_count"] == 0 for row in comparisons),
        },
        "comparisons": comparisons,
        "limitations": [
            "The paired inputs differ only by added source-bound soft note relations, exact physical-Pad refinement of existing soft note relations, or removal of source-derived soft-near relations, plus derived problem identity.",
            "Quality metrics are placement proxies and do not establish routing, electrical, manufacturing, or functional acceptance.",
            "No reference-board placement or route geometry is used by this comparison.",
        ],
    }


def evaluate_surface_keepout_ablation_pair(
    baseline_input_path: Path,
    baseline_candidate_path: Path,
    baseline_verification_path: Path,
    treatment_input_path: Path,
    treatment_candidate_path: Path,
    treatment_verification_path: Path,
) -> dict[str, Any]:
    """Compare matched candidates with and without authenticated outer-hole keepouts."""
    baseline_input_bytes, baseline_input = _read_json(baseline_input_path, "baseline input")
    baseline_candidate_bytes, baseline_candidates = _read_json(baseline_candidate_path, "baseline candidates")
    baseline_verification_bytes, baseline_verification = _read_json(
        baseline_verification_path, "baseline verification"
    )
    treatment_input_bytes, treatment_input = _read_json(treatment_input_path, "treatment input")
    treatment_candidate_bytes, treatment_candidates = _read_json(
        treatment_candidate_path, "treatment candidates"
    )
    treatment_verification_bytes, treatment_verification = _read_json(
        treatment_verification_path, "treatment verification"
    )

    baseline_input_sha = _sha256(baseline_input_bytes)
    baseline_candidate_sha = _sha256(baseline_candidate_bytes)
    treatment_input_sha = _sha256(treatment_input_bytes)
    treatment_candidate_sha = _sha256(treatment_candidate_bytes)
    _validate_surface_keepout_ablation_input_pair(baseline_input, treatment_input)
    baseline_problem, baseline_config = _read_problem_payload(baseline_input)
    treatment_problem, treatment_config = _read_problem_payload(treatment_input)
    if baseline_config != treatment_config or baseline_problem.source_sha256 != treatment_problem.source_sha256:
        raise ValueError("Keepout-ablation inputs must have identical optimizer settings and source identity.")

    from tools.placement_provenance import verify_rp2040_challenge_provenance

    source_provenance = verify_rp2040_challenge_provenance(treatment_input)
    _validate_candidate_set(
        baseline_candidates,
        input_data=baseline_input,
        input_sha256=baseline_input_sha,
        verification=baseline_verification,
        verification_input_sha=baseline_input_sha,
        verification_candidate_sha=baseline_candidate_sha,
        label="keepout-ablation control",
    )
    _validate_candidate_set(
        treatment_candidates,
        input_data=treatment_input,
        input_sha256=treatment_input_sha,
        verification=treatment_verification,
        verification_input_sha=treatment_input_sha,
        verification_candidate_sha=treatment_candidate_sha,
        label="source-derived keepout treatment",
    )
    if (baseline_candidates.get("engine_version") != treatment_candidates.get("engine_version")
            or baseline_candidates.get("algorithm") != treatment_candidates.get("algorithm")):
        raise ValueError("Keepout-ablation runs must use the same optimizer implementation.")

    baseline_by_seed = _candidates_by_seed(baseline_candidates, "keepout-ablation control")
    treatment_by_seed = _candidates_by_seed(treatment_candidates, "source-derived keepout treatment")
    if set(baseline_by_seed) != set(treatment_by_seed):
        raise ValueError("Keepout-ablation runs must contain the same candidate seeds.")

    comparisons = []
    for seed in sorted(baseline_by_seed):
        baseline_candidate = baseline_by_seed[seed]
        treatment_candidate = treatment_by_seed[seed]
        baseline_quality = evaluate_candidate_quality(treatment_problem, baseline_candidate, treatment_config)
        treatment_quality = evaluate_candidate_quality(treatment_problem, treatment_candidate, treatment_config)
        baseline_geometry_under_treatment = verify_candidate_geometry(
            treatment_problem,
            baseline_candidate,
            edge_clearance_mm=treatment_config.edge_clearance_mm,
        )
        treatment_geometry = verify_candidate_geometry(
            treatment_problem,
            treatment_candidate,
            edge_clearance_mm=treatment_config.edge_clearance_mm,
        )
        _require_same_component_inventory(baseline_quality, treatment_quality, seed)
        comparisons.append({
            "seed": seed,
            "control_candidate_id": baseline_candidate["candidate_id"],
            "treatment_candidate_id": treatment_candidate["candidate_id"],
            "changed_component_pose_count": _changed_pose_count(baseline_candidate, treatment_candidate),
            "control_optimizer_hard_violation_count": baseline_candidate["hard_violation_count"],
            "treatment_optimizer_hard_violation_count": treatment_candidate["hard_violation_count"],
            "control_geometry_under_treatment_violation_count": baseline_geometry_under_treatment[
                "independent_geometry_violation_count"
            ],
            "treatment_geometry_violation_count": treatment_geometry["independent_geometry_violation_count"],
            "control_metrics_under_treatment_objectives": _metrics(baseline_quality),
            "treatment_metrics": _metrics(treatment_quality),
            "metric_deltas_treatment_minus_control": {
                name: treatment_quality[name] - baseline_quality[name]
                for name in _METRIC_NAMES
            },
        })

    return {
        "schema_version": "pcb-placement-keepout-ablation-evaluation/1.0.0",
        "status": "matched_seed_keepout_ablation_evaluated",
        "recorded_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "comparison": {
            "control": "same fixed NPTH drill geometry with the source-derived outer-copper keepout fields removed",
            "treatment": "fixed NPTHs with authenticated 6 mm F.Cu/B.Cu copper keepouts",
            "changed_constraint_fields": [
                "surface_copper_keepout_diameter_mm",
                "surface_copper_keepout_layers",
                "surface_copper_keepout_disallow",
                "surface_copper_keepout_placement_enabled",
                "unknown_hard_constraints: inner-layer keepout status",
            ],
        },
        "source_provenance": {
            "status": source_provenance["status"],
            "source_hard_rules_verified": source_provenance["source_hard_rules_verified"],
            "outer_keepout": source_provenance["source_derived_facts"]["mounting_hole_surface_keepouts"],
        },
        "control": {
            "input_sha256": baseline_input_sha,
            "candidate_sha256": baseline_candidate_sha,
            "verification_sha256": _sha256(baseline_verification_bytes),
            "engine_version": baseline_candidates.get("engine_version"),
            "candidate_count": len(baseline_by_seed),
            "optimizer_hard_feasible_candidate_count": baseline_candidates.get("feasible_candidate_count"),
        },
        "treatment": {
            "input_sha256": treatment_input_sha,
            "candidate_sha256": treatment_candidate_sha,
            "verification_sha256": _sha256(treatment_verification_bytes),
            "engine_version": treatment_candidates.get("engine_version"),
            "candidate_count": len(treatment_by_seed),
            "optimizer_hard_feasible_candidate_count": treatment_candidates.get("feasible_candidate_count"),
        },
        "independent_treatment_geometry_feasible_count": sum(
            row["treatment_geometry_violation_count"] == 0 for row in comparisons
        ),
        "candidate_pair_count": len(comparisons),
        "comparisons": comparisons,
        "limitations": [
            "The control intentionally omits the source-derived copper keepout and is only an ablation baseline, not an accepted board input.",
            "Candidates are independently checked under the treatment keepout model; passing this modeled subset does not clear unknown internal-layer, enclosure, library, routing, thermal or PI conditions.",
            "Metric deltas are placement proxies and do not establish routing, electrical, manufacturing or functional acceptance.",
        ],
    }


def evaluate_optimizer_parameter_pair(
    baseline_input_path: Path,
    baseline_candidate_path: Path,
    baseline_verification_path: Path,
    treatment_input_path: Path,
    treatment_candidate_path: Path,
    treatment_verification_path: Path,
    *,
    changed_parameter: str = "relation_weight",
) -> dict[str, Any]:
    """Compare matched seeds while changing one explicitly allowed optimizer weight."""
    baseline_input_bytes, baseline_input = _read_json(baseline_input_path, "baseline input")
    baseline_candidate_bytes, baseline_candidates = _read_json(baseline_candidate_path, "baseline candidates")
    baseline_verification_bytes, baseline_verification = _read_json(
        baseline_verification_path, "baseline verification"
    )
    treatment_input_bytes, treatment_input = _read_json(treatment_input_path, "treatment input")
    treatment_candidate_bytes, treatment_candidates = _read_json(
        treatment_candidate_path, "treatment candidates"
    )
    treatment_verification_bytes, treatment_verification = _read_json(
        treatment_verification_path, "treatment verification"
    )

    baseline_input_sha = _sha256(baseline_input_bytes)
    baseline_candidate_sha = _sha256(baseline_candidate_bytes)
    treatment_input_sha = _sha256(treatment_input_bytes)
    treatment_candidate_sha = _sha256(treatment_candidate_bytes)
    baseline_config_problem, baseline_config = read_problem(baseline_input_path)
    treatment_config_problem, treatment_config = read_problem(treatment_input_path)
    _validate_optimizer_only_input_pair(baseline_input, treatment_input, changed_parameter)
    if baseline_config_problem.source_sha256 != treatment_config_problem.source_sha256:
        raise ValueError("Parameter-paired placement inputs must use the same source-board digest.")
    baseline_parameters = asdict(baseline_config)
    treatment_parameters = asdict(treatment_config)
    differing_parameters = {
        key for key in baseline_parameters
        if baseline_parameters[key] != treatment_parameters[key]
    }
    if differing_parameters != {changed_parameter}:
        raise ValueError(f"A parameter-paired run must change only {changed_parameter}.")

    _validate_candidate_set(
        baseline_candidates,
        input_data=baseline_input,
        input_sha256=baseline_input_sha,
        verification=baseline_verification,
        verification_input_sha=baseline_input_sha,
        verification_candidate_sha=baseline_candidate_sha,
        label="baseline",
    )
    _validate_candidate_set(
        treatment_candidates,
        input_data=treatment_input,
        input_sha256=treatment_input_sha,
        verification=treatment_verification,
        verification_input_sha=treatment_input_sha,
        verification_candidate_sha=treatment_candidate_sha,
        label="treatment",
    )
    if (baseline_candidates.get("engine_version") != treatment_candidates.get("engine_version")
            or baseline_candidates.get("algorithm") != treatment_candidates.get("algorithm")):
        raise ValueError("Parameter-paired runs must use the same optimizer implementation.")

    baseline_by_seed = _candidates_by_seed(baseline_candidates, "baseline")
    treatment_by_seed = _candidates_by_seed(treatment_candidates, "treatment")
    if set(baseline_by_seed) != set(treatment_by_seed):
        raise ValueError("Parameter-paired runs must contain the same candidate seeds.")

    comparisons = []
    for seed in sorted(baseline_by_seed):
        baseline_candidate = baseline_by_seed[seed]
        treatment_candidate = treatment_by_seed[seed]
        baseline_quality = evaluate_candidate_quality(
            baseline_config_problem, baseline_candidate, treatment_config
        )
        treatment_quality = evaluate_candidate_quality(
            baseline_config_problem, treatment_candidate, treatment_config
        )
        baseline_geometry = verify_candidate_geometry(
            baseline_config_problem,
            baseline_candidate,
            edge_clearance_mm=baseline_config.edge_clearance_mm,
        )
        treatment_geometry = verify_candidate_geometry(
            baseline_config_problem,
            treatment_candidate,
            edge_clearance_mm=baseline_config.edge_clearance_mm,
        )
        _require_same_component_inventory(baseline_quality, treatment_quality, seed)
        comparisons.append({
            "seed": seed,
            "baseline_candidate_id": baseline_candidate["candidate_id"],
            "treatment_candidate_id": treatment_candidate["candidate_id"],
            "changed_component_pose_count": _changed_pose_count(baseline_candidate, treatment_candidate),
            "baseline_search_diagnostics": _validated_search_diagnostics(
                baseline_candidate, "baseline", seed
            ),
            "treatment_search_diagnostics": _validated_search_diagnostics(
                treatment_candidate, "treatment", seed
            ),
            "baseline_geometry_violation_count": baseline_geometry["independent_geometry_violation_count"],
            "treatment_geometry_violation_count": treatment_geometry["independent_geometry_violation_count"],
            "baseline_metrics_under_shared_objectives": _metrics(baseline_quality),
            "treatment_metrics_under_shared_objectives": _metrics(treatment_quality),
            "metric_deltas_treatment_minus_baseline": {
                name: treatment_quality[name] - baseline_quality[name]
                for name in _METRIC_NAMES
            },
            "schematic_note_relation_comparisons": _compare_note_relations(
                baseline_quality.get("soft_relation_metrics", []),
                treatment_quality.get("soft_relation_metrics", []),
            ),
        })

    return {
        "schema_version": "pcb-placement-parameter-pair-evaluation/1.0.0",
        "status": "matched_seed_parameter_pair_evaluated",
        "recorded_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "changed_parameter": changed_parameter,
        "baseline": {
            "input_sha256": baseline_input_sha,
            "candidate_sha256": baseline_candidate_sha,
            "verification_sha256": _sha256(baseline_verification_bytes),
            "engine_version": baseline_candidates.get("engine_version"),
            "optimizer_parameters": baseline_parameters,
        },
        "treatment": {
            "input_sha256": treatment_input_sha,
            "candidate_sha256": treatment_candidate_sha,
            "verification_sha256": _sha256(treatment_verification_bytes),
            "engine_version": treatment_candidates.get("engine_version"),
            "optimizer_parameters": treatment_parameters,
        },
        "candidate_pair_count": len(comparisons),
        "optimizer_hard_feasible_candidate_count": {
            "baseline": baseline_candidates.get("feasible_candidate_count"),
            "treatment": treatment_candidates.get("feasible_candidate_count"),
        },
        "independent_geometry_feasible_candidate_count": {
            "baseline": sum(row["baseline_geometry_violation_count"] == 0 for row in comparisons),
            "treatment": sum(row["treatment_geometry_violation_count"] == 0 for row in comparisons),
        },
        "comparisons": comparisons,
        "limitations": [
            "The normalized placement inputs are identical except for optimizer.relation_weight.",
            "The same source, hard constraints, component poses and relations are used by the independent quality evaluator.",
            "Quality metrics are placement proxies and do not establish routing, electrical, manufacturing, or functional acceptance.",
        ],
    }


def evaluate_search_budget_pair(
    baseline_input_path: Path,
    baseline_candidate_path: Path,
    baseline_verification_path: Path,
    treatment_input_path: Path,
    treatment_candidate_path: Path,
    treatment_verification_path: Path,
) -> dict[str, Any]:
    """Compare matched seeds across equal-budget candidate/annealing allocations."""
    baseline_input_bytes, baseline_input = _read_json(baseline_input_path, "baseline input")
    baseline_candidate_bytes, baseline_candidates = _read_json(baseline_candidate_path, "baseline candidates")
    baseline_verification_bytes, baseline_verification = _read_json(
        baseline_verification_path, "baseline verification"
    )
    treatment_input_bytes, treatment_input = _read_json(treatment_input_path, "treatment input")
    treatment_candidate_bytes, treatment_candidates = _read_json(
        treatment_candidate_path, "treatment candidates"
    )
    treatment_verification_bytes, treatment_verification = _read_json(
        treatment_verification_path, "treatment verification"
    )

    baseline_input_sha = _sha256(baseline_input_bytes)
    baseline_candidate_sha = _sha256(baseline_candidate_bytes)
    treatment_input_sha = _sha256(treatment_input_bytes)
    treatment_candidate_sha = _sha256(treatment_candidate_bytes)
    baseline_problem, baseline_config = _read_problem_payload(baseline_input)
    treatment_problem, treatment_config = _read_problem_payload(treatment_input)
    changed_parameters = _validate_search_budget_input_pair(
        baseline_input,
        treatment_input,
        baseline_config,
        treatment_config,
    )
    if baseline_problem.source_sha256 != treatment_problem.source_sha256:
        raise ValueError("Search-budget inputs must use the same source-board digest.")

    _validate_candidate_set(
        baseline_candidates,
        input_data=baseline_input,
        input_sha256=baseline_input_sha,
        verification=baseline_verification,
        verification_input_sha=baseline_input_sha,
        verification_candidate_sha=baseline_candidate_sha,
        label="baseline",
    )
    _validate_candidate_set(
        treatment_candidates,
        input_data=treatment_input,
        input_sha256=treatment_input_sha,
        verification=treatment_verification,
        verification_input_sha=treatment_input_sha,
        verification_candidate_sha=treatment_candidate_sha,
        label="treatment",
    )
    if (baseline_candidates.get("engine_version") != treatment_candidates.get("engine_version")
            or baseline_candidates.get("algorithm") != treatment_candidates.get("algorithm")):
        raise ValueError("Search-budget runs must use the same optimizer implementation.")

    baseline_actual_steps = _validate_generated_search_candidate_metadata(
        baseline_candidates, baseline_problem, baseline_config, label="baseline"
    )
    treatment_actual_steps = _validate_generated_search_candidate_metadata(
        treatment_candidates, treatment_problem, treatment_config, label="treatment"
    )

    baseline_by_seed = _candidates_by_seed(baseline_candidates, "baseline")
    treatment_by_seed = _candidates_by_seed(treatment_candidates, "treatment")
    common_seeds = sorted(set(baseline_by_seed) & set(treatment_by_seed))
    if not common_seeds:
        raise ValueError("Search-budget runs must contain at least one matched candidate seed.")
    if changed_parameters == ["adaptive_search_batch_size"] and (
        set(baseline_by_seed) != set(treatment_by_seed)
        or baseline_actual_steps == 0
        or baseline_actual_steps != treatment_actual_steps
    ):
        raise ValueError("Adaptive-budget runs must use the same successful seeds and equal nonzero actual steps.")

    comparisons = []
    for seed in common_seeds:
        baseline_candidate = baseline_by_seed[seed]
        treatment_candidate = treatment_by_seed[seed]
        baseline_quality = evaluate_candidate_quality(treatment_problem, baseline_candidate, treatment_config)
        treatment_quality = evaluate_candidate_quality(treatment_problem, treatment_candidate, treatment_config)
        baseline_geometry = verify_candidate_geometry(
            treatment_problem,
            baseline_candidate,
            edge_clearance_mm=treatment_config.edge_clearance_mm,
        )
        treatment_geometry = verify_candidate_geometry(
            treatment_problem,
            treatment_candidate,
            edge_clearance_mm=treatment_config.edge_clearance_mm,
        )
        _require_same_component_inventory(baseline_quality, treatment_quality, seed)
        comparisons.append({
            "seed": seed,
            "baseline_candidate_id": baseline_candidate["candidate_id"],
            "treatment_candidate_id": treatment_candidate["candidate_id"],
            "baseline_actual_steps": baseline_candidate["iteration"],
            "treatment_actual_steps": treatment_candidate["iteration"],
            "changed_component_pose_count": _changed_pose_count(baseline_candidate, treatment_candidate),
            "baseline_search_diagnostics": _validated_search_diagnostics(
                baseline_candidate, "baseline", seed
            ),
            "treatment_search_diagnostics": _validated_search_diagnostics(
                treatment_candidate, "treatment", seed
            ),
            "baseline_geometry_status": baseline_geometry["status"],
            "baseline_geometry_violation_count": baseline_geometry["independent_geometry_violation_count"],
            "treatment_geometry_status": treatment_geometry["status"],
            "treatment_geometry_violation_count": treatment_geometry["independent_geometry_violation_count"],
            "baseline_metrics_under_shared_objectives": _metrics(baseline_quality),
            "treatment_metrics_under_shared_objectives": _metrics(treatment_quality),
            "metric_deltas_treatment_minus_baseline": {
                name: treatment_quality[name] - baseline_quality[name]
                for name in _METRIC_NAMES
            },
            "schematic_note_relation_comparisons": _compare_note_relations(
                baseline_quality.get("soft_relation_metrics", []),
                treatment_quality.get("soft_relation_metrics", []),
            ),
        })

    for path, expected_sha256, label in (
        (baseline_input_path, baseline_input_sha, "baseline input"),
        (baseline_candidate_path, baseline_candidate_sha, "baseline candidates"),
        (baseline_verification_path, _sha256(baseline_verification_bytes), "baseline verification"),
        (treatment_input_path, treatment_input_sha, "treatment input"),
        (treatment_candidate_path, treatment_candidate_sha, "treatment candidates"),
        (treatment_verification_path, _sha256(treatment_verification_bytes), "treatment verification"),
    ):
        _require_unchanged_artifact(path, expected_sha256, label)

    baseline_seeds = set(baseline_by_seed)
    treatment_seeds = set(treatment_by_seed)
    return {
        "schema_version": "pcb-placement-search-budget-pair-evaluation/1.1.0",
        "status": "matched_seed_search_budget_evaluated",
        "recorded_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "changed_parameters": changed_parameters,
        "total_simulated_annealing_steps": (
            baseline_config.candidate_count * baseline_config.iterations_per_candidate
        ),
        "baseline": {
            "input_sha256": baseline_input_sha,
            "candidate_sha256": baseline_candidate_sha,
            "verification_sha256": _sha256(baseline_verification_bytes),
            "engine_version": baseline_candidates.get("engine_version"),
            "optimizer_parameters": asdict(baseline_config),
            "candidate_count": len(baseline_by_seed),
            "actual_steps": baseline_actual_steps,
        },
        "treatment": {
            "input_sha256": treatment_input_sha,
            "candidate_sha256": treatment_candidate_sha,
            "verification_sha256": _sha256(treatment_verification_bytes),
            "engine_version": treatment_candidates.get("engine_version"),
            "optimizer_parameters": asdict(treatment_config),
            "candidate_count": len(treatment_by_seed),
            "actual_steps": treatment_actual_steps,
        },
        "matched_seed_count": len(common_seeds),
        "baseline_unmatched_seed_count": len(baseline_seeds - treatment_seeds),
        "treatment_unmatched_seed_count": len(treatment_seeds - baseline_seeds),
        "candidate_pair_count": len(comparisons),
        "optimizer_hard_feasible_candidate_count": {
            "baseline": baseline_candidates.get("feasible_candidate_count"),
            "treatment": treatment_candidates.get("feasible_candidate_count"),
        },
        "independent_geometry_feasible_candidate_count": {
            "baseline": sum(
                row.get("status") == "geometric_checks_pass"
                and row.get("independent_geometry_violation_count") == 0
                for row in baseline_verification["geometry"]
            ),
            "treatment": sum(
                row.get("status") == "geometric_checks_pass"
                and row.get("independent_geometry_violation_count") == 0
                for row in treatment_verification["geometry"]
            ),
        },
        "matched_seed_independent_geometry_feasible_candidate_count": {
            "baseline": sum(row["baseline_geometry_violation_count"] == 0 for row in comparisons),
            "treatment": sum(row["treatment_geometry_violation_count"] == 0 for row in comparisons),
        },
        "comparisons": comparisons,
        "limitations": [
            "Only the listed optimizer parameters differ between inputs.",
            "Matched seeds are evaluated under the treatment objective model.",
            "Quality metrics are placement proxies and do not establish routing, electrical, manufacturing, or functional acceptance.",
            "This comparison does not use reference-board coordinates or route geometry.",
        ],
    }


def _validate_generated_search_candidate_metadata(
    candidates: dict[str, Any],
    problem: PlacementProblem,
    config: OptimizerConfig,
    *,
    label: str,
) -> int:
    candidate_rows = candidates.get("candidates")
    requested_count = candidates.get("requested_candidate_count")
    configured_count = config.candidate_count
    engine_version = candidates.get("engine_version")
    if candidates.get("engine_id") != ENGINE_ID or not isinstance(engine_version, str) or not engine_version:
        raise ValueError(f"{label} optimizer identity is invalid.")
    if requested_count != configured_count:
        raise ValueError(f"{label} requested candidate count differs from the normalized optimizer input.")
    if candidates.get("candidate_count") != len(candidate_rows):
        raise ValueError(f"{label} candidate count differs from its candidate inventory.")
    if candidates.get("iterations_per_candidate") != config.iterations_per_candidate:
        raise ValueError(f"{label} iterations per candidate differ from the normalized optimizer input.")
    if candidates.get("total_iterations") != configured_count * config.iterations_per_candidate:
        raise ValueError(f"{label} total iteration budget differs from the normalized optimizer input.")
    feasible_count = sum(row.get("feasible") is True for row in candidate_rows)
    if candidates.get("feasible_candidate_count") != feasible_count:
        raise ValueError(f"{label} feasible candidate count differs from its candidate inventory.")

    failed_starts = candidates.get("failed_starts")
    if not isinstance(failed_starts, list):
        raise ValueError(f"{label} failed-start inventory must be a list.")
    failed_indices: set[int] = set()
    for index, failed_start in enumerate(failed_starts):
        if not isinstance(failed_start, dict):
            raise ValueError(f"{label} failed start {index} is malformed.")
        candidate_index = failed_start.get("candidate_index")
        if (not isinstance(candidate_index, int) or isinstance(candidate_index, bool)
                or not 0 <= candidate_index < configured_count
                or candidate_index in failed_indices
                or not isinstance(failed_start.get("reason"), str)
                or not failed_start["reason"]):
            raise ValueError(f"{label} failed-start indices or reasons are invalid.")
        failed_indices.add(candidate_index)

    iterations_by_index: dict[int, int] = {}
    mutable_components_exist = any(not component.locked for component in problem.components)
    expected_iteration_count = config.iterations_per_candidate if mutable_components_exist else 0
    adaptive = config.adaptive_search_batch_size is not None
    component_ids = {component.component_id for component in problem.components}
    for index, candidate in enumerate(candidate_rows):
        seed = candidate.get("seed")
        if not isinstance(seed, int) or isinstance(seed, bool):
            raise ValueError(f"{label} candidate {index} seed is invalid.")
        seed_offset = seed - config.random_seed
        if seed_offset < 0 or seed_offset % 104729 != 0:
            raise ValueError(f"{label} candidate {index} seed is not from the configured candidate sequence.")
        candidate_index = seed_offset // 104729
        if candidate_index >= configured_count:
            raise ValueError(f"{label} candidate {index} seed does not identify a requested candidate index.")
        if candidate_index in iterations_by_index:
            raise ValueError(f"{label} candidate seeds do not identify unique requested candidate indices.")
        if candidate_index in failed_indices:
            raise ValueError(f"{label} candidate index also appears as a failed start.")
        iteration = candidate.get("iteration")
        if type(iteration) is not int or iteration < 0:
            raise ValueError(f"{label} candidate {index} iteration count is invalid.")
        if (not adaptive or not mutable_components_exist) and iteration != expected_iteration_count:
            raise ValueError(f"{label} candidate {index} iteration count differs from its requested search budget.")
        iterations_by_index[candidate_index] = iteration
        diagnostics = _validated_search_diagnostics(candidate, label, seed)
        if adaptive and diagnostics is None:
            raise ValueError(f"{label} adaptive candidate {index} lacks search diagnostics.")

        raw_poses = candidate.get("poses")
        if not isinstance(raw_poses, Mapping) or set(raw_poses) != component_ids:
            raise ValueError(f"{label} candidate {index} pose inventory differs from the normalized input.")
        poses = {}
        for component_id, raw_pose in raw_poses.items():
            if not isinstance(raw_pose, dict):
                raise ValueError(f"{label} candidate {index} pose for {component_id} is malformed.")
            x_mm = raw_pose.get("x_mm")
            y_mm = raw_pose.get("y_mm")
            rotation = raw_pose.get("rotation")
            side = raw_pose.get("side")
            if (type(x_mm) not in {int, float} or not math.isfinite(x_mm)
                    or type(y_mm) not in {int, float} or not math.isfinite(y_mm)
                    or not isinstance(rotation, int) or isinstance(rotation, bool)
                    or not isinstance(side, str)):
                raise ValueError(f"{label} candidate {index} pose for {component_id} has invalid values.")
            pose = Pose(float(x_mm), float(y_mm), rotation, side)
            pose.validate()
            poses[component_id] = pose
        expected_candidate_id = _candidate_digest(
            problem, poses, config, candidate_index, engine_version=engine_version
        )[:20]
        if candidate.get("candidate_id") != expected_candidate_id:
            raise ValueError(f"{label} candidate {index} identity is inconsistent with its seed and poses.")

    expected_indices = set(range(configured_count))
    if iterations_by_index.keys() | failed_indices != expected_indices:
        raise ValueError(f"{label} candidate and failed-start inventories omit a requested candidate index.")
    if adaptive:
        _validate_adaptive_batches(candidates.get("search_budget"), config, iterations_by_index,
                                   mutable_components_exist, label)
    elif "search_budget" in candidates:
        raise ValueError(f"{label} uniform-budget candidate result unexpectedly has adaptive batches.")
    return sum(iterations_by_index.values())


def _validate_adaptive_batches(
    budget: Any,
    config: OptimizerConfig,
    iterations_by_index: dict[int, int],
    mutable_components_exist: bool,
    label: str,
) -> None:
    batch_size = config.adaptive_search_batch_size
    if batch_size is None or not isinstance(budget, dict) or budget.get("mode") != "adaptive_batches_v1":
        raise ValueError(f"{label} adaptive batch receipt is missing or malformed.")
    eligible_indices = sorted(iterations_by_index) if mutable_components_exist else []
    eligible_budget = len(eligible_indices) * config.iterations_per_candidate
    totals = {
        "batch_size": batch_size,
        "requested_proposal_count": config.candidate_count * config.iterations_per_candidate,
        "eligible_proposal_count": eligible_budget,
        "actual_proposal_count": eligible_budget,
    }
    if any(type(budget.get(field)) is not int or budget[field] != expected for field, expected in totals.items()):
        raise ValueError(f"{label} adaptive batch receipt totals differ from the configured search budget.")
    batches = budget.get("batches")
    full_batches, remainder = divmod(eligible_budget, batch_size)
    if not isinstance(batches, list) or len(batches) != full_batches + bool(remainder):
        raise ValueError(f"{label} adaptive batch inventory does not spend the eligible search budget.")
    allocated = {index: 0 for index in eligible_indices}
    for batch_number, batch in enumerate(batches):
        candidate_index = batch.get("candidate_index") if isinstance(batch, dict) else None
        proposal_count = batch.get("proposal_count") if isinstance(batch, dict) else None
        expected_count = batch_size if batch_number < full_batches else remainder
        if (type(candidate_index) is not int or candidate_index not in allocated
                or type(proposal_count) is not int or proposal_count != expected_count):
            raise ValueError(f"{label} adaptive batch {batch_number} has invalid index or proposal count.")
        if batch_number < len(eligible_indices) and candidate_index != eligible_indices[batch_number]:
            raise ValueError(f"{label} adaptive batches do not warm up every successful seed in index order.")
        allocated[candidate_index] += proposal_count
    if any(iterations_by_index[index] != steps for index, steps in allocated.items()):
        raise ValueError(f"{label} adaptive batches do not match per-seed iteration counts.")


def _require_unchanged_artifact(path: Path, expected_sha256: str, label: str) -> None:
    try:
        observed_sha256 = _sha256(path.read_bytes())
    except OSError as error:
        raise ValueError(f"{label} disappeared during paired evaluation.") from error
    if observed_sha256 != expected_sha256:
        raise ValueError(f"{label} changed during paired evaluation.")


def _validated_search_diagnostics(
    candidate: Mapping[str, Any],
    label: str,
    seed: int,
) -> dict[str, int] | None:
    diagnostics = candidate.get("search_diagnostics")
    if diagnostics is None:
        return None
    if not isinstance(diagnostics, dict):
        raise ValueError(f"{label} candidate seed {seed} search diagnostics must be an object.")
    prior_names = (
        "proposed_move_count",
        "geometry_rejected_move_count",
        "scored_move_count",
        "accepted_non_uphill_move_count",
        "accepted_uphill_move_count",
        "rejected_uphill_move_count",
        "best_score_iteration",
    )
    relation_reject_name = "hard_relation_rejected_move_count"
    coordinated_names = (
        "coordinated_proposed_move_count",
        "coordinated_scored_move_count",
        "coordinated_accepted_move_count",
        "coordinated_rejected_move_count",
        "coordinated_geometry_rejected_move_count",
        "coordinated_hard_relation_rejected_move_count",
        "coordinated_rejected_uphill_move_count",
    )
    allowed_names = {*prior_names, relation_reject_name, *coordinated_names}
    if not set(prior_names).issubset(diagnostics) or set(diagnostics) - allowed_names:
        raise ValueError(f"{label} candidate seed {seed} search diagnostic counters are malformed.")
    coordinated_names_present = set(coordinated_names) & set(diagnostics)
    if coordinated_names_present and coordinated_names_present != set(coordinated_names):
        raise ValueError(
            f"{label} candidate seed {seed} coordinated-move diagnostic counters are malformed."
        )
    normalized = dict(diagnostics)
    normalized.setdefault(relation_reject_name, 0)
    normalized.update({name: 0 for name in coordinated_names if name not in normalized})
    if any(not isinstance(normalized.get(name), int)
           or isinstance(normalized.get(name), bool)
           or normalized[name] < 0 for name in normalized):
        raise ValueError(f"{label} candidate seed {seed} search diagnostic counters are malformed.")
    iteration_count = candidate.get("iteration")
    if (diagnostics["proposed_move_count"] != iteration_count
            or diagnostics["proposed_move_count"] != (
                normalized["geometry_rejected_move_count"]
                + normalized[relation_reject_name]
                + normalized["scored_move_count"]
            )
            or diagnostics["scored_move_count"] != (
                diagnostics["accepted_non_uphill_move_count"]
                + diagnostics["accepted_uphill_move_count"]
                + diagnostics["rejected_uphill_move_count"]
            )
            or diagnostics["best_score_iteration"] > iteration_count):
        raise ValueError(f"{label} candidate seed {seed} search diagnostic counters are inconsistent.")
    if (
        normalized["coordinated_proposed_move_count"]
        != normalized["coordinated_geometry_rejected_move_count"]
        + normalized["coordinated_hard_relation_rejected_move_count"]
        + normalized["coordinated_scored_move_count"]
        or normalized["coordinated_scored_move_count"]
        != normalized["coordinated_accepted_move_count"]
        + normalized["coordinated_rejected_uphill_move_count"]
        or normalized["coordinated_proposed_move_count"]
        != normalized["coordinated_accepted_move_count"]
        + normalized["coordinated_rejected_move_count"]
        or normalized["coordinated_rejected_move_count"]
        != normalized["coordinated_geometry_rejected_move_count"]
        + normalized["coordinated_hard_relation_rejected_move_count"]
        + normalized["coordinated_rejected_uphill_move_count"]
        or normalized["coordinated_proposed_move_count"] > normalized["proposed_move_count"]
        or normalized["coordinated_geometry_rejected_move_count"]
        > normalized["geometry_rejected_move_count"]
        or normalized["coordinated_hard_relation_rejected_move_count"]
        > normalized[relation_reject_name]
        or normalized["coordinated_scored_move_count"] > normalized["scored_move_count"]
        or normalized["coordinated_accepted_move_count"]
        > normalized["accepted_non_uphill_move_count"] + normalized["accepted_uphill_move_count"]
        or normalized["coordinated_rejected_uphill_move_count"]
        > normalized["rejected_uphill_move_count"]
    ):
        raise ValueError(
            f"{label} candidate seed {seed} coordinated-move diagnostic counters are inconsistent."
        )
    return {name: normalized[name] for name in (*prior_names, relation_reject_name, *coordinated_names)}


def _validate_search_budget_input_pair(
    baseline: dict[str, Any],
    treatment: dict[str, Any],
    baseline_config: OptimizerConfig,
    treatment_config: OptimizerConfig,
) -> list[str]:
    baseline_without_optimizer = json.loads(json.dumps(baseline))
    treatment_without_optimizer = json.loads(json.dumps(treatment))
    baseline_without_optimizer.pop("optimizer", None)
    treatment_without_optimizer.pop("optimizer", None)
    if baseline_without_optimizer != treatment_without_optimizer:
        raise ValueError("Search-budget inputs differ outside the optimizer settings.")
    differing_parameters = {
        name for name in asdict(baseline_config)
        if getattr(baseline_config, name) != getattr(treatment_config, name)
    }
    if differing_parameters == {"adaptive_search_batch_size"}:
        if baseline_config.adaptive_search_batch_size is not None or treatment_config.adaptive_search_batch_size is None:
            raise ValueError("Adaptive search-budget comparison requires a uniform baseline and adaptive treatment.")
    elif (differing_parameters != {"candidate_count", "iterations_per_candidate"}
          or baseline_config.adaptive_search_batch_size is not None):
        raise ValueError(
            "Search-budget comparison must change only candidate_count and iterations_per_candidate for uniform runs, "
            "or only adaptive_search_batch_size to compare uniform and adaptive allocation."
        )
    baseline_budget = baseline_config.candidate_count * baseline_config.iterations_per_candidate
    treatment_budget = treatment_config.candidate_count * treatment_config.iterations_per_candidate
    if baseline_budget != treatment_budget:
        raise ValueError("Search-budget inputs must use the same total simulated-annealing step budget.")
    if baseline_config.random_seed != treatment_config.random_seed:
        raise ValueError("Search-budget inputs must use the same base random seed.")
    return sorted(differing_parameters)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-input", type=Path, required=True)
    parser.add_argument("--baseline-candidates", type=Path, required=True)
    parser.add_argument("--baseline-verification", type=Path, required=True)
    parser.add_argument("--treatment-input", type=Path, required=True)
    parser.add_argument("--treatment-candidates", type=Path, required=True)
    parser.add_argument("--treatment-verification", type=Path, required=True)
    parser.add_argument("--comparison-mode", choices=(
        "relation-overlay", "optimizer-parameter", "congestion-weight", "initial-temperature",
        "search-budget", "surface-keepout-ablation",
    ),
                        default="relation-overlay")
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args(argv)
    evaluator = {
        "relation-overlay": evaluate_placement_pair,
        "optimizer-parameter": evaluate_optimizer_parameter_pair,
        "congestion-weight": evaluate_optimizer_parameter_pair,
        "initial-temperature": evaluate_optimizer_parameter_pair,
        "search-budget": evaluate_search_budget_pair,
        "surface-keepout-ablation": evaluate_surface_keepout_ablation_pair,
    }[arguments.comparison_mode]
    evaluator_arguments = (
        arguments.baseline_input,
        arguments.baseline_candidates,
        arguments.baseline_verification,
        arguments.treatment_input,
        arguments.treatment_candidates,
        arguments.treatment_verification,
    )
    if arguments.comparison_mode in {"congestion-weight", "initial-temperature"}:
        changed_parameter = (
            "congestion_weight"
            if arguments.comparison_mode == "congestion-weight"
            else "initial_temperature"
        )
        result = evaluator(*evaluator_arguments, changed_parameter=changed_parameter)
    else:
        result = evaluator(*evaluator_arguments)
    _write_new_file(
        arguments.output,
        json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
    )
    summary = {
        "status": result["status"],
        "candidate_pair_count": result["candidate_pair_count"],
        "output": arguments.output.as_posix(),
    }
    if arguments.comparison_mode == "relation-overlay":
        summary["added_soft_relation_ids"] = result["added_soft_relation_ids"]
        summary["refined_soft_relation_ids"] = result["refined_soft_relation_ids"]
        summary["removed_soft_relation_ids"] = result["removed_soft_relation_ids"]
    elif arguments.comparison_mode in {"optimizer-parameter", "congestion-weight", "initial-temperature"}:
        summary["changed_parameter"] = result["changed_parameter"]
        parameter_name = result["changed_parameter"]
        summary[f"baseline_{parameter_name}"] = result["baseline"]["optimizer_parameters"][parameter_name]
        summary[f"treatment_{parameter_name}"] = result["treatment"]["optimizer_parameters"][parameter_name]
    elif arguments.comparison_mode == "surface-keepout-ablation":
        summary["independent_treatment_geometry_feasible_count"] = result[
            "independent_treatment_geometry_feasible_count"
        ]
        summary["source_provenance_status"] = result["source_provenance"]["status"]
    else:
        summary["matched_seed_count"] = result["matched_seed_count"]
        summary["total_simulated_annealing_steps"] = result["total_simulated_annealing_steps"]
    sys.stdout.write(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    return 0


def _validate_optimizer_only_input_pair(
    baseline: dict[str, Any],
    treatment: dict[str, Any],
    changed_parameter: str,
) -> None:
    if baseline.get("problem_id") != treatment.get("problem_id"):
        raise ValueError("Parameter-paired placement inputs must preserve the same problem identity.")
    baseline_without_optimizer = json.loads(json.dumps(baseline))
    treatment_without_optimizer = json.loads(json.dumps(treatment))
    baseline_optimizer = baseline_without_optimizer.pop("optimizer", None)
    treatment_optimizer = treatment_without_optimizer.pop("optimizer", None)
    if baseline_without_optimizer != treatment_without_optimizer:
        raise ValueError("Parameter-paired inputs differ outside the optimizer settings.")
    if not isinstance(baseline_optimizer, dict) or not isinstance(treatment_optimizer, dict):
        raise ValueError("Parameter-paired inputs require optimizer configuration objects.")
    differences = {
        key for key in set(baseline_optimizer) | set(treatment_optimizer)
        if baseline_optimizer.get(key) != treatment_optimizer.get(key)
    }
    if changed_parameter not in {"relation_weight", "congestion_weight", "initial_temperature"}:
        raise ValueError(
            "Optimizer parameter pairing only supports relation_weight, congestion_weight, "
            "or initial_temperature."
        )
    if differences != {changed_parameter}:
        raise ValueError(f"The only explicit optimizer input difference must be {changed_parameter}.")


def _validate_relation_only_input_pair(baseline: dict[str, Any], treatment: dict[str, Any]) -> dict[str, list[str]]:
    baseline_non_relations = json.loads(json.dumps(baseline))
    treatment_non_relations = json.loads(json.dumps(treatment))
    baseline_non_relations.pop("problem_id", None)
    treatment_non_relations.pop("problem_id", None)
    supported_schemas = {
        "pcb-placement-problem/1.0.0",
        "pcb-placement-problem/1.1.0",
        "pcb-placement-problem/1.2.0",
        "pcb-placement-problem/1.3.0",
        "pcb-placement-problem/1.4.0",
        "pcb-placement-problem/1.5.0",
    }
    baseline_schema = baseline_non_relations.pop("schema_version", None)
    treatment_schema = treatment_non_relations.pop("schema_version", None)
    if baseline_schema not in supported_schemas or treatment_schema not in supported_schemas:
        raise ValueError("Paired inputs use an unsupported placement schema version.")
    baseline_constraints = baseline_non_relations.get("constraints")
    treatment_constraints = treatment_non_relations.get("constraints")
    if not isinstance(baseline_constraints, dict) or not isinstance(treatment_constraints, dict):
        raise ValueError("Paired inputs require normalized constraint objects.")
    baseline_relations = baseline_constraints.pop("relations", None)
    treatment_relations = treatment_constraints.pop("relations", None)
    if baseline_non_relations != treatment_non_relations:
        raise ValueError("Paired inputs differ outside relation inventory and derived problem identity.")
    if not isinstance(baseline_relations, list) or not isinstance(treatment_relations, list):
        raise ValueError("Paired inputs require relation inventories.")
    baseline_by_id = _unique_relation_index(baseline_relations, "baseline")
    treatment_by_id = _unique_relation_index(treatment_relations, "treatment")
    source_sha256 = (
        treatment.get("functional_analysis", {}).get("source_schematic_sha256")
        if isinstance(treatment.get("functional_analysis"), dict)
        else treatment.get("source", {}).get("sha256")
    )
    baseline_nets = baseline.get("nets")
    if not isinstance(baseline_nets, list):
        raise ValueError("Paired soft-relation inputs require the normalized Net inventory.")
    shared_components_by_net = {}
    for net in baseline_nets:
        if not isinstance(net, dict) or not isinstance(net.get("net_id"), str):
            raise ValueError("Baseline Net inventory is malformed for relation validation.")
        endpoints = net.get("endpoints")
        if not isinstance(endpoints, list):
            raise ValueError("Baseline Net endpoint inventory is malformed for relation validation.")
        shared_components_by_net[net["net_id"]] = {
            endpoint[0] for endpoint in endpoints
            if isinstance(endpoint, list) and len(endpoint) == 2 and isinstance(endpoint[0], str)
        }
    removed = [key for key in baseline_by_id.keys() - treatment_by_id.keys()]
    for relation_id in removed:
        relation = baseline_by_id[relation_id]
        evidence = relation.get("evidence", {})
        components = relation.get("components")
        shared_net_ids = relation.get("shared_net_ids")
        supporting_net_ids = relation.get("supporting_net_ids")
        if (not relation_id.startswith("soft-near:")
                or relation.get("kind") != "near"
                or relation.get("hard") is not False
                or relation.get("status") != "derived"
                or evidence.get("status") != "derived"
                or evidence.get("sha256") != source_sha256
                or not isinstance(components, list)
                or len(components) != 2
                or any(component not in {row.get("component_id") for row in baseline.get("components", [])}
                       for component in components)
                or not isinstance(shared_net_ids, list)
                or not isinstance(supporting_net_ids, list)
                or shared_net_ids != supporting_net_ids
                or not supporting_net_ids
                or len(set(supporting_net_ids)) != len(supporting_net_ids)
                or any(net_id not in shared_components_by_net
                       or not set(components).issubset(shared_components_by_net[net_id])
                       for net_id in supporting_net_ids)
                or not _locator_lists_only_supply_ground(evidence.get("locator"))
                or len(_shared_net_labels(evidence.get("locator")) or ()) != len(supporting_net_ids)
                or "pad_groups" in relation):
            raise ValueError("Removed relations must be source-bound supply/ground-only soft-near relations without pad anchors.")
    added = [treatment_by_id[key] for key in treatment_by_id.keys() - baseline_by_id.keys()]
    refined = []
    for relation_id, before in baseline_by_id.items():
        if relation_id in removed:
            continue
        after = treatment_by_id[relation_id]
        if before == after:
            continue
        if relation_id.startswith("soft-near:"):
            _validate_soft_near_evidence_refinement(
                before,
                after,
                relation_id,
                source_sha256,
                shared_components_by_net,
            )
        else:
            _validate_soft_relation_refinement(before, after, relation_id, source_sha256)
        refined.append(relation_id)
    if not added and not refined and not removed:
        raise ValueError("Removed relations were not supported or verified as derived soft-near relations.")
    for relation in added:
        evidence = relation.get("evidence", {})
        source_note = relation.get("source_note", {})
        if (not relation.get("relation_id", "").startswith("placement-note:")
                or relation.get("kind") != "near"
                or relation.get("hard") is not False
                or evidence.get("status") != "observed"
                or evidence.get("sha256") != source_sha256
                or not isinstance(source_note, dict)
                or not isinstance(source_note.get("note_id"), str)
                or not isinstance(source_note.get("text"), str)):
            raise ValueError("Added relation must be a source-bound, soft proximity note.")
    constraints = treatment["constraints"]
    nets = constraints.get("nets")
    if nets is None:
        nets = treatment.get("nets")
    endpoint_nets = {}
    for net in nets if isinstance(nets, list) else []:
        if not isinstance(net, dict) or not isinstance(net.get("net_id"), str):
            raise ValueError("Treatment Net inventory is malformed for relation validation.")
        endpoints = net.get("endpoints")
        if not isinstance(endpoints, list):
            raise ValueError("Treatment Net endpoints are malformed for relation validation.")
        for endpoint in endpoints:
            if not isinstance(endpoint, list) or len(endpoint) != 2:
                raise ValueError("Treatment physical Pad endpoint is malformed.")
            endpoint_nets.setdefault(tuple(endpoint), set()).add(net["net_id"])
    for relation_id in refined:
        relation = treatment_by_id[relation_id]
        if relation.get("pad_groups"):
            _validate_relation_pad_groups(relation, endpoint_nets)
    for relation in added:
        if relation.get("pad_groups"):
            _validate_relation_pad_groups(relation, endpoint_nets)
    return {
        "added": [item["relation_id"] for item in added],
        "refined": sorted(refined),
        "removed": sorted(removed),
    }


def _validate_surface_keepout_ablation_input_pair(
    baseline: dict[str, Any],
    treatment: dict[str, Any],
) -> None:
    if (baseline.get("schema_version") != "pcb-placement-problem/1.6.0"
            or treatment.get("schema_version") != "pcb-placement-problem/1.6.0"):
        raise ValueError("Surface keepout ablation requires placement schema 1.6.0 on both inputs.")
    if baseline.get("source") != treatment.get("source"):
        raise ValueError("Surface keepout ablation must use the exact same challenge source identity.")
    if baseline.get("optimizer") != treatment.get("optimizer"):
        raise ValueError("Surface keepout ablation must use the same optimizer configuration.")

    baseline_without_control_differences = json.loads(json.dumps(baseline))
    treatment_without_control_differences = json.loads(json.dumps(treatment))
    baseline_without_control_differences.pop("problem_id", None)
    treatment_without_control_differences.pop("problem_id", None)
    baseline_constraints = baseline_without_control_differences.get("constraints")
    treatment_constraints = treatment_without_control_differences.get("constraints")
    if not isinstance(baseline_constraints, dict) or not isinstance(treatment_constraints, dict):
        raise ValueError("Surface keepout ablation requires normalized constraint objects.")
    baseline_holes = baseline_constraints.pop("fixed_mechanical_holes", None)
    treatment_holes = treatment_constraints.pop("fixed_mechanical_holes", None)
    baseline_unknown = baseline_constraints.get("unknown_hard_constraints")
    treatment_unknown = treatment_constraints.get("unknown_hard_constraints")
    internal_layer_unknown = (
        "The source two-layer design does not establish mounting-hole copper keepouts on internal layers of the four-layer target."
    )
    if (not isinstance(baseline_unknown, list) or not isinstance(treatment_unknown, list)
            or treatment_unknown.count(internal_layer_unknown) != 1
            or internal_layer_unknown in baseline_unknown
            or [item for item in treatment_unknown if item != internal_layer_unknown] != baseline_unknown):
        raise ValueError("Surface keepout ablation may add only the exact source two-layer/internal-layer unknown.")
    baseline_constraints.pop("unknown_hard_constraints", None)
    treatment_constraints.pop("unknown_hard_constraints", None)
    if baseline_without_control_differences != treatment_without_control_differences:
        raise ValueError("Ablation inputs differ outside the exact fixed-hole keepout fields and related unknown gate.")
    if not isinstance(baseline_holes, list) or not isinstance(treatment_holes, list):
        raise ValueError("Surface keepout ablation requires fixed-hole inventories on both sides.")
    if len(baseline_holes) != 4 or len(treatment_holes) != 4:
        raise ValueError("Surface keepout ablation requires the exact four RP2040 mounting holes.")

    expected_layers = ["F.Cu", "B.Cu"]
    expected_disallow = ["tracks", "vias", "pads", "copperpour", "footprints"]
    for index, (control_hole, treatment_hole) in enumerate(zip(baseline_holes, treatment_holes), start=1):
        if not isinstance(control_hole, dict) or not isinstance(treatment_hole, dict):
            raise ValueError("Ablation fixed-hole rows must be objects.")
        expected_hole_id = f"mounting-hole-{index}"
        if (control_hole.get("hole_id") != expected_hole_id
                or treatment_hole.get("hole_id") != expected_hole_id):
            raise ValueError("Ablation fixed-hole identity/order differs from the RP2040 source inventory.")
        expected_control = {
            key: treatment_hole.get(key)
            for key in ("hole_id", "center_mm", "drill_diameter_mm")
        }
        control_evidence = control_hole.get("evidence")
        treatment_evidence = treatment_hole.get("evidence")
        if (not isinstance(control_evidence, dict) or not isinstance(treatment_evidence, dict)
                or control_evidence != {
                    **treatment_evidence,
                    "locator": f"RP2040 source MH{index} non-plated mounting hole",
                }
                or treatment_evidence.get("locator") != f"RP2040 source MH{index} NPTH and outer-copper keepout"):
            raise ValueError("Ablation hole evidence differs outside the exact keepout locator refinement.")
        if {key: control_hole.get(key) for key in expected_control} != expected_control:
            raise ValueError("Ablation control changed fixed-hole center, drill, identity or source binding.")
        if set(control_hole) != set(expected_control) | {"evidence"}:
            raise ValueError("Ablation control contains unexpected fixed-hole constraint fields.")
        if set(treatment_hole) != set(expected_control) | {"evidence"} | {
            "surface_copper_keepout_diameter_mm",
            "surface_copper_keepout_layers",
            "surface_copper_keepout_disallow",
            "surface_copper_keepout_placement_enabled",
        }:
            raise ValueError("Keepout treatment contains unsupported fixed-hole fields.")
        if (treatment_hole.get("surface_copper_keepout_diameter_mm") != 6.0
                or treatment_hole.get("surface_copper_keepout_layers") != expected_layers
                or treatment_hole.get("surface_copper_keepout_disallow") != expected_disallow
                or treatment_hole.get("surface_copper_keepout_placement_enabled") is not False):
            raise ValueError("Treatment keepout fields differ from the authenticated source specification.")


def _validate_soft_near_evidence_refinement(
    before,
    after,
    relation_id,
    source_sha256,
    shared_components_by_net,
):
    before_evidence = before.get("evidence")
    after_evidence = after.get("evidence")
    if (not relation_id.startswith("soft-near:")
            or before.get("kind") != "near"
            or before.get("hard") is not False
            or before.get("status") != "derived"
            or after.get("kind") != "near"
            or after.get("hard") is not False
            or after.get("status") != "derived"
            or before.get("components") != after.get("components")
            or not isinstance(before.get("components"), list)
            or len(before["components"]) != 2
            or "pad_groups" in before or "pad_groups" in after
            or not isinstance(before_evidence, dict)
            or not isinstance(after_evidence, dict)
            or before_evidence.get("status") != "derived"
            or after_evidence.get("status") != "derived"
            or before_evidence.get("sha256") != source_sha256
            or after_evidence.get("sha256") != source_sha256):
        raise ValueError("Only source-bound unanchored derived soft-near evidence may be refined.")
    before_support = before.get("supporting_net_ids")
    after_support = after.get("supporting_net_ids")
    if (not isinstance(before_support, list) or not isinstance(after_support, list)
            or len(set(before_support)) != len(before_support)
            or len(set(after_support)) != len(after_support)
            or not set(after_support) < set(before_support)
            or not _supply_ground_only_net_removal(before_evidence, after_evidence,
                                                   before_support, after_support)
            or before.get("shared_net_ids") != before_support
            or after.get("shared_net_ids") != after_support
            or any(net_id not in shared_components_by_net
                   or not set(before["components"]).issubset(shared_components_by_net[net_id])
                   for net_id in before_support)
            or any(net_id not in shared_components_by_net
                   or not set(after["components"]).issubset(shared_components_by_net[net_id])
                   for net_id in after_support)):
        raise ValueError("Soft-near refinement must strictly narrow its exact shared and supporting Net set.")
    allowed = {"shared_net_ids", "supporting_net_ids", "evidence"}
    if any(before.get(key) != after.get(key) for key in set(before) | set(after) if key not in allowed):
        raise ValueError("Soft-near refinement changed placement semantics beyond shared-Net evidence.")
    expected_evidence = dict(before_evidence)
    expected_evidence["locator"] = after_evidence.get("locator")
    if after_evidence != expected_evidence:
        raise ValueError("Soft-near refinement changed evidence provenance or status.")
    if not isinstance(after_evidence.get("locator"), str) or not after_evidence["locator"]:
        raise ValueError("Soft-near refinement must preserve a descriptive source-evidence locator.")


def _shared_net_labels(locator: Any) -> list[str] | None:
    prefix = "shared schematic nets: "
    if not isinstance(locator, str) or not locator.startswith(prefix) or "; role: " not in locator:
        return None
    labels_text = locator[len(prefix):].split("; role: ", 1)[0]
    if not labels_text or labels_text.startswith("unlabeled shared nets"):
        return None
    labels = [label.strip() for label in labels_text.split(",")]
    if any(not label for label in labels) or len(set(labels)) != len(labels):
        return None
    return labels


def _is_supply_ground_label(label: str) -> bool:
    normalized = label.strip().casefold()
    normalized = normalized[1:] if normalized.startswith("+") else normalized
    if normalized in {
        "gnd", "ground", "vss", "vssa", "vssd", "agnd", "dgnd",
        "vcc", "vdd", "vdda", "vddd", "vbus", "vreg", "3v3", "5v",
    }:
        return True
    return re.fullmatch(r"-?\d+(?:\.\d+)?v\d*", normalized) is not None


def _locator_lists_only_supply_ground(locator: Any) -> bool:
    labels = _shared_net_labels(locator)
    return bool(labels) and all(_is_supply_ground_label(label) for label in labels)


def _supply_ground_only_net_removal(
    before_evidence: Mapping[str, Any],
    after_evidence: Mapping[str, Any],
    before_support: list[str],
    after_support: list[str],
) -> bool:
    before_labels = _shared_net_labels(before_evidence.get("locator"))
    after_labels = _shared_net_labels(after_evidence.get("locator"))
    if (before_labels is None or after_labels is None
            or len(before_labels) != len(before_support)
            or len(after_labels) != len(after_support)
            or not set(after_labels) < set(before_labels)):
        return False
    removed_labels = set(before_labels) - set(after_labels)
    removed_net_count = len(set(before_support) - set(after_support))
    return (
        len(removed_labels) == removed_net_count
        and all(_is_supply_ground_label(label) for label in removed_labels)
    )


def _validate_soft_relation_refinement(before, after, relation_id, source_sha256):
    if (not relation_id.startswith("placement-note:")
            or before.get("kind") != "near" or before.get("hard") is not False
            or after.get("kind") != "near" or after.get("hard") is not False
            or before.get("evidence") != after.get("evidence")
            or after.get("evidence", {}).get("status") != "observed"
            or after.get("evidence", {}).get("sha256") != source_sha256
            or before.get("source_note") != after.get("source_note")
            or before.get("components") != after.get("components")):
        raise ValueError("Only an existing source-bound soft schematic-note relation may be refined.")
    allowed = {
        "maximum_distance_mm", "shared_net_ids", "supporting_net_ids", "pad_groups", "objective_weight"
    }
    if any(before.get(key) != after.get(key) for key in set(before) | set(after) if key not in allowed):
        raise ValueError("Schematic-note refinement changed fields outside its distance and exact Pad anchoring.")
    if not isinstance(after.get("pad_groups"), list) or len(after["pad_groups"]) != 2:
        raise ValueError("Schematic-note refinement requires two exact physical Pad groups.")
    if "objective_weight" in after:
        weight = after["objective_weight"]
        if type(weight) not in {int, float} or not math.isfinite(weight) or weight <= 0:
            raise ValueError("Schematic-note refinement objective weight must be positive and finite.")


def _validate_relation_pad_groups(relation, endpoint_nets):
    components = set(relation.get("components", []))
    pad_groups = relation.get("pad_groups")
    net_ids = relation.get("supporting_net_ids")
    if not isinstance(pad_groups, list) or len(pad_groups) != 2 or not isinstance(net_ids, list) or len(net_ids) != 1:
        raise ValueError("Exact Pad relation must bind two component groups on one Net.")
    if relation.get("shared_net_ids", net_ids) != net_ids:
        raise ValueError("Exact Pad relation carries inconsistent supporting Net identities.")
    grouped_components = set()
    for group in pad_groups:
        if not isinstance(group, list) or not group:
            raise ValueError("Exact Pad relation contains an empty physical Pad group.")
        for endpoint in group:
            if (not isinstance(endpoint, list) or len(endpoint) != 2
                    or endpoint[0] not in components
                    or endpoint_nets.get(tuple(endpoint)) != {net_ids[0]}):
                raise ValueError("Exact Pad relation references an endpoint outside its supporting Net.")
            grouped_components.add(endpoint[0])
    if grouped_components != components:
        raise ValueError("Exact Pad relation groups must cover both related components.")


def _validate_candidate_set(
    candidates: dict[str, Any],
    *,
    input_data: dict[str, Any],
    input_sha256: str,
    verification: dict[str, Any],
    verification_input_sha: str,
    verification_candidate_sha: str,
    label: str,
) -> None:
    if (candidates.get("problem_id") != input_data.get("problem_id")
            or candidates.get("source_sha256") != input_data.get("source", {}).get("sha256")
            or candidates.get("problem_input_sha256") != input_sha256):
        raise ValueError(f"{label} candidate result is not bound to its exact normalized input.")
    if verification.get("status") != "independent_verification_complete":
        raise ValueError(f"{label} independent verification is not complete.")
    if (verification.get("input_sha256") != verification_input_sha
            or verification.get("candidate_sha256") != verification_candidate_sha
            or verification.get("candidate_result_input_sha256") != input_sha256):
        raise ValueError(f"{label} verification is not bound to its exact input and candidate bytes.")
    rows = candidates.get("candidates")
    if not isinstance(rows, list) or len(rows) != candidates.get("candidate_count"):
        raise ValueError(f"{label} candidate inventory is incomplete.")
    candidate_ids = {
        row.get("candidate_id") for row in rows if isinstance(row, dict)
    }
    if len(candidate_ids) != len(rows) or any(not isinstance(value, str) or not value for value in candidate_ids):
        raise ValueError(f"{label} candidate IDs must be present and unique.")
    geometry_rows = verification.get("geometry")
    quality = verification.get("quality")
    quality_rows = quality.get("candidates") if isinstance(quality, dict) else None
    if not isinstance(geometry_rows, list) or not isinstance(quality_rows, list):
        raise ValueError(f"{label} verification lacks geometry or quality candidate rows.")
    geometry_ids = {
        row.get("candidate_id") for row in geometry_rows if isinstance(row, dict)
    }
    quality_ids = {
        row.get("candidate_id") for row in quality_rows if isinstance(row, dict)
    }
    if geometry_ids != candidate_ids or quality_ids != candidate_ids:
        raise ValueError(f"{label} verification candidate inventory differs from the optimizer result.")


def _candidates_by_seed(candidates: dict[str, Any], label: str) -> dict[int, dict[str, Any]]:
    result = {}
    for index, candidate in enumerate(candidates["candidates"]):
        if not isinstance(candidate, dict):
            raise ValueError(f"{label} candidate {index} is malformed.")
        seed = candidate.get("seed")
        if not isinstance(seed, int) or isinstance(seed, bool) or seed in result:
            raise ValueError(f"{label} candidate seeds must be unique integers.")
        result[seed] = candidate
    return result


def _compare_note_relations(baseline_metrics: Any, treatment_metrics: Any) -> list[dict[str, Any]]:
    if not isinstance(baseline_metrics, list) or not isinstance(treatment_metrics, list):
        raise ValueError("Independent evaluator returned malformed relation metrics.")
    baseline_by_id = {
        row.get("relation_id"): row for row in baseline_metrics if isinstance(row, dict)
    }
    treatment_by_id = {
        row.get("relation_id"): row for row in treatment_metrics if isinstance(row, dict)
    }
    output = []
    for relation_id in sorted(treatment_by_id):
        if not isinstance(relation_id, str) or not relation_id.startswith("placement-note:"):
            continue
        treated = treatment_by_id[relation_id]
        baseline = baseline_by_id.get(relation_id)
        if baseline is None:
            baseline = {
                "distance_mm": None,
                "maximum_distance_mm": treated.get("maximum_distance_mm"),
                "excess_distance_mm": None,
            }
        baseline_excess = baseline.get("excess_distance_mm")
        treatment_excess = treated.get("excess_distance_mm")
        output.append({
            "relation_id": relation_id,
            "baseline_distance_mm": baseline.get("distance_mm"),
            "treatment_distance_mm": treated.get("distance_mm"),
            "maximum_distance_mm": treated.get("maximum_distance_mm"),
            "objective_weight": treated.get("objective_weight", 1.0),
            "baseline_excess_distance_mm": baseline_excess,
            "treatment_excess_distance_mm": treatment_excess,
            "excess_distance_delta_mm": (
                treatment_excess - baseline_excess
                if isinstance(treatment_excess, (int, float))
                and isinstance(baseline_excess, (int, float))
                else None
            ),
            "pad_anchored": treated.get("pad_anchored"),
        })
    return output


def _require_same_component_inventory(baseline: dict[str, Any], treatment: dict[str, Any], seed: int) -> None:
    if baseline.get("component_count") != treatment.get("component_count"):
        raise ValueError(f"Candidate seed {seed} has inconsistent component counts.")


def _changed_pose_count(baseline: dict[str, Any], treatment: dict[str, Any]) -> int:
    baseline_poses = baseline.get("poses")
    treatment_poses = treatment.get("poses")
    if (not isinstance(baseline_poses, dict) or not isinstance(treatment_poses, dict)
            or set(baseline_poses) != set(treatment_poses)):
        raise ValueError("Paired candidates must contain complete matching pose inventories.")
    return sum(baseline_poses[item] != treatment_poses[item] for item in baseline_poses)


def _metrics(quality: dict[str, Any]) -> dict[str, float]:
    return {name: float(quality[name]) for name in _METRIC_NAMES}


def _unique_relation_index(rows: list[Any], label: str) -> dict[str, dict[str, Any]]:
    result = {}
    for index, relation in enumerate(rows):
        if not isinstance(relation, dict):
            raise ValueError(f"{label} relation {index} is malformed.")
        relation_id = relation.get("relation_id")
        if not isinstance(relation_id, str) or not relation_id or relation_id in result:
            raise ValueError(f"{label} relation IDs must be present and unique.")
        result[relation_id] = relation
    return result


def _read_json(path: Path, label: str) -> tuple[bytes, dict[str, Any]]:
    raw = path.read_bytes()
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f"{label} is not valid UTF-8 JSON: {path}") from error
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object.")
    return raw, value


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


if __name__ == "__main__":
    raise SystemExit(main())
