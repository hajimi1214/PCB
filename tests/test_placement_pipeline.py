from __future__ import annotations

import json
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tests.test_placement_cli import payload_from_problem
from tools.placement_pipeline import _claim_pipeline_run, run_pipeline
from tools.placement_cli import run as generate_candidates
from tools.placement_experiments import list_experiments, record_experiment


class PlacementPipelineTests(unittest.TestCase):
    def _write_input(self, directory: Path) -> Path:
        path = directory / "problem.json"
        path.write_text(json.dumps(payload_from_problem()), encoding="utf-8")
        return path

    def test_runs_generation_verification_and_case_scoped_experience_record(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            input_path = self._write_input(root)

            result = run_pipeline(
                input_path,
                root,
                experiment_id="integrated-run",
                hypothesis="Exercise the complete offline placement evidence pipeline.",
                expected_input_sha256=hashlib.sha256(input_path.read_bytes()).hexdigest(),
            )

            experiment = json.loads((root / "integrated-run.experiment.json").read_text(encoding="utf-8"))
            candidates = json.loads((root / "integrated-run.candidates.json").read_text(encoding="utf-8"))
            verification = json.loads((root / "integrated-run.verification.json").read_text(encoding="utf-8"))
            claim = json.loads((root / "integrated-run.pipeline-claim.json").read_text(encoding="utf-8"))
            listed_experiments = list_experiments(root)

        self.assertEqual(result["status"], "pipeline_complete")
        self.assertEqual(result["candidate_count"], 1)
        self.assertEqual(result["hard_feasible_candidate_count"], 1)
        self.assertEqual(result["learning_disposition"], "case_scoped_review_ready")
        self.assertEqual(result["artifacts"]["input"]["sha256"], claim["input_sha256"])
        self.assertEqual(verification["status"], "independent_verification_complete")
        self.assertEqual(experiment["artifacts"]["candidate_result"]["sha256"],
                         result["artifacts"]["candidates"]["sha256"])
        self.assertNotIn("poses", json.dumps(experiment))
        self.assertEqual(candidates["feasible_candidate_count"], 1)
        listed_pipeline_runs = [
            row for row in listed_experiments if row["experiment_id"] == "integrated-run"
        ]
        self.assertEqual(len(listed_pipeline_runs), 1)
        self.assertEqual(listed_pipeline_runs[0]["disposition"], "case_scoped_review_ready")

    def test_records_stage_failure_and_keeps_completed_artifact_hashes(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            input_path = self._write_input(root)

            with patch("tools.placement_pipeline.verify_candidate_set", side_effect=ValueError("bad verifier input")):
                result = run_pipeline(
                    input_path,
                    root,
                    experiment_id="verifier-failure",
                    hypothesis="Preserve the stage failure after candidate generation.",
                )

            failure_path = root / "verifier-failure.pipeline-failure.json"
            failure = json.loads(failure_path.read_text(encoding="utf-8"))

        self.assertEqual(result["status"], "pipeline_failed")
        self.assertEqual(failure["failed_stage"], "independent_verification")
        self.assertEqual(failure["learning_disposition"], "recorded_no_promotion")
        self.assertIn("candidates", failure["artifacts"])
        self.assertNotIn("verification", failure["artifacts"])
        self.assertNotIn("experiment", failure["artifacts"])
        self.assertIn("claim", failure["artifacts"])
        self.assertNotIn("bad verifier input", json.dumps(failure))
        self.assertNotIn("poses", json.dumps(failure))

    def test_authenticates_registered_rp2040_source_before_candidate_generation(self):
        verified_source = {
            "status": "source_provenance_verified",
            "source_hard_rules_verified": False,
            "source_derived_facts": {"outline": "matched", "fixed_holes": "matched"},
        }
        with TemporaryDirectory() as directory:
            root = Path(directory)
            input_path = self._write_input(root)
            payload = json.loads(input_path.read_text(encoding="utf-8"))
            payload["source"]["project_id"] = "rp2040-minimal-open-source"
            payload["hard_rules"]["verified"] = False
            payload["optimizer"]["exploratory_only"] = True
            input_path.write_text(json.dumps(payload), encoding="utf-8")

            with patch(
                "tools.placement_provenance.verify_rp2040_challenge_provenance",
                return_value=verified_source,
            ) as verify_source:
                result = run_pipeline(
                    input_path,
                    root,
                    experiment_id="authenticated-source-run",
                    hypothesis="Bind verified RP2040 source facts before generating candidates.",
                )

            provenance_path = root / "authenticated-source-run.source-provenance.json"
            provenance = json.loads(provenance_path.read_text(encoding="utf-8"))
            provenance_digest = hashlib.sha256(provenance_path.read_bytes()).hexdigest()
            pipeline = json.loads((root / "authenticated-source-run.pipeline.json").read_text(encoding="utf-8"))
            experiment = json.loads((root / "authenticated-source-run.experiment.json").read_text(encoding="utf-8"))

        self.assertEqual(result["status"], "pipeline_complete")
        verify_source.assert_called_once()
        self.assertTrue(pipeline["source_evidence_authenticated"])
        self.assertEqual(pipeline["source_provenance_status"], "source_provenance_verified")
        self.assertFalse(pipeline["source_hard_rules_verified"])
        self.assertIn("source_provenance", pipeline["artifacts"])
        self.assertEqual(
            pipeline["artifacts"]["source_provenance"]["sha256"],
            provenance_digest,
        )
        self.assertEqual(provenance["input_sha256"], result["input_sha256"])
        self.assertFalse(experiment["hard_gate"]["source_hard_rules_verified"])

    def test_invalid_registered_rp2040_provenance_stops_before_candidate_generation(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            input_path = self._write_input(root)
            payload = json.loads(input_path.read_text(encoding="utf-8"))
            payload["source"]["project_id"] = "rp2040-minimal-open-source"
            input_path.write_text(json.dumps(payload), encoding="utf-8")

            with patch(
                "tools.placement_provenance.verify_rp2040_challenge_provenance",
                side_effect=ValueError("source mismatch"),
            ), patch("tools.placement_pipeline.generate_candidates") as generate:
                result = run_pipeline(
                    input_path,
                    root,
                    experiment_id="rejected-source-run",
                    hypothesis="Reject source facts before optimization when provenance fails.",
                )

            failure = json.loads((root / "rejected-source-run.pipeline-failure.json").read_text(encoding="utf-8"))

        self.assertEqual(result["status"], "pipeline_failed")
        self.assertEqual(failure["failed_stage"], "source_provenance")
        self.assertNotIn("source_provenance", failure["artifacts"])
        generate.assert_not_called()

    def test_expected_input_hash_mismatch_is_rejected_before_claiming_run(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            input_path = self._write_input(root)

            with self.assertRaisesRegex(ValueError, "does not match"):
                run_pipeline(
                    input_path,
                    root,
                    experiment_id="wrong-input-hash",
                    hypothesis="Reject a problem file that does not match the requested digest.",
                    expected_input_sha256="0" * 64,
                )

            self.assertFalse((root / "wrong-input-hash.pipeline-claim.json").exists())
            self.assertFalse((root / "wrong-input-hash.pipeline-failure.json").exists())

    def test_records_optimizer_failure_without_claiming_candidate_artifacts(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            input_path = self._write_input(root)

            with patch("tools.placement_pipeline.generate_candidates", side_effect=RuntimeError("optimizer failure")):
                result = run_pipeline(
                    input_path,
                    root,
                    experiment_id="optimizer-failure",
                    hypothesis="Preserve optimizer execution failure.",
                )

            failure = json.loads((root / "optimizer-failure.pipeline-failure.json").read_text(encoding="utf-8"))

        self.assertEqual(result["failed_stage"], "candidate_generation")
        self.assertEqual(failure["error_type"], "RuntimeError")
        self.assertEqual(sorted(failure["artifacts"]), ["claim", "input"])
        self.assertEqual(failure["learning_disposition"], "recorded_no_promotion")

    def test_input_change_during_candidate_generation_is_recorded_and_rejected(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            input_path = self._write_input(root)
            original_hash = hashlib.sha256(input_path.read_bytes()).hexdigest()

            def generate_then_change(path: Path):
                result = generate_candidates(path)
                path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
                return result

            with patch("tools.placement_pipeline.generate_candidates", side_effect=generate_then_change):
                result = run_pipeline(
                    input_path,
                    root,
                    experiment_id="changed-input",
                    hypothesis="Reject input mutation between generation and verification.",
                )

            failure = json.loads((root / "changed-input.pipeline-failure.json").read_text(encoding="utf-8"))

        self.assertEqual(result["failed_stage"], "candidate_generation")
        self.assertEqual(failure["input_sha256"], original_hash)
        self.assertNotEqual(failure["input_sha256_at_failure"], original_hash)
        self.assertEqual(sorted(failure["artifacts"]), ["claim", "input"])

    def test_existing_run_claim_rejects_duplicate_concurrent_experiment_id(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            input_path = self._write_input(root)
            claim = root / "claimed.pipeline-claim.json"
            claim.write_text('{"status":"pipeline_run_claimed"}\n', encoding="utf-8")

            with self.assertRaises(FileExistsError):
                run_pipeline(
                    input_path,
                    root,
                    experiment_id="claimed",
                    hypothesis="A run ID can have only one active pipeline.",
                )

            self.assertFalse((root / "claimed.pipeline-failure.json").exists())

    def test_output_collision_after_claim_is_saved_as_a_stage_failure(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            input_path = self._write_input(root)
            original_claim = _claim_pipeline_run

            def claim_then_create_output(path, experiment_id, started_at, input_sha256):
                original_claim(path, experiment_id, started_at, input_sha256)
                (root / "reservation-race.candidates.json").write_text("external", encoding="utf-8")

            with patch("tools.placement_pipeline._claim_pipeline_run", side_effect=claim_then_create_output):
                result = run_pipeline(
                    input_path,
                    root,
                    experiment_id="reservation-race",
                    hypothesis="Record a collision detected after the exclusive claim.",
                )

            failure = json.loads((root / "reservation-race.pipeline-failure.json").read_text(encoding="utf-8"))

        self.assertEqual(result["status"], "pipeline_failed")
        self.assertEqual(failure["failed_stage"], "output_reservation")
        self.assertEqual(sorted(failure["artifacts"]), ["claim", "input"])

    def test_input_change_during_experience_recording_is_recorded_and_rejected(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            input_path = self._write_input(root)
            original_hash = hashlib.sha256(input_path.read_bytes()).hexdigest()
            original_record = record_experiment

            def record_then_change(*args, **kwargs):
                record = original_record(*args, **kwargs)
                input_path.write_text(input_path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
                return record

            with patch("tools.placement_pipeline.record_experiment", side_effect=record_then_change):
                result = run_pipeline(
                    input_path,
                    root,
                    experiment_id="changed-during-recording",
                    hypothesis="Reject input mutation during immutable experiment recording.",
                )

            failure = json.loads((root / "changed-during-recording.pipeline-failure.json").read_text(encoding="utf-8"))

        self.assertEqual(result["status"], "pipeline_failed")
        self.assertEqual(failure["failed_stage"], "experience_recording")
        self.assertEqual(failure["input_sha256"], original_hash)
        self.assertNotEqual(failure["input_sha256_at_failure"], original_hash)
        self.assertIn("experiment", failure["artifacts"])

    def test_refuses_existing_output_without_overwriting_it(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            input_path = self._write_input(root)
            existing = root / "immutable.candidates.json"
            existing.write_text("original", encoding="utf-8")

            with self.assertRaises(FileExistsError):
                run_pipeline(
                    input_path,
                    root,
                    experiment_id="immutable",
                    hypothesis="Never overwrite previous pipeline evidence.",
                )

            self.assertEqual(existing.read_text(encoding="utf-8"), "original")
            self.assertFalse((root / "immutable.pipeline-failure.json").exists())

    def test_invalid_hypothesis_and_output_directory_are_rejected_before_running(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            input_path = self._write_input(root)

            with self.assertRaisesRegex(ValueError, "hypothesis"):
                run_pipeline(input_path, root, experiment_id="bad-hypothesis", hypothesis=" ")
            with self.assertRaisesRegex(ValueError, "already exist"):
                run_pipeline(input_path, root / "missing", experiment_id="missing-dir", hypothesis="valid")


if __name__ == "__main__":
    unittest.main()
