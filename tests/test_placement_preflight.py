"""Tests for hash-bound, coordinate-free placement hard-gate preflight."""
from __future__ import annotations

import importlib.util
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from tests.test_placement_cli import payload_from_problem
from tools.placement_pipeline import run_pipeline
from tools.placement_experiments import (
    build_experiment_record,
    list_experiments,
    record_experiment,
)
from tools.placement_preflight import (
    PlacementPreflightError,
    _require_same_verification,
    inspect_placement_candidate_preflight,
)
from tools.placement_verification import verify_candidate_set
from tools.pcb_mcp import PcbMcpServer


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
_DRAWING_SPEC = importlib.util.spec_from_file_location(
    "pcb_drawing_preflight_under_test", ROOT / "tools" / "drawing.py"
)
_DRAWING_MODULE = importlib.util.module_from_spec(_DRAWING_SPEC)
assert _DRAWING_SPEC.loader is not None
_DRAWING_SPEC.loader.exec_module(_DRAWING_MODULE)


def create_experiment(root: Path, experiment_id: str, *, unknown_hard_gate: bool = False):
    analysis = root / "local" / "board-challenges" / "analysis"
    analysis.mkdir(parents=True)
    payload = payload_from_problem()
    if unknown_hard_gate:
        payload["hard_rules"]["verified"] = False
        payload["optimizer"]["exploratory_only"] = True
        payload["constraints"]["unknown_hard_constraints"] = ["Fixture constraint remains unknown."]
    input_path = analysis / f"{experiment_id}.input.json"
    input_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    pipeline = run_pipeline(
        input_path,
        analysis,
        experiment_id=experiment_id,
        hypothesis="Exercise coordinate-free placement artifact preflight.",
    )
    candidates = json.loads((analysis / f"{experiment_id}.candidates.json").read_text(encoding="utf-8"))
    return pipeline, candidates


def create_rp2040_claim_experiment(root: Path, experiment_id: str):
    analysis = root / "local" / "board-challenges" / "analysis"
    analysis.mkdir(parents=True)
    payload = payload_from_problem()
    payload["source"]["project_id"] = "rp2040-minimal-open-source"
    payload["hard_rules"]["verified"] = False
    payload["optimizer"]["exploratory_only"] = True
    input_path = analysis / f"{experiment_id}.input.json"
    input_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    provenance = {
        "status": "source_provenance_verified",
        "source_hard_rules_verified": False,
        "source_derived_facts": {"outline": "matched"},
    }
    with patch(
        "tools.placement_provenance.verify_rp2040_challenge_provenance",
        return_value=provenance,
    ):
        pipeline = run_pipeline(
            input_path,
            analysis,
            experiment_id=experiment_id,
            hypothesis="Verify source provenance remains distinct from global hard-rule signoff.",
        )
    candidates = json.loads((analysis / f"{experiment_id}.candidates.json").read_text(encoding="utf-8"))
    return pipeline, candidates, provenance


