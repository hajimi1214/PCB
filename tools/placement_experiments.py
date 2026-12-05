"""Record provenance-bound placement experiments without learning from poses."""
from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile
from typing import Any, Mapping

from tools.placement_engine import ALGORITHM_ID, ENGINE_ID, ENGINE_VERSION, OptimizerConfig


REGISTRY_SCHEMA = "pcb-placement-experiment/1.1.0"
LEGACY_REGISTRY_SCHEMA = "pcb-placement-experiment/1.0.0"
SUPPORTED_REGISTRY_SCHEMAS = {LEGACY_REGISTRY_SCHEMA, REGISTRY_SCHEMA}
_HASH_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_EXPERIMENT_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{0,79}$")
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


def build_experiment_record(
    input_path: Path,
    candidate_path: Path,
    verification_path: Path,
    *,
    experiment_id: str,
    hypothesis: str,
    reference_evaluation_path: Path | None = None,
) -> dict[str, Any]:
    """Validate experiment evidence and return a pose-free case-scoped record."""
    if not _EXPERIMENT_ID_PATTERN.fullmatch(experiment_id):
        raise ValueError("Experiment ID must use lowercase letters, digits, dot, underscore, or hyphen.")
    if not isinstance(hypothesis, str) or not hypothesis.strip():
        raise ValueError("A non-empty experiment hypothesis is required.")

    input_bytes, input_data = _read_json(input_path, "placement input")
    candidate_bytes, candidate_data = _read_json(candidate_path, "candidate result")
    verification_bytes, verification_data = _read_json(verification_path, "independent verification")
    input_sha256 = _sha256(input_bytes)
    candidate_sha256 = _sha256(candidate_bytes)
    verification_sha256 = _sha256(verification_bytes)
    optimizer_values = _mapping(input_data.get("optimizer", {}), "input.optimizer")
    try:
        optimizer_config = OptimizerConfig(**optimizer_values)
    except (TypeError, ValueError) as error:
        raise ValueError(f"Experiment optimizer parameters are malformed: {error}") from error
    optimizer_config.validate()
    if hashlib.sha256(input_path.read_bytes()).hexdigest() != input_sha256:
        raise ValueError("Normalized placement input changed while experiment artifacts were loaded.")

    source = _mapping(input_data.get("source"), "input.source")
    source_sha256 = _require_hash(source.get("sha256"), "input.source.sha256")
    if candidate_data.get("problem_id") != input_data.get("problem_id"):
        raise ValueError("Candidate result problem identity does not match the normalized input.")
    if candidate_data.get("source_sha256") != source_sha256:
        raise ValueError("Candidate result source hash does not match the normalized input.")
    if candidate_data.get("problem_input_sha256") != input_sha256:
        raise ValueError("Candidate result is not bound to the supplied normalized input bytes.")

    optimizer_origin = verify_candidate_optimizer_origin(input_path, candidate_data)
    optimizer_origin_verified = optimizer_origin["verified"] is True

    _validate_verification_bindings(
        verification_data,
        input_sha256=input_sha256,
        candidate_sha256=candidate_sha256,
    )
    candidate_rows = _unique_rows(candidate_data.get("candidates"), "candidate result.candidates")
    geometry_rows = _unique_rows(verification_data.get("geometry"), "verification.geometry")
    quality = _mapping(verification_data.get("quality"), "verification.quality")
    quality_rows = _unique_rows(quality.get("candidates"), "verification.quality.candidates")
    expected_ids = set(candidate_rows)
    if expected_ids != set(geometry_rows) or expected_ids != set(quality_rows):
        raise ValueError("Optimizer and independent verification candidate inventories differ.")
    if candidate_data.get("candidate_count") != len(candidate_rows):
        raise ValueError("Candidate result count does not match its candidate inventory.")
    if quality.get("candidate_count") != len(quality_rows):
        raise ValueError("Independent quality count does not match its candidate inventory.")
    optimizer_feasible_count = sum(row.get("feasible") is True for row in candidate_rows.values())
    independent_feasible_count = sum(row.get("feasible") is True for row in quality_rows.values())
    if candidate_data.get("feasible_candidate_count") != optimizer_feasible_count:
        raise ValueError("Candidate result feasible count does not match its candidate inventory.")
    if quality.get("feasible_candidate_count") != independent_feasible_count:
        raise ValueError("Independent quality feasible count does not match its candidate inventory.")
    if verification_data.get("status") != "independent_verification_complete":
        raise ValueError("Independent verification is not marked complete.")
    input_components = input_data.get("components")
    if not isinstance(input_components, list) or not input_components:
        raise ValueError("Normalized input must contain a non-empty component inventory.")
    input_component_ids = {
        _mapping(component, f"input.components[{index}]").get("component_id")
        for index, component in enumerate(input_components)
    }
    if any(not isinstance(component_id, str) or not component_id for component_id in input_component_ids):
        raise ValueError("Normalized input contains an invalid component identity.")
    if len(input_component_ids) != len(input_components):
        raise ValueError("Normalized input contains duplicate component identities.")

    hard_rule_status = _mapping(verification_data.get("hard_rule_status"), "verification.hard_rule_status")
    input_constraints = _mapping(input_data.get("constraints"), "input.constraints")
    input_hard_rules = _mapping(input_data.get("hard_rules"), "input.hard_rules")
    input_connectivity = _mapping(input_data.get("connectivity"), "input.connectivity")
    unknown_constraints = input_constraints.get("unknown_hard_constraints", [])
    if not isinstance(unknown_constraints, list) or any(not isinstance(item, str) for item in unknown_constraints):
        raise ValueError("Input unknown_hard_constraints must be a list of strings.")
    unknown_count = hard_rule_status.get("unknown_hard_constraint_count")
    if not isinstance(unknown_count, int) or isinstance(unknown_count, bool) or unknown_count < 0:
        raise ValueError("Independent hard-rule status has an invalid unknown constraint count.")

    source_confirmed = (
        input_hard_rules.get("verified") is True
        and input_connectivity.get("verified") is True
        and hard_rule_status.get("verified") is True
        and not unknown_constraints
        and unknown_count == 0
    )
    if quality.get("status") != "candidate_set_compared":
        raise ValueError("Independent quality evaluation is not marked as a candidate-set comparison.")

    candidate_summaries = []
    failure_reasons = set()
    if not input_connectivity.get("verified"):
        failure_reasons.add("source_connectivity_not_verified")
    if not input_hard_rules.get("verified") or hard_rule_status.get("verified") is not True:
        failure_reasons.add("hard_rules_not_verified")
    failure_reasons.update(f"unknown_hard_constraint:{item}" for item in unknown_constraints)
    if unknown_count:
        failure_reasons.add("independent_verifier_reports_unknown_hard_constraints")

    for candidate_id in sorted(expected_ids):
        candidate = candidate_rows[candidate_id]
        geometry = geometry_rows[candidate_id]
        independent_quality = quality_rows[candidate_id]
        if candidate.get("candidate_id") != independent_quality.get("candidate_id"):
            raise ValueError("Independent quality row is bound to a different candidate.")
        if geometry.get("status") not in {"geometric_checks_pass", "geometric_checks_fail"}:
            raise ValueError(f"Candidate {candidate_id} has an invalid independent geometry status.")
        geometry_violation_count = geometry.get("independent_geometry_violation_count")
        if not isinstance(geometry_violation_count, int) or isinstance(geometry_violation_count, bool):
            raise ValueError(f"Candidate {candidate_id} has an invalid geometry violation count.")
        geometry_violation_rows = geometry.get("violations")
        if not isinstance(geometry_violation_rows, list) or len(geometry_violation_rows) != geometry_violation_count:
            raise ValueError(f"Candidate {candidate_id} geometry violations do not match their reported count.")
        if (geometry.get("status") == "geometric_checks_pass") != (geometry_violation_count == 0):
            raise ValueError(f"Candidate {candidate_id} geometry status contradicts its violation count.")
        candidate_codes = _violation_codes(candidate.get("violations"), "candidate violations")
        geometry_codes = _violation_codes(geometry.get("violations"), "independent geometry violations")
        poses = candidate.get("poses")
        if not isinstance(poses, dict) or set(poses) != input_component_ids:
            raise ValueError(f"Candidate {candidate_id} pose inventory differs from the normalized component inventory.")
        if geometry.get("component_count") != len(input_component_ids):
            raise ValueError(f"Candidate {candidate_id} geometry result has an incomplete component count.")
        if independent_quality.get("component_count") != len(input_component_ids):
            raise ValueError(f"Candidate {candidate_id} quality result has an incomplete component count.")
        hard_violation_count = candidate.get("hard_violation_count")
        if not isinstance(hard_violation_count, int) or isinstance(hard_violation_count, bool):
            raise ValueError(f"Candidate {candidate_id} has an invalid hard violation count.")
        if hard_violation_count:
            failure_reasons.update(f"candidate_hard_violation:{code}" for code in candidate_codes)
        if geometry_violation_count:
            failure_reasons.update(f"independent_geometry_violation:{code}" for code in geometry_codes)

        independently_feasible = (
            source_confirmed
            and optimizer_origin_verified
            and candidate.get("feasible") is True
            and hard_violation_count == 0
            and geometry.get("status") == "geometric_checks_pass"
            and geometry_violation_count == 0
            and independent_quality.get("feasible") is True
        )
        objectives = _numeric_metrics(candidate.get("objectives"), _METRIC_NAMES)
        independently_recomputed_metrics = _numeric_metrics(independent_quality, _METRIC_NAMES)
        seed = candidate.get("seed")
        iteration = candidate.get("iteration")
        if not isinstance(seed, int) or isinstance(seed, bool):
            raise ValueError(f"Candidate {candidate_id} has an invalid random seed.")
        if not isinstance(iteration, int) or isinstance(iteration, bool):
            raise ValueError(f"Candidate {candidate_id} has an invalid iteration count.")
        search_diagnostics = _search_diagnostics(candidate.get("search_diagnostics"), iteration)
        candidate_summaries.append({
            "candidate_id": candidate_id,
            "seed": seed,
            "iterations": iteration,
            "optimizer_feasible": candidate.get("feasible") is True,
            "optimizer_hard_violation_count": hard_violation_count,
            "optimizer_violation_codes": sorted(candidate_codes),
            "independent_geometry_status": geometry.get("status"),
            "independent_geometry_violation_count": geometry_violation_count,
            "independent_geometry_violation_codes": sorted(geometry_codes),
            "independent_quality_feasible": independent_quality.get("feasible") is True,
            "optimizer_origin_verified": optimizer_origin_verified,
            "optimizer_objectives": objectives,
            "independently_recomputed_metrics": independently_recomputed_metrics,
            "search_diagnostics": search_diagnostics,
            "schematic_note_relation_metrics": [
                {
                    key: relation_metric[key]
                    for key in (
                        "relation_id",
                        "distance_mm",
                        "maximum_distance_mm",
                        "excess_distance_mm",
                        "pad_anchored",
                    )
                }
                for relation_metric in independent_quality.get("soft_relation_metrics", [])
                if isinstance(relation_metric, dict)
                and str(relation_metric.get("relation_id", "")).startswith("placement-note:")
            ],
            "soft_guidance_status": (
                "eligible_for_case_scoped_review" if independently_feasible else "blocked"
            ),
        })

    eligible_candidate_count = sum(
        item["soft_guidance_status"] == "eligible_for_case_scoped_review"
        for item in candidate_summaries
    )
    verifier_feasible_count = hard_rule_status.get("feasible_candidate_count")
    expected_eligible_count = verifier_feasible_count if optimizer_origin_verified else 0
    if (not isinstance(verifier_feasible_count, int) or isinstance(verifier_feasible_count, bool)
            or expected_eligible_count != eligible_candidate_count):
        raise ValueError("Eligible candidate count differs from hard gates and optimizer-origin evidence.")
    if not optimizer_origin_verified:
        failure_reasons.add("optimizer_origin_not_verified")
    if eligible_candidate_count == 0:
        failure_reasons.add("no_candidate_passed_all_independent_hard_gates")

    reference_record = None
    if reference_evaluation_path is not None:
        reference_bytes, reference_data = _read_json(reference_evaluation_path, "reference evaluation")
        if reference_data.get("status") != "reference_routes_compared":
            raise ValueError("Reference evaluation status is not reference_routes_compared.")
        reference_sources = _mapping(reference_data.get("sources"), "reference evaluation.sources")
        if reference_sources.get("normalized_problem_sha256") != input_sha256:
            raise ValueError("Reference evaluation is bound to a different normalized input.")
        if reference_sources.get("candidate_result_sha256") != candidate_sha256:
            raise ValueError("Reference evaluation is bound to a different candidate result.")
        functional_analysis = _mapping(
            input_data.get("functional_analysis"), "input.functional_analysis"
        )
        registered_source_schematic_sha256 = _require_hash(
            functional_analysis.get("source_schematic_sha256"),
            "input.functional_analysis.source_schematic_sha256",
        )
        registered_source_board_sha256 = _require_hash(
            source.get("board_id"), "input.source.board_id"
        )
        for field, registered_sha256 in (
            ("reference_schematic_sha256", registered_source_schematic_sha256),
            ("reference_board_sha256", registered_source_board_sha256),
        ):
            actual_sha256 = _require_hash(
                reference_sources.get(field), f"reference evaluation.sources.{field}"
            )
            if actual_sha256 != registered_sha256:
                raise ValueError(
                    f"Reference evaluation {field} differs from the normalized input source registration."
                )
        if reference_sources.get("schematic_to_physical_pad_comparison") != "pass":
            raise ValueError("Reference evaluation schematic-to-physical-pad comparison did not pass.")
        reference_record = {
            "artifact_name": reference_evaluation_path.name,
            "sha256": _sha256(reference_bytes),
            "status": reference_data.get("status"),
            "scope": reference_data.get("scope"),
        }

    return {
        "schema_version": REGISTRY_SCHEMA,
        "experiment_id": experiment_id,
        "recorded_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "hypothesis": hypothesis.strip(),
        "problem_id": input_data.get("problem_id"),
        "source_sha256": source_sha256,
        "artifacts": {
            "normalized_input": {"name": input_path.name, "sha256": input_sha256},
            "candidate_result": {"name": candidate_path.name, "sha256": candidate_sha256},
            "independent_verification": {"name": verification_path.name, "sha256": verification_sha256},
            "reference_evaluation": reference_record,
        },
        "parameters": {
            "optimizer": _json_safe_scalars(asdict(optimizer_config)),
            "algorithm": candidate_data.get("algorithm"),
            "engine_version": candidate_data.get("engine_version"),
            "placement_policy": _json_safe_scalars(input_data.get("placement_policy", {})),
        },
        "optimizer_origin": optimizer_origin,
        "hard_gate": {
            "connectivity_verified": input_connectivity.get("verified") is True,
            "source_hard_rules_verified": input_hard_rules.get("verified") is True,
            "independent_hard_rules_verified": hard_rule_status.get("verified") is True,
            "unknown_hard_constraint_count": unknown_count,
            "independent_feasible_candidate_count": hard_rule_status.get("feasible_candidate_count"),
            "optimizer_origin_verified": optimizer_origin_verified,
            "eligible_candidate_count": eligible_candidate_count,
        },
        "candidate_summaries": candidate_summaries,
        "failure_reasons": sorted(failure_reasons),
        "learning_policy": {
            "disposition": (
                "case_scoped_review_ready"
                if eligible_candidate_count
                else "recorded_no_promotion"
            ),
            "cross_case_generalization": "not_supported_by_this_record",
            "hard_constraints_can_be_overridden": False,
            "pose_data_recorded": False,
        },
    }


