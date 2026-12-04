"""Run placement generation, independent verification, and case-scoped recording."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

from tools.placement_cli import _write_new_file, run as generate_candidates
from tools.placement_experiments import record_experiment
from tools.placement_verification import verify_candidate_set


PIPELINE_SCHEMA = "pcb-placement-pipeline/1.0.0"
_EXPERIMENT_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{0,79}$")


def run_pipeline(
    input_path: Path,
    output_directory: Path,
    *,
    experiment_id: str,
    hypothesis: str,
    reference_evaluation_path: Path | None = None,
    expected_input_sha256: str | None = None,
) -> dict[str, Any]:
    """Run all offline placement evidence stages and preserve any stage failure."""
    if not _EXPERIMENT_ID_PATTERN.fullmatch(experiment_id):
        raise ValueError("Experiment ID must use lowercase letters, digits, dot, underscore, or hyphen.")
    if not isinstance(hypothesis, str) or not hypothesis.strip():
        raise ValueError("A non-empty experiment hypothesis is required.")
    if not output_directory.is_dir():
        raise ValueError("Output directory must already exist.")

    artifact_paths = {
        "candidates": output_directory / f"{experiment_id}.candidates.json",
        "verification": output_directory / f"{experiment_id}.verification.json",
        "experiment": output_directory / f"{experiment_id}.experiment.json",
        "pipeline": output_directory / f"{experiment_id}.pipeline.json",
        "source_provenance": output_directory / f"{experiment_id}.source-provenance.json",
        "failure": output_directory / f"{experiment_id}.pipeline-failure.json",
        "claim": output_directory / f"{experiment_id}.pipeline-claim.json",
    }
    existing_paths = [path.name for path in artifact_paths.values() if path.exists()]
    if existing_paths:
        raise FileExistsError(f"Pipeline output already exists: {', '.join(existing_paths)}.")

    input_sha256 = _hash_file(input_path)
    if expected_input_sha256 is not None:
        if not re.fullmatch(r"[0-9a-f]{64}", expected_input_sha256):
            raise ValueError("Expected input SHA-256 must be 64 lowercase hexadecimal characters.")
        if input_sha256 != expected_input_sha256:
            raise ValueError("Normalized placement input does not match the requested SHA-256.")
    started_at = _now()
    _claim_pipeline_run(artifact_paths["claim"], experiment_id, started_at, input_sha256)
    stage = "output_reservation"
    written_artifacts: dict[str, Path] = {
        "claim": artifact_paths["claim"],
        "input": input_path,
    }
    source_provenance = None

    try:
        existing_paths = [
            path.name for label, path in artifact_paths.items()
            if label != "claim" and path.exists()
        ]
        if existing_paths:
            raise FileExistsError(f"Pipeline output already exists: {', '.join(existing_paths)}.")

        stage = "source_provenance"
        source_provenance = _verify_registered_source_provenance(input_path, input_sha256)
        if source_provenance is not None:
            _require_unchanged_input(input_path, input_sha256)
            provenance_path = artifact_paths["source_provenance"]
            _write_json_new(provenance_path, source_provenance)
            written_artifacts["source_provenance"] = provenance_path

        stage = "candidate_generation"
        candidate_result = generate_candidates(input_path)
        _require_unchanged_input(input_path, input_sha256)
        candidate_path = artifact_paths["candidates"]
        _write_json_new(candidate_path, candidate_result)
        written_artifacts["candidates"] = candidate_path

        stage = "independent_verification"
        verification_result = verify_candidate_set(input_path, candidate_path)
        _require_unchanged_input(input_path, input_sha256)
        verification_path = artifact_paths["verification"]
        _write_json_new(verification_path, verification_result)
        written_artifacts["verification"] = verification_path

        stage = "experience_recording"
        _require_unchanged_input(input_path, input_sha256)
        experiment_path = artifact_paths["experiment"]
        experiment_record = record_experiment(
            input_path,
            candidate_path,
            verification_path,
            experiment_path,
            experiment_id=experiment_id,
            hypothesis=hypothesis,
            reference_evaluation_path=reference_evaluation_path,
        )
        written_artifacts["experiment"] = experiment_path
        _require_unchanged_input(input_path, input_sha256)
        experiment_input_sha256 = experiment_record["artifacts"]["normalized_input"]["sha256"]
        if experiment_input_sha256 != input_sha256:
            raise ValueError("Experiment record input hash differs from the claimed pipeline input.")

        stage = "pipeline_receipt"
        _require_unchanged_input(input_path, input_sha256)
        pipeline_record = {
            "schema_version": PIPELINE_SCHEMA,
            "status": "pipeline_complete",
            "experiment_id": experiment_id,
            "hypothesis": hypothesis.strip(),
            "started_at_utc": started_at,
            "completed_at_utc": _now(),
            "problem_id": experiment_record["problem_id"],
            "source_sha256": experiment_record["source_sha256"],
            "input_sha256": input_sha256,
            "candidate_count": len(experiment_record["candidate_summaries"]),
            "hard_feasible_candidate_count": experiment_record["hard_gate"]["eligible_candidate_count"],
            "learning_disposition": experiment_record["learning_policy"]["disposition"],
            "input_provenance": (
                "registered_rp2040_source_facts_verified"
                if source_provenance is not None
                else "file_sha256_only"
            ),
            "source_evidence_authenticated": source_provenance is not None,
            "source_provenance_status": (
                source_provenance["source_provenance"]["status"]
                if source_provenance is not None else "not_authenticated"
            ),
            "source_hard_rules_verified": (
                source_provenance["source_provenance"]["source_hard_rules_verified"]
                if source_provenance is not None else experiment_record["hard_gate"]["source_hard_rules_verified"]
            ),
            "artifacts": _artifact_digests(written_artifacts),
        }
        _write_json_new(artifact_paths["pipeline"], pipeline_record)
        return pipeline_record
    except Exception as error:
        failure_record = {
            "schema_version": PIPELINE_SCHEMA,
            "status": "pipeline_failed",
            "experiment_id": experiment_id,
            "hypothesis": hypothesis.strip(),
            "started_at_utc": started_at,
            "failed_at_utc": _now(),
            "failed_stage": stage,
            "error_type": type(error).__name__,
            "error_message_sha256": hashlib.sha256(str(error).encode("utf-8", errors="replace")).hexdigest(),
            "input_sha256": input_sha256,
            "input_sha256_at_failure": _hash_file(input_path),
            "artifacts": _artifact_digests(written_artifacts),
            "learning_disposition": "recorded_no_promotion",
        }
        _write_json_new(artifact_paths["failure"], failure_record)
        return failure_record


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="Evidence-bound normalized placement problem JSON")
    parser.add_argument("output_directory", type=Path, help="Existing directory for immutable pipeline artifacts")
    parser.add_argument("--experiment-id", required=True)
    parser.add_argument("--hypothesis", required=True)
    parser.add_argument("--reference-evaluation", type=Path)
    arguments = parser.parse_args(argv)

    try:
        result = run_pipeline(
            arguments.input,
            arguments.output_directory,
            experiment_id=arguments.experiment_id,
            hypothesis=arguments.hypothesis,
            reference_evaluation_path=arguments.reference_evaluation,
        )
    except (FileExistsError, ValueError) as error:
        sys.stderr.write(f"placement pipeline refused: {type(error).__name__}\n")
        return 2

    sys.stdout.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    return 0 if result["status"] == "pipeline_complete" else 1


def _hash_file(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _verify_registered_source_provenance(input_path: Path, input_sha256: str) -> dict[str, Any] | None:
    try:
        payload = json.loads(input_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise ValueError("Normalized input could not be read for source provenance verification.") from error
    if not isinstance(payload, dict):
        raise ValueError("Normalized input must be an object before source provenance verification.")

    from tools.placement_provenance import (
        is_rp2040_challenge_input,
        verify_rp2040_challenge_provenance,
    )

    if not is_rp2040_challenge_input(payload):
        return None
    result = verify_rp2040_challenge_provenance(payload)
    canonical_result = json.dumps(
        result, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return {
        "schema_version": "pcb-placement-source-provenance-receipt/1.0.0",
        "input_sha256": input_sha256,
        "source_provenance_sha256": hashlib.sha256(canonical_result).hexdigest(),
        "source_provenance": result,
    }


def _artifact_digests(paths: dict[str, Path]) -> dict[str, dict[str, str]]:
    return {
        label: {"name": path.name, "sha256": _hash_file(path) or ""}
        for label, path in sorted(paths.items())
        if path.is_file()
    }


def _write_json_new(path: Path, payload: dict[str, Any]) -> None:
    serialized = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    _write_new_file(path, serialized)


def _claim_pipeline_run(
    path: Path,
    experiment_id: str,
    started_at: str,
    input_sha256: str | None,
) -> None:
    claim = {
        "schema_version": PIPELINE_SCHEMA,
        "status": "pipeline_run_claimed",
        "experiment_id": experiment_id,
        "claimed_at_utc": started_at,
        "input_sha256": input_sha256,
    }
    content = json.dumps(claim, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())


def _require_unchanged_input(path: Path, expected_sha256: str | None) -> None:
    current_sha256 = _hash_file(path)
    if expected_sha256 is None or current_sha256 != expected_sha256:
        raise ValueError("Normalized placement input changed during the pipeline run.")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


if __name__ == "__main__":
    raise SystemExit(main())
