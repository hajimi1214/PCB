"""Independently verify provenance-bound placement candidate sets."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from typing import Any

from tools.placement_cli import read_problem
from tools.placement_evaluator import compare_candidate_quality
from tools.placement_verifier import verify_candidate_geometry


VERIFICATION_SCHEMA = "pcb-placement-verification/1.0.0"


def verify_candidate_set(input_path: Path, candidate_path: Path) -> dict[str, Any]:
    """Recompute geometry and quality for a complete hash-bound candidate set."""
    input_bytes, input_data = _read_json(input_path, "placement input")
    candidate_bytes, candidate_data = _read_json(candidate_path, "candidate result")
    input_sha256 = _sha256(input_bytes)
    candidate_sha256 = _sha256(candidate_bytes)
    problem, config = read_problem(input_path)

    if candidate_data.get("problem_id") != problem.problem_id:
        raise ValueError("Candidate result problem identity differs from normalized input.")
    if candidate_data.get("source_sha256") != problem.source_sha256:
        raise ValueError("Candidate result source hash differs from normalized input.")
    if candidate_data.get("problem_input_sha256") != input_sha256:
        raise ValueError("Candidate result is not bound to the supplied input bytes.")

    candidates = candidate_data.get("candidates")
    if not isinstance(candidates, list):
        raise ValueError("Candidate result must contain a candidate list.")
    candidate_ids = [
        _required_text(_mapping(row, f"candidates[{index}]").get("candidate_id"),
                       f"candidates[{index}].candidate_id")
        for index, row in enumerate(candidates)
    ]
    if not candidates or len(set(candidate_ids)) != len(candidate_ids):
        raise ValueError("Candidate set must be non-empty and have unique candidate IDs.")
    if candidate_data.get("candidate_count") != len(candidates):
        raise ValueError("Candidate count differs from the candidate inventory.")
    feasible_count = sum(row.get("feasible") is True for row in candidates)
    if candidate_data.get("feasible_candidate_count") != feasible_count:
        raise ValueError("Reported feasible candidate count differs from candidate rows.")

    geometry_results = [
        verify_candidate_geometry(problem, candidate, edge_clearance_mm=config.edge_clearance_mm)
        for candidate in candidates
    ]
    quality = compare_candidate_quality(problem, candidates, config)
    quality_by_id = {row["candidate_id"]: row for row in quality["candidates"]}
    if set(quality_by_id) != set(candidate_ids):
        raise ValueError("Independent quality evaluation changed the candidate inventory.")

    unknown_hard_constraint_count = len(problem.unknown_hard_constraints)
    hard_rules_verified = problem.hard_rules_verified
    all_source_gates_verified = (
        problem.connectivity_verified
        and hard_rules_verified
        and unknown_hard_constraint_count == 0
    )
    geometry_by_id = {row["candidate_id"]: row for row in geometry_results}
    hard_feasible_count = sum(
        candidate.get("feasible") is True
        and candidate.get("hard_violation_count") == 0
        and geometry_by_id[candidate["candidate_id"]]["status"] == "geometric_checks_pass"
        and geometry_by_id[candidate["candidate_id"]]["independent_geometry_violation_count"] == 0
        and all_source_gates_verified
        for candidate in candidates
    )
    if hard_feasible_count > quality["feasible_candidate_count"]:
        raise ValueError("Hard-feasible count exceeds optimizer-feasible candidate count.")

    return {
        "schema_version": VERIFICATION_SCHEMA,
        "status": "independent_verification_complete",
        "recorded_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "input_path": input_path.as_posix(),
        "input_sha256": input_sha256,
        "candidate_path": candidate_path.as_posix(),
        "candidate_sha256": candidate_sha256,
        "candidate_result_input_sha256": candidate_data.get("problem_input_sha256"),
        "geometry": geometry_results,
        "quality": quality,
        "hard_rule_status": {
            "verified": hard_rules_verified,
            "unknown_hard_constraint_count": unknown_hard_constraint_count,
            "feasible_candidate_count": hard_feasible_count,
        },
        "limitations": [
            "Geometry checks cover only the modeled input primitives and declared hard relations.",
            "Quality objectives are placement proxies and do not establish routing, DRC, manufacturability, or function.",
            "Reference-board placement and route data are not used by this verifier.",
        ],
    }


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="Normalized placement input JSON")
    parser.add_argument("candidates", type=Path, help="Optimizer candidate result JSON")
    parser.add_argument("--output", type=Path, help="Write a new verification receipt")
    arguments = parser.parse_args(argv)
    result = verify_candidate_set(arguments.input, arguments.candidates)
    serialized = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if arguments.output is None:
        sys.stdout.write(serialized)
    else:
        _write_new_file(arguments.output, serialized)
        sys.stdout.write(json.dumps({
            "status": result["status"],
            "input_sha256": result["input_sha256"],
            "candidate_sha256": result["candidate_sha256"],
            "candidate_count": result["quality"]["candidate_count"],
            "hard_feasible_candidate_count": result["hard_rule_status"]["feasible_candidate_count"],
            "output": arguments.output.as_posix(),
        }, ensure_ascii=False, indent=2) + "\n")
    return 0


def _read_json(path: Path, label: str) -> tuple[bytes, dict[str, Any]]:
    raw = path.read_bytes()
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f"{label} is not valid UTF-8 JSON: {path}") from error
    return raw, _mapping(value, label)


def _mapping(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object.")
    return value


def _required_text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{label} must be a non-empty string.")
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