class PlacementPreflightTests(unittest.TestCase):
    def test_rp2040_preflight_reauthenticates_source_without_promoting_hard_rules(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pipeline, candidates, provenance = create_rp2040_claim_experiment(root, "rp2040-auth-preflight")
            candidate_id = candidates["candidates"][0]["candidate_id"]
            with patch(
                "tools.placement_provenance.verify_rp2040_challenge_provenance",
                return_value=provenance,
            ) as reverify:
                result = inspect_placement_candidate_preflight(
                    root,
                    "rp2040-auth-preflight",
                    candidate_id,
                )

        self.assertTrue(pipeline["source_evidence_authenticated"])
        reverify.assert_called_once()
        self.assertTrue(result["source_evidence_authenticated"])
        self.assertEqual(result["source_provenance_status"], "source_provenance_verified")
        self.assertFalse(result["hard_rules_verified_in_input"])
        self.assertIn("source_hard_rules_not_verified", result["blockers"])
        self.assertFalse(result["eda_called"])
        self.assertFalse(result["pose_data_returned"])

    def test_rp2040_preflight_rejects_tampered_source_provenance_receipt(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            _pipeline, candidates, provenance = create_rp2040_claim_experiment(root, "rp2040-tampered-source-receipt")
            analysis = root / "local" / "board-challenges" / "analysis"
            source_path = analysis / "rp2040-tampered-source-receipt.source-provenance.json"
            receipt = json.loads(source_path.read_text(encoding="utf-8"))
            receipt["source_provenance"]["source_derived_facts"]["outline"] = "tampered"
            source_path.write_text(json.dumps(receipt), encoding="utf-8")
            candidate_id = candidates["candidates"][0]["candidate_id"]

            with patch(
                "tools.placement_provenance.verify_rp2040_challenge_provenance",
                return_value=provenance,
            ):
                with self.assertRaisesRegex(PlacementPreflightError, "bytes do not match"):
                    inspect_placement_candidate_preflight(
                        root,
                        "rp2040-tampered-source-receipt",
                        candidate_id,
                    )

    def test_verification_recheck_normalizes_only_artifact_path_roots(self):
        stored = {
            "recorded_at_utc": "2026-12-01T22:22:03+00:00",
            "input_path": "local/board-challenges/analysis/problem.json",
            "candidate_path": "local/board-challenges/analysis/candidates.json",
            "input_sha256": "a" * 64,
        }
        fresh = {
            "recorded_at_utc": "2026-12-02T00:40:12+00:00",
            "input_path": "D:/repo/local/board-challenges/analysis/problem.json",
            "candidate_path": "D:/repo/local/board-challenges/analysis/candidates.json",
            "input_sha256": "a" * 64,
        }

        _require_same_verification(stored, fresh)

        changed_path = dict(fresh)
        changed_path["candidate_path"] = "D:/repo/local/board-challenges/analysis/other.json"
        with self.assertRaisesRegex(PlacementPreflightError, "candidate_path differs"):
            _require_same_verification(stored, changed_path)

    def test_drawing_service_preflight_rechecks_hash_bound_gates_without_eda(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pipeline, candidates = create_experiment(root, "passed-preflight")
            candidate_id = candidates["candidates"][0]["candidate_id"]
            client = Mock()
            service = _DRAWING_MODULE.DrawingService(root, client=client)

            result = service.placement_candidate_preflight("passed-preflight", candidate_id)

            self.assertEqual(pipeline["status"], "pipeline_complete")
            self.assertEqual(result["status"], "modeled_hard_gates_passed")
            self.assertTrue(result["selected_candidate_feasible"])
            self.assertEqual(result["globally_hard_feasible_candidate_count"], 1)
            self.assertFalse(result["source_evidence_authenticated"])
            self.assertFalse(result["eda_preconditions_complete"])
            self.assertFalse(result["eda_called"])
            self.assertFalse(result["pose_data_returned"])
            self.assertNotIn("poses", result)
            self.assertEqual(set(result["blockers"]), {
                "source_evidence_not_authenticated_by_this_preflight",
                "native_target_library_crosswalk_and_coordinate_frame_not_verified",
            })
            client.invoke_script.assert_not_called()
            client.list_sessions.assert_not_called()

    def test_mcp_preflight_dispatches_through_drawing_service_without_eda(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            _pipeline, candidates = create_experiment(root, "mcp-preflight")
            candidate_id = candidates["candidates"][0]["candidate_id"]
            client = Mock()
            drawing_service = _DRAWING_MODULE.DrawingService(root, client=client)
            server = PcbMcpServer(root)
            server._drawing_service = drawing_service

            result = server.call_tool({
                "name": "pcb_placement_candidate_preflight",
                "arguments": {"experiment_id": "mcp-preflight", "candidate_id": candidate_id},
            })["structuredContent"]

            self.assertEqual(result["status"], "modeled_hard_gates_passed")
            self.assertFalse(result["eda_called"])
            self.assertFalse(result["pose_data_returned"])
            self.assertFalse(result["eda_preconditions_complete"])
            client.invoke_script.assert_not_called()
            client.list_sessions.assert_not_called()

    def test_manually_changed_candidate_and_verification_cannot_pass_origin_gate(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pipeline, candidates = create_experiment(root, "manual-candidate")
            analysis = root / "local" / "board-challenges" / "analysis"
            input_path = analysis / "manual-candidate.input.json"
            candidate_path = analysis / "manual-candidate.candidates.json"
            verification_path = analysis / "manual-candidate.verification.json"
            experiment_path = analysis / "manual-candidate.experiment.json"
            pipeline_path = analysis / "manual-candidate.pipeline.json"
            candidate_data = json.loads(candidate_path.read_text(encoding="utf-8"))
            pose = next(iter(candidate_data["candidates"][0]["poses"].values()))
            pose["x_mm"] += 0.001
            candidate_path.write_text(
                json.dumps(candidate_data, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            verification = verify_candidate_set(input_path, candidate_path)
            verification_path.write_text(
                json.dumps(verification, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            experiment = build_experiment_record(
                input_path,
                candidate_path,
                verification_path,
                experiment_id="manual-candidate",
                hypothesis="A hand-modified candidate must not become review-ready.",
            )
            hard_feasible_count = verification["hard_rule_status"]["feasible_candidate_count"]
            experiment["optimizer_origin"] = {
                **experiment["optimizer_origin"],
                "status": "verified",
                "verified": True,
            }
            experiment["hard_gate"]["optimizer_origin_verified"] = True
            experiment["hard_gate"]["eligible_candidate_count"] = hard_feasible_count
            experiment["learning_policy"]["disposition"] = "case_scoped_review_ready"
            for summary in experiment["candidate_summaries"]:
                summary["optimizer_origin_verified"] = True
                summary["soft_guidance_status"] = "eligible_for_case_scoped_review"
            experiment_path.write_text(
                json.dumps(experiment, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            pipeline_data = json.loads(pipeline_path.read_text(encoding="utf-8"))
            for key, path in (
                ("candidates", candidate_path),
                ("verification", verification_path),
                ("experiment", experiment_path),
            ):
                pipeline_data["artifacts"][key]["sha256"] = hashlib.sha256(
                    path.read_bytes()
                ).hexdigest()
            pipeline_data["hard_feasible_candidate_count"] = experiment["hard_gate"][
                "eligible_candidate_count"
            ]
            pipeline_data["learning_disposition"] = experiment["learning_policy"][
                "disposition"
            ]
            pipeline_path.write_text(
                json.dumps(pipeline_data, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            listed = next(
                row for row in list_experiments(analysis)
                if row["experiment_id"] == "manual-candidate"
            )

            candidate_id = candidates["candidates"][0]["candidate_id"]
            with self.assertRaisesRegex(PlacementPreflightError, "optimizer-origin evidence"):
                inspect_placement_candidate_preflight(root, "manual-candidate", candidate_id)

        self.assertEqual(pipeline["status"], "pipeline_complete")
        self.assertTrue(experiment["optimizer_origin"]["verified"])
        self.assertEqual(listed["disposition"], "recorded_no_promotion")
        self.assertFalse(listed["optimizer_origin_verified"])
        self.assertEqual(listed["eligible_candidate_count"], 0)
        self.assertEqual(listed["recorded_eligible_candidate_count"], hard_feasible_count)

    def test_legacy_review_ready_receipt_remains_readable_but_is_blocked(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            _pipeline, candidates = create_experiment(root, "legacy-unproven")
            analysis = root / "local" / "board-challenges" / "analysis"
            input_path = analysis / "legacy-unproven.input.json"
            candidate_path = analysis / "legacy-unproven.candidates.json"
            verification_path = analysis / "legacy-unproven.verification.json"
            experiment_path = analysis / "legacy-unproven.experiment.json"
            pipeline_path = analysis / "legacy-unproven.pipeline.json"
            candidate_data = json.loads(candidate_path.read_text(encoding="utf-8"))
            candidate_data["engine_version"] = "0.3.16"
            for row in candidate_data["candidates"]:
                row["engine_version"] = "0.3.16"
            candidate_path.write_text(
                json.dumps(candidate_data, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            verification = verify_candidate_set(input_path, candidate_path)
            verification_path.write_text(
                json.dumps(verification, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            experiment = build_experiment_record(
                input_path,
                candidate_path,
                verification_path,
                experiment_id="legacy-unproven",
                hypothesis="Preserve old candidate data without trusting its optimizer origin.",
            )
            experiment_path.write_text(
                json.dumps(experiment, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            legacy = dict(experiment)
            legacy["schema_version"] = "pcb-placement-experiment/1.0.0"
            legacy.pop("optimizer_origin")
            legacy["hard_gate"] = {
                key: value for key, value in legacy["hard_gate"].items()
                if key != "optimizer_origin_verified"
            }
            legacy["hard_gate"]["eligible_candidate_count"] = 1
            for summary in legacy["candidate_summaries"]:
                summary.pop("optimizer_origin_verified")
                summary["soft_guidance_status"] = "eligible_for_case_scoped_review"
            legacy["learning_policy"]["disposition"] = "case_scoped_review_ready"
            experiment_path.write_text(
                json.dumps(legacy, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            pipeline_data = json.loads(pipeline_path.read_text(encoding="utf-8"))
            for key, path in (
                ("candidates", candidate_path),
                ("verification", verification_path),
                ("experiment", experiment_path),
            ):
                pipeline_data["artifacts"][key]["sha256"] = hashlib.sha256(
                    path.read_bytes()
                ).hexdigest()
            pipeline_data["hard_feasible_candidate_count"] = 1
            pipeline_data["learning_disposition"] = "case_scoped_review_ready"
            pipeline_path.write_text(
                json.dumps(pipeline_data, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )

            result = inspect_placement_candidate_preflight(
                root, "legacy-unproven", candidates["candidates"][0]["candidate_id"]
            )

        self.assertEqual(legacy["schema_version"], "pcb-placement-experiment/1.0.0")
        self.assertEqual(result["status"], "blocked")
        self.assertFalse(result["optimizer_origin_verified"])
        self.assertEqual(result["globally_hard_feasible_candidate_count"], 1)
        self.assertIn("optimizer_origin_not_verified", result["blockers"])

    def test_unknown_hard_gates_block_candidate_before_eda(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            _pipeline, candidates = create_experiment(
                root, "unknown-hard-gate", unknown_hard_gate=True
            )
            candidate_id = candidates["candidates"][0]["candidate_id"]
            client = Mock()
            service = _DRAWING_MODULE.DrawingService(root, client=client)

            result = service.placement_candidate_preflight("unknown-hard-gate", candidate_id)

            self.assertEqual(result["status"], "blocked")
            self.assertEqual(result["globally_hard_feasible_candidate_count"], 0)
            self.assertFalse(result["selected_candidate_feasible"])
            self.assertEqual(result["unknown_hard_constraint_count"], 1)
            self.assertIn("unknown_hard_constraints", result["blockers"])
            self.assertIn("no_globally_hard_feasible_candidate", result["blockers"])
            self.assertFalse(result["eda_called"])
            client.invoke_script.assert_not_called()
            client.list_sessions.assert_not_called()

    def test_preflight_rejects_mutated_candidate_bytes_before_returning_a_gate(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            _pipeline, candidates = create_experiment(root, "mutated-candidate")
            candidate_id = candidates["candidates"][0]["candidate_id"]
            candidate_path = root / "local" / "board-challenges" / "analysis" / "mutated-candidate.candidates.json"
            candidate_path.write_text(candidate_path.read_text(encoding="utf-8") + " ", encoding="utf-8")

            with self.assertRaisesRegex(PlacementPreflightError, "SHA-256"):
                inspect_placement_candidate_preflight(root, "mutated-candidate", candidate_id)

    def test_preflight_rejects_candidate_ids_and_paths_outside_the_fixed_inventory(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            _pipeline, candidates = create_experiment(root, "candidate-selection")
            with self.assertRaisesRegex(PlacementPreflightError, "Candidate ID"):
                inspect_placement_candidate_preflight(root, "candidate-selection", "U1")
            with self.assertRaisesRegex(PlacementPreflightError, "absent from this experiment"):
                inspect_placement_candidate_preflight(root, "candidate-selection", "f" * 20)
            self.assertTrue(candidates["candidates"])


if __name__ == "__main__":
    unittest.main()
