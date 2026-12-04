"""Read-only, hash-bound hard-gate preflight for placement experiment artifacts."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from typing import Any

from tools.placement_cli import read_problem
from tools.placement_experiments import (
    LEGACY_REGISTRY_SCHEMA,
    REGISTRY_SCHEMA,
    verify_candidate_optimizer_origin,
)
from tools.placement_verification import verify_candidate_set


_EXPERIMENT_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,79}$")
_CANDIDATE_ID = re.compile(r"^[0-9a-f]{20}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_ARTIFACT_LIMITS = {
    "pipeline": 256 * 1024,
    "claim": 64 * 1024,
    "experiment": 2 * 1024 * 1024,
    "normalized_input": 16 * 1024 * 1024,
    "candidate_result": 32 * 1024 * 1024,
    "independent_verification": 32 * 1024 * 1024,
    "source_provenance": 2 * 1024 * 1024,
    "reference_evaluation": 32 * 1024 * 1024,
}


class PlacementPreflightError(ValueError):
    """A placement evidence bundle is incomplete, stale, or internally inconsistent."""


def inspect_placement_candidate_preflight(
    root: Path,
    experiment_id: str,
    candidate_id: str,
) -> dict[str, Any]:
    """Re-read immutable experiment artifacts and summarize one candidate's gates.

    This function never calls EDA and never returns poses or operations. Its hashes
    bind the artifacts to one another, but do not authenticate source evidence
    claims or prove the target board's library mapping and coordinate frame.
    """
    if not isinstance(experiment_id, str) or not _EXPERIMENT_ID.fullmatch(experiment_id):
        raise PlacementPreflightError("Experiment ID has an invalid format.")
    if not isinstance(candidate_id, str) or not _CANDIDATE_ID.fullmatch(candidate_id):
        raise PlacementPreflightError("Candidate ID has an invalid format.")

    root = Path(root).resolve()
    analysis_dir = root / "local" / "board-challenges" / "analysis"
    _require_unlinked_directory(root, analysis_dir)

    pipeline_name = f"{experiment_id}.pipeline.json"
    claim_name = f"{experiment_id}.pipeline-claim.json"
    experiment_name = f"{experiment_id}.experiment.json"
    pipeline = _read_json_artifact(analysis_dir, pipeline_name, "pipeline")
    pipeline_data = pipeline["data"]
    if (pipeline_data.get("status") != "pipeline_complete"
            or pipeline_data.get("experiment_id") != experiment_id):
        raise PlacementPreflightError("A completed pipeline receipt for this experiment is required.")

    pipeline_artifacts = _mapping(pipeline_data.get("artifacts"), "pipeline.artifacts")
    claim = _read_referenced_artifact(
        analysis_dir, pipeline_artifacts.get("claim"), claim_name, "claim"
    )
    claim_data = claim["data"]
    if (claim_data.get("status") != "pipeline_run_claimed"
            or claim_data.get("experiment_id") != experiment_id):
        raise PlacementPreflightError("Pipeline claim identity or status is invalid.")

    experiment = _read_referenced_artifact(
        analysis_dir, pipeline_artifacts.get("experiment"), experiment_name, "experiment"
    )
    experiment_schema = experiment["data"].get("schema_version")
    experiment_data = experiment["data"]
    if (experiment_data.get("experiment_id") != experiment_id
            or experiment_schema not in {LEGACY_REGISTRY_SCHEMA, REGISTRY_SCHEMA}):
        raise PlacementPreflightError("Experiment record identity or schema is invalid.")

    experiment_artifacts = _mapping(experiment_data.get("artifacts"), "experiment.artifacts")
    normalized_input = _read_referenced_artifact(
        analysis_dir, experiment_artifacts.get("normalized_input"), None, "normalized_input"
    )
    candidate_result = _read_referenced_artifact(
        analysis_dir, experiment_artifacts.get("candidate_result"), None, "candidate_result"
    )
    verification = _read_referenced_artifact(
        analysis_dir, experiment_artifacts.get("independent_verification"), None,
        "independent_verification",
    )
    source_provenance_reference = pipeline_artifacts.get("source_provenance")
    source_provenance_artifact = None
    if source_provenance_reference is not None:
        source_provenance_artifact = _read_referenced_artifact(
            analysis_dir,
            source_provenance_reference,
            f"{experiment_id}.source-provenance.json",
            "source_provenance",
        )
    reference = None
    reference_reference = experiment_artifacts.get("reference_evaluation")
    if reference_reference is not None:
        reference = _read_referenced_artifact(
            analysis_dir, reference_reference, None, "reference_evaluation"
        )
        pipeline_reference = _mapping(
            pipeline_artifacts.get("reference_evaluation"), "pipeline.artifacts.reference_evaluation"
        )
        if (pipeline_reference.get("name") != reference["path"].name
                or pipeline_reference.get("sha256") != reference["sha256"]):
            raise PlacementPreflightError("Pipeline and experiment reference-evaluation bindings differ.")

    for pipeline_key, experiment_key, loaded in (
        ("input", "normalized_input", normalized_input),
        ("candidates", "candidate_result", candidate_result),
        ("verification", "independent_verification", verification),
    ):
        pipeline_artifact = _mapping(pipeline_artifacts.get(pipeline_key), f"pipeline.artifacts.{pipeline_key}")
        experiment_artifact = _mapping(experiment_artifacts.get(experiment_key), f"experiment.artifacts.{experiment_key}")
        if (pipeline_artifact.get("name") != experiment_artifact.get("name")
                or pipeline_artifact.get("sha256") != loaded["sha256"]
                or experiment_artifact.get("sha256") != loaded["sha256"]):
            raise PlacementPreflightError(f"Pipeline and experiment {pipeline_key} bindings differ.")

    if (pipeline_data.get("input_sha256") != normalized_input["sha256"]
            or claim_data.get("input_sha256") != normalized_input["sha256"]
            or experiment_data.get("problem_id") != pipeline_data.get("problem_id")
            or experiment_data.get("source_sha256") != pipeline_data.get("source_sha256")):
        raise PlacementPreflightError("Pipeline, claim, experiment, and input identities do not agree.")

    problem, optimizer_config = read_problem(normalized_input["path"])
    optimizer_config.validate()
    problem.validate(exploratory=optimizer_config.exploratory_only)
    if (pipeline_data.get("problem_id") != problem.problem_id
            or pipeline_data.get("source_sha256") != problem.source_sha256
            or experiment_data.get("problem_id") != problem.problem_id
            or experiment_data.get("source_sha256") != problem.source_sha256):
        raise PlacementPreflightError("Pipeline problem/source identity differs from the normalized input.")

    from tools.placement_provenance import (
        PlacementProvenanceError,
        is_rp2040_challenge_input,
        verify_rp2040_challenge_provenance,
    )

    rp2040_source_claimed = is_rp2040_challenge_input(normalized_input["data"])
    if source_provenance_artifact is not None and not rp2040_source_claimed:
        raise PlacementPreflightError("A source-provenance receipt is attached to a non-RP2040 input.")
    if pipeline_data.get("source_evidence_authenticated") is True and source_provenance_artifact is None:
        raise PlacementPreflightError("Pipeline claims authenticated source facts but has no provenance artifact.")

    source_provenance_result = None
    source_provenance_error_sha256 = None
    source_provenance_digest = None
    if rp2040_source_claimed:
        try:
            source_provenance_result = verify_rp2040_challenge_provenance(normalized_input["data"])
        except PlacementProvenanceError as error:
            if source_provenance_artifact is not None or pipeline_data.get("source_evidence_authenticated") is True:
                raise PlacementPreflightError("Registered RP2040 source-provenance recheck failed.") from error
            source_provenance_error_sha256 = hashlib.sha256(
                str(error).encode("utf-8", errors="replace")
            ).hexdigest()

    if source_provenance_result is not None:
        canonical_source_result = json.dumps(
            source_provenance_result,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
        source_provenance_digest = hashlib.sha256(canonical_source_result).hexdigest()
        expected_source_receipt = {
            "schema_version": "pcb-placement-source-provenance-receipt/1.0.0",
            "input_sha256": normalized_input["sha256"],
            "source_provenance_sha256": source_provenance_digest,
            "source_provenance": source_provenance_result,
        }
        if source_provenance_artifact is not None:
            if source_provenance_artifact["data"] != expected_source_receipt:
                raise PlacementPreflightError(
                    "Stored source-provenance receipt differs from deterministic source re-authentication."
                )
        if (pipeline_data.get("source_evidence_authenticated") is False
                or pipeline_data.get("source_provenance_status") not in {
                    None, "source_provenance_verified",
                }):
            raise PlacementPreflightError("Pipeline source-provenance summary contradicts the authenticated receipt.")
    elif pipeline_data.get("source_provenance_status") == "source_provenance_verified":
        raise PlacementPreflightError("Pipeline claims verified source provenance without a successful recheck.")
    candidate_data = candidate_result["data"]
    verification_data = verification["data"]
    if (candidate_data.get("status") not in {"candidates_generated", "exploratory_candidates_generated"}
            or candidate_data.get("problem_id") != problem.problem_id
            or candidate_data.get("source_sha256") != problem.source_sha256
            or candidate_data.get("problem_input_sha256") != normalized_input["sha256"]):
        raise PlacementPreflightError("Candidate result is not bound to the normalized problem.")
    if verification_data.get("status") != "independent_verification_complete":
        raise PlacementPreflightError("A complete independent verification receipt is required.")

    optimizer_origin = verify_candidate_optimizer_origin(
        normalized_input["path"], candidate_data
    )
    optimizer_origin_verified = optimizer_origin["verified"] is True
    if experiment_schema == REGISTRY_SCHEMA:
        recorded_origin = _mapping(
            experiment_data.get("optimizer_origin"), "experiment.optimizer_origin"
        )
        if recorded_origin != optimizer_origin:
            raise PlacementPreflightError(
                "Stored optimizer-origin evidence differs from deterministic replay."
            )

    candidate_rows = candidate_data.get("candidates")
    if not isinstance(candidate_rows, list) or not candidate_rows:
        raise PlacementPreflightError("Candidate result has no candidate inventory.")
    candidates_by_id = {}
    for row in candidate_rows:
        if not isinstance(row, dict):
            raise PlacementPreflightError("Candidate result contains a malformed candidate.")
        identifier = row.get("candidate_id")
        if not isinstance(identifier, str) or not _CANDIDATE_ID.fullmatch(identifier) or identifier in candidates_by_id:
            raise PlacementPreflightError("Candidate result IDs are missing, malformed, or duplicated.")
        candidates_by_id[identifier] = row
    if candidate_id not in candidates_by_id:
        raise PlacementPreflightError("The selected candidate ID is absent from this experiment.")
    if candidate_data.get("candidate_count") != len(candidate_rows):
        raise PlacementPreflightError("Candidate result count differs from its inventory.")

    recomputed_verification = verify_candidate_set(
        normalized_input["path"], candidate_result["path"]
    )
    _require_same_verification(verification_data, recomputed_verification)
    gate = recomputed_verification["hard_rule_status"]
    unknown_count = gate["unknown_hard_constraint_count"]
    hard_feasible_count = gate["feasible_candidate_count"]
    connectivity_verified = problem.connectivity_verified
    source_hard_rules_verified = problem.hard_rules_verified
    geometry_by_id = {row["candidate_id"]: row for row in recomputed_verification["geometry"]}
    quality_by_id = {row["candidate_id"]: row for row in recomputed_verification["quality"]["candidates"]}
    selected = candidates_by_id[candidate_id]
    geometry = geometry_by_id[candidate_id]
    quality = quality_by_id[candidate_id]

    _validate_experiment_gate_summary(
        experiment_data,
        pipeline_data,
        candidates_by_id,
        geometry_by_id,
        quality_by_id,
        connectivity_verified=problem.connectivity_verified,
        source_hard_rules_verified=problem.hard_rules_verified,
        independent_hard_rules_verified=gate["verified"],
        unknown_hard_constraint_count=unknown_count,
        hard_feasible_candidate_count=hard_feasible_count,
        optimizer_origin_verified=optimizer_origin_verified,
        experiment_schema=experiment_schema,
    )

    blockers = []
    if not connectivity_verified:
        blockers.append("connectivity_not_verified")
    if not source_hard_rules_verified:
        blockers.append("source_hard_rules_not_verified")
    if unknown_count:
        blockers.append("unknown_hard_constraints")
    if hard_feasible_count == 0:
        blockers.append("no_globally_hard_feasible_candidate")
    if not optimizer_origin_verified:
        blockers.append("optimizer_origin_not_verified")
    if selected.get("feasible") is not True or selected.get("hard_violation_count") != 0:
        blockers.append("selected_candidate_has_optimizer_hard_violations")
    if (geometry.get("status") != "geometric_checks_pass"
            or geometry.get("independent_geometry_violation_count") != 0):
        blockers.append("selected_candidate_geometry_not_passed")
    if quality.get("feasible") is not True:
        blockers.append("selected_candidate_independent_quality_not_feasible")

    hard_gates_passed = not blockers
    if hard_gates_passed:
        if source_provenance_result is None:
            blockers.append("source_evidence_not_authenticated_by_this_preflight")
        blockers.append("native_target_library_crosswalk_and_coordinate_frame_not_verified")

    return {
        "status": "modeled_hard_gates_passed" if hard_gates_passed else "blocked",
        "experiment_id": experiment_id,
        "candidate_id": candidate_id,
        "input_sha256": normalized_input["sha256"],
        "candidate_sha256": candidate_result["sha256"],
        "verification_sha256": verification["sha256"],
        "experiment_sha256": experiment["sha256"],
        "candidate_count": len(candidate_rows),
        "globally_hard_feasible_candidate_count": hard_feasible_count,
        "optimizer_origin_verified": optimizer_origin_verified,
        "selected_candidate_feasible": hard_gates_passed,
        "connectivity_verified_in_input": connectivity_verified,
        "hard_rules_verified_in_input": source_hard_rules_verified,
        "unknown_hard_constraint_count": unknown_count,
        "independent_geometry_status": geometry["status"],
        "independent_geometry_violation_count": geometry["independent_geometry_violation_count"],
        "source_evidence_authenticated": source_provenance_result is not None,
        "source_provenance_status": (
            source_provenance_result["status"]
            if source_provenance_result is not None
            else "source_provenance_rejected" if source_provenance_error_sha256
            else "not_authenticated"
        ),
        "source_provenance_sha256": (
            source_provenance_digest
        ),
        "source_provenance_error_sha256": source_provenance_error_sha256,
        "eda_preconditions_complete": False,
        "eda_called": False,
        "pose_data_returned": False,
        "blockers": blockers,
        "limitation": (
            "This read-only preflight rechecks hash-bound offline artifacts and modeled hard gates only. "
            "For the registered RP2040 challenge it re-authenticates the exact public source artifacts and derived fields. "
            "This does not verify global design-rule signoff or the native EDA target/crosswalk/frame, "
            "prepare a write plan, or call EDA."
        ),
    }


def _require_unlinked_directory(root: Path, directory: Path) -> None:
    if not directory.is_dir() or directory.is_symlink() or _is_junction(directory):
        raise PlacementPreflightError("The ignored placement analysis directory is unavailable or linked.")
    resolved = directory.resolve()
    if resolved != directory or not resolved.is_relative_to(root):
        raise PlacementPreflightError("Placement analysis directory resolves outside the repository.")


def _read_json_artifact(directory: Path, name: str, label: str) -> dict[str, Any]:
    path = _direct_child(directory, name, label)
    limit = _ARTIFACT_LIMITS[label]
    if path.stat().st_size > limit:
        raise PlacementPreflightError(f"{label} artifact exceeds its {limit}-byte limit.")
    raw = path.read_bytes()
    if path.stat().st_size != len(raw) or len(raw) > limit:
        raise PlacementPreflightError(f"{label} artifact changed or exceeded its byte limit while being read.")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PlacementPreflightError(f"{label} artifact is not valid UTF-8 JSON.") from exc
    if not isinstance(data, dict):
        raise PlacementPreflightError(f"{label} artifact must contain a JSON object.")
    if _direct_child(directory, name, label) != path:
        raise PlacementPreflightError(f"{label} artifact path changed while being read.")
    return {"path": path, "data": data, "sha256": hashlib.sha256(raw).hexdigest()}


def _read_referenced_artifact(
    directory: Path,
    reference: Any,
    expected_name: str | None,
    label: str,
) -> dict[str, Any]:
    row = _mapping(reference, f"artifact reference {label}")
    name = row.get("name")
    sha256 = row.get("sha256")
    if (not isinstance(name, str) or not name or not _SHA256.fullmatch(sha256 or "")
            or (expected_name is not None and name != expected_name)):
        raise PlacementPreflightError(f"{label} artifact reference has an invalid name or SHA-256.")
    loaded = _read_json_artifact(directory, name, label)
    if loaded["sha256"] != sha256:
        raise PlacementPreflightError(f"{label} artifact bytes do not match their recorded SHA-256.")
    return loaded


def _direct_child(directory: Path, name: str, label: str) -> Path:
    if (not isinstance(name, str) or not name or Path(name).name != name
            or "/" in name or "\\" in name or ":" in name or name in {".", ".."}):
        raise PlacementPreflightError(f"{label} artifact must be a direct child of the analysis directory.")
    path = directory / name
    if path.is_symlink() or _is_junction(path) or not path.is_file():
        raise PlacementPreflightError(f"{label} artifact is absent, linked, or not a regular file.")
    resolved = path.resolve()
    if resolved.parent != directory.resolve() or resolved != path:
        raise PlacementPreflightError(f"{label} artifact resolves outside the analysis directory.")
    return path


def _require_same_verification(actual: dict[str, Any], expected: dict[str, Any]) -> None:
    actual_without_time = dict(actual)
    expected_without_time = dict(expected)
    actual_without_time.pop("recorded_at_utc", None)
    expected_without_time.pop("recorded_at_utc", None)
    for field in ("input_path", "candidate_path"):
        actual_path = actual_without_time.get(field)
        expected_path = expected_without_time.get(field)
        if (not isinstance(actual_path, str) or not isinstance(expected_path, str)
                or Path(actual_path).name != Path(expected_path).name):
            raise PlacementPreflightError(
                f"Stored independent-verification {field} differs from the bound artifact name."
            )
        actual_without_time[field] = Path(actual_path).name
        expected_without_time[field] = Path(expected_path).name
    if actual_without_time != expected_without_time:
        raise PlacementPreflightError("Stored independent-verification receipt differs from a fresh recomputation.")


def _validate_experiment_gate_summary(
    experiment: dict[str, Any],
    pipeline: dict[str, Any],
    candidates: dict[str, dict[str, Any]],
    geometry: dict[str, dict[str, Any]],
    quality: dict[str, dict[str, Any]],
    *,
    connectivity_verified: bool,
    source_hard_rules_verified: bool,
    independent_hard_rules_verified: bool,
    unknown_hard_constraint_count: int,
    hard_feasible_candidate_count: int,
    optimizer_origin_verified: bool,
    experiment_schema: str,
) -> None:
    hard_gate = _mapping(experiment.get("hard_gate"), "experiment.hard_gate")
    expected_gate = {
        "connectivity_verified": connectivity_verified,
        "source_hard_rules_verified": source_hard_rules_verified,
        "independent_hard_rules_verified": independent_hard_rules_verified,
        "unknown_hard_constraint_count": unknown_hard_constraint_count,
        "independent_feasible_candidate_count": hard_feasible_candidate_count,
    }
    if experiment_schema == REGISTRY_SCHEMA:
        expected_gate["optimizer_origin_verified"] = optimizer_origin_verified
        expected_gate["eligible_candidate_count"] = (
            hard_feasible_candidate_count if optimizer_origin_verified else 0
        )
    else:
        # Keep pre-1.1 records inspectable, but the caller's origin replay gate
        # still blocks promotion when their optimizer provenance is unavailable.
        expected_gate["eligible_candidate_count"] = hard_feasible_candidate_count
    if hard_gate != expected_gate:
        raise PlacementPreflightError("Stored experiment hard-gate summary differs from recomputed evidence.")

    summaries = experiment.get("candidate_summaries")
    if not isinstance(summaries, list) or len(summaries) != len(candidates):
        raise PlacementPreflightError("Experiment candidate summary inventory is incomplete.")
    summary_by_id = {}
    for summary in summaries:
        if not isinstance(summary, dict):
            raise PlacementPreflightError("Experiment candidate summaries contain a malformed row.")
        identifier = summary.get("candidate_id")
        if not isinstance(identifier, str) or identifier in summary_by_id:
            raise PlacementPreflightError("Experiment candidate summary IDs are missing or duplicated.")
        summary_by_id[identifier] = summary
    if set(summary_by_id) != set(candidates):
        raise PlacementPreflightError("Experiment candidate summary IDs differ from the candidate result.")

    for identifier, candidate in candidates.items():
        summary = summary_by_id[identifier]
        geometry_row = geometry[identifier]
        quality_row = quality[identifier]
        if (summary.get("optimizer_feasible") is not (candidate.get("feasible") is True)
                or summary.get("optimizer_hard_violation_count") != candidate.get("hard_violation_count")
                or summary.get("independent_geometry_status") != geometry_row.get("status")
                or summary.get("independent_geometry_violation_count") != geometry_row.get("independent_geometry_violation_count")
                or summary.get("independent_quality_feasible") is not (quality_row.get("feasible") is True)):
            raise PlacementPreflightError(f"Experiment candidate summary differs from recomputed candidate {identifier}.")
        if experiment_schema == REGISTRY_SCHEMA and summary.get(
            "optimizer_origin_verified"
        ) is not optimizer_origin_verified:
            raise PlacementPreflightError(
                f"Experiment candidate {identifier} optimizer-origin status differs from replay."
            )

    learning_policy = _mapping(experiment.get("learning_policy"), "experiment.learning_policy")
    expected_disposition = (
        "case_scoped_review_ready"
        if hard_feasible_candidate_count and (
            experiment_schema == LEGACY_REGISTRY_SCHEMA or optimizer_origin_verified
        )
        else "recorded_no_promotion"
    )
    if learning_policy.get("disposition") != expected_disposition:
        raise PlacementPreflightError("Experiment learning disposition contradicts the recomputed hard gates.")
    expected_pipeline_feasible_count = (
        hard_feasible_candidate_count
        if experiment_schema == LEGACY_REGISTRY_SCHEMA or optimizer_origin_verified
        else 0
    )
    if (pipeline.get("candidate_count") != len(candidates)
            or pipeline.get("hard_feasible_candidate_count") != expected_pipeline_feasible_count
            or pipeline.get("learning_disposition") != expected_disposition):
        raise PlacementPreflightError("Pipeline summary differs from recomputed candidate and hard-gate counts.")


def _mapping(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise PlacementPreflightError(f"{label} must be an object.")
    return value


def _is_junction(path: Path) -> bool:
    return bool(getattr(path, "is_junction", lambda: False)())