def record_experiment(
    input_path: Path,
    candidate_path: Path,
    verification_path: Path,
    output_path: Path,
    *,
    experiment_id: str,
    hypothesis: str,
    reference_evaluation_path: Path | None = None,
) -> dict[str, Any]:
    """Create an immutable experiment record at a new path."""
    record = build_experiment_record(
        input_path,
        candidate_path,
        verification_path,
        experiment_id=experiment_id,
        hypothesis=hypothesis,
        reference_evaluation_path=reference_evaluation_path,
    )
    _write_new_file(output_path, json.dumps(record, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    return record


def list_experiments(directory: Path) -> list[dict[str, Any]]:
    """Return compact summaries for valid records in an experiment directory."""
    rows = []
    paths = set(directory.glob("*placement-experiment-*.json"))
    paths.update(directory.glob("*.experiment.json"))
    for path in sorted(paths):
        _, record = _read_json(path, "placement experiment record")
        schema_version = record.get("schema_version")
        if schema_version not in SUPPORTED_REGISTRY_SCHEMAS:
            continue
        hard_gate = _mapping(record.get("hard_gate"), "experiment.hard_gate")
        policy = _mapping(record.get("learning_policy"), "experiment.learning_policy")
        optimizer_origin = record.get("optimizer_origin")
        optimizer_origin_verified = _recheck_record_optimizer_origin(
            directory, record, optimizer_origin
        )
        recorded_eligible_count = hard_gate.get("eligible_candidate_count")
        rows.append({
            "experiment_id": record.get("experiment_id"),
            "recorded_at_utc": record.get("recorded_at_utc"),
            "disposition": (
                policy.get("disposition")
                if schema_version == REGISTRY_SCHEMA
                and optimizer_origin_verified
                else "recorded_no_promotion"
            ),
            "recorded_disposition": policy.get("disposition"),
            "optimizer_origin_verified": optimizer_origin_verified,
            "candidate_count": len(record.get("candidate_summaries", [])),
            "eligible_candidate_count": (
                recorded_eligible_count if schema_version == REGISTRY_SCHEMA
                and optimizer_origin_verified else 0
            ),
            "recorded_eligible_candidate_count": recorded_eligible_count,
            "path": path.as_posix(),
        })
    return rows


def verify_candidate_optimizer_origin(
    input_path: Path,
    candidate_data: Mapping[str, Any],
) -> dict[str, Any]:
    """Require an exact current-engine replay before candidates can be promoted."""
    metadata = {
        "engine_id": candidate_data.get("engine_id"),
        "engine_version": candidate_data.get("engine_version"),
        "algorithm": candidate_data.get("algorithm"),
    }
    if metadata != {
        "engine_id": ENGINE_ID,
        "engine_version": ENGINE_VERSION,
        "algorithm": ALGORITHM_ID,
    }:
        return {
            "status": "unverified_engine_version",
            "verified": False,
            **metadata,
        }

    try:
        from tools.placement_cli import run as generate_candidates

        replayed = generate_candidates(input_path)
    except Exception as error:
        return {
            "status": "replay_failed",
            "verified": False,
            **metadata,
            "error_type": type(error).__name__,
        }

    matched = dict(candidate_data) == replayed
    return {
        "status": "verified" if matched else "replay_mismatch",
        "verified": matched,
        **metadata,
    }


def _recheck_record_optimizer_origin(
    directory: Path,
    record: Mapping[str, Any],
    recorded_origin: Any,
) -> bool:
    if not isinstance(recorded_origin, dict) or recorded_origin.get("verified") is not True:
        return False
    try:
        artifacts = _mapping(record.get("artifacts"), "experiment.artifacts")
        input_reference = _mapping(artifacts.get("normalized_input"), "normalized input artifact")
        candidate_reference = _mapping(artifacts.get("candidate_result"), "candidate artifact")
        input_path = _named_child(directory, input_reference.get("name"), "normalized input")
        candidate_path = _named_child(directory, candidate_reference.get("name"), "candidate result")
        input_bytes, _ = _read_json(input_path, "placement input")
        candidate_bytes, candidate_data = _read_json(candidate_path, "candidate result")
        if (_sha256(input_bytes) != input_reference.get("sha256")
                or _sha256(candidate_bytes) != candidate_reference.get("sha256")):
            return False
        replayed_origin = verify_candidate_optimizer_origin(input_path, candidate_data)
        return replayed_origin == recorded_origin
    except (OSError, TypeError, ValueError):
        return False


def _named_child(directory: Path, name: Any, label: str) -> Path:
    if not isinstance(name, str) or not name or Path(name).name != name:
        raise ValueError(f"{label} artifact name must be a direct child filename.")
    path = Path(directory) / name
    if not path.is_file() or path.is_symlink():
        raise ValueError(f"{label} artifact is absent or linked.")
    return path


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    record_parser = subparsers.add_parser("record", help="Validate and record one experiment")
    record_parser.add_argument("--experiment-id", required=True)
    record_parser.add_argument("--hypothesis", required=True)
    record_parser.add_argument("--input", type=Path, required=True)
    record_parser.add_argument("--candidates", type=Path, required=True)
    record_parser.add_argument("--verification", type=Path, required=True)
    record_parser.add_argument("--reference-evaluation", type=Path)
    record_parser.add_argument("--output", type=Path, required=True)
    list_parser = subparsers.add_parser("list", help="List recorded experiment summaries")
    list_parser.add_argument("--directory", type=Path, required=True)
    arguments = parser.parse_args(argv)
    if arguments.command == "record":
        record = record_experiment(
            arguments.input,
            arguments.candidates,
            arguments.verification,
            arguments.output,
            experiment_id=arguments.experiment_id,
            hypothesis=arguments.hypothesis,
            reference_evaluation_path=arguments.reference_evaluation,
        )
        sys.stdout.write(json.dumps({
            "experiment_id": record["experiment_id"],
            "output": arguments.output.as_posix(),
            "disposition": record["learning_policy"]["disposition"],
            "candidate_count": len(record["candidate_summaries"]),
            "eligible_candidate_count": record["hard_gate"]["eligible_candidate_count"],
        }, ensure_ascii=False, indent=2) + "\n")
        return 0
    if arguments.command == "list":
        sys.stdout.write(json.dumps(list_experiments(arguments.directory), ensure_ascii=False, indent=2) + "\n")
        return 0
    raise ValueError(f"Unsupported command {arguments.command!r}.")


def _read_json(path: Path, label: str) -> tuple[bytes, dict[str, Any]]:
    raw = path.read_bytes()
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f"{label} is not valid UTF-8 JSON: {path}") from error
    return raw, _mapping(payload, label)


def _validate_verification_bindings(
    verification: Mapping[str, Any],
    *,
    input_sha256: str,
    candidate_sha256: str,
) -> None:
    if verification.get("input_sha256") != input_sha256:
        raise ValueError("Independent verification is bound to different normalized input bytes.")
    if verification.get("candidate_sha256") != candidate_sha256:
        raise ValueError("Independent verification is bound to different candidate result bytes.")
    if verification.get("candidate_result_input_sha256") != input_sha256:
        raise ValueError("Independent verification reports a mismatched candidate input hash.")


def _unique_rows(value: Any, label: str) -> dict[str, Mapping[str, Any]]:
    if not isinstance(value, list):
        raise ValueError(f"{label} must be a list.")
    rows = {}
    for index, item in enumerate(value):
        row = _mapping(item, f"{label}[{index}]")
        identifier = row.get("candidate_id")
        if not isinstance(identifier, str) or not identifier:
            raise ValueError(f"{label}[{index}] has no candidate ID.")
        if identifier in rows:
            raise ValueError(f"{label} contains duplicate candidate ID {identifier!r}.")
        rows[identifier] = row
    return rows


def _violation_codes(value: Any, label: str) -> set[str]:
    if not isinstance(value, list):
        raise ValueError(f"{label} must be a list.")
    codes = set()
    for index, item in enumerate(value):
        row = _mapping(item, f"{label}[{index}]")
        code = row.get("code")
        if not isinstance(code, str) or not code:
            raise ValueError(f"{label}[{index}] has no violation code.")
        codes.add(code)
    return codes


def _numeric_metrics(source: Any, names: tuple[str, ...]) -> dict[str, float]:
    row = _mapping(source, "candidate metrics")
    metrics = {}
    for name in names:
        if name not in row:
            continue
        value = row[name]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(f"Metric {name!r} must be a finite number.")
        metrics[name] = float(value)
    return metrics


def _search_diagnostics(value: Any, iteration_count: int) -> dict[str, int] | None:
    if value is None:
        return None
    diagnostics = _mapping(value, "candidate.search_diagnostics")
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
        raise ValueError("Candidate search diagnostics must contain supported counters.")
    coordinated_names_present = set(coordinated_names) & set(diagnostics)
    if coordinated_names_present and coordinated_names_present != set(coordinated_names):
        raise ValueError("Candidate search diagnostics must contain the complete coordinated-move counter set.")
    normalized = dict(diagnostics)
    normalized.setdefault(relation_reject_name, 0)
    normalized.update({name: 0 for name in coordinated_names if name not in normalized})
    if any(not isinstance(normalized[name], int) or isinstance(normalized[name], bool)
           or normalized[name] < 0 for name in normalized):
        raise ValueError("Candidate search diagnostic counters must be non-negative integers.")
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
        raise ValueError("Candidate search diagnostic counters are internally inconsistent.")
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
        raise ValueError("Candidate coordinated-move diagnostic counters are internally inconsistent.")
    return {name: normalized[name] for name in (*prior_names, relation_reject_name, *coordinated_names)}


def _json_safe_scalars(value: Any) -> dict[str, Any]:
    row = _mapping(value, "experiment parameters")
    safe = {}
    for key, item in row.items():
        if not isinstance(key, str):
            raise ValueError("Experiment parameter names must be strings.")
        if isinstance(item, (str, bool, int)) or item is None:
            safe[key] = item
        elif isinstance(item, float) and math.isfinite(item):
            safe[key] = item
        else:
            raise ValueError(f"Experiment parameter {key!r} must be a finite JSON scalar.")
    return safe


def _mapping(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object.")
    return value


def _require_hash(value: Any, label: str) -> str:
    if not isinstance(value, str) or not _HASH_PATTERN.fullmatch(value):
        raise ValueError(f"{label} must be a lowercase SHA-256 digest.")
    return value


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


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


if __name__ == "__main__":
    raise SystemExit(main())
