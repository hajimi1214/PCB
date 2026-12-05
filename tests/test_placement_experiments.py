"""Tests for immutable, provenance-bound placement experiment records."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tools.placement_experiments import build_experiment_record, list_experiments, record_experiment


def _write_json(path: Path, payload) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _fixture(directory: Path):
    input_data = {
        "problem_id": "public-example",
        "source": {"sha256": "a" * 64, "board_id": "b" * 64},
        "functional_analysis": {
            "source_schematic_sha256": "c" * 64,
            "source_sha256": "a" * 64,
        },
        "connectivity": {"verified": True},
        "hard_rules": {"verified": True},
        "constraints": {"unknown_hard_constraints": []},
        "components": [{"component_id": "component-1"}],
        "optimizer": {"candidate_count": 1, "random_seed": 7, "exploratory_only": False},
        "placement_policy": {"status": "selected_policy"},
    }
    candidate_data = {
        "problem_id": "public-example",
        "source_sha256": "a" * 64,
        "algorithm": "test-algorithm",
        "engine_version": "test-version",
        "candidate_count": 1,
        "feasible_candidate_count": 1,
        "problem_input_sha256": "",
        "candidates": [{
            "candidate_id": "candidate-1",
            "seed": 7,
            "iteration": 10,
            "feasible": True,
            "hard_violation_count": 0,
            "violations": [],
            "search_diagnostics": {
                "proposed_move_count": 10,
                "geometry_rejected_move_count": 1,
                "hard_relation_rejected_move_count": 0,
                "scored_move_count": 9,
                "accepted_non_uphill_move_count": 6,
                "accepted_uphill_move_count": 1,
                "rejected_uphill_move_count": 2,
                "best_score_iteration": 4,
            },
            "objectives": {"weighted_hpwl_mm": 10.0, "total_hpwl_mm": 12.0},
            "poses": {"component-1": {"x_mm": 1.0, "y_mm": 2.0}},
        }],
    }
    input_path = directory / "input.json"
    candidate_path = directory / "candidates.json"
    verification_path = directory / "verification.json"
    _write_json(input_path, input_data)
    input_hash = hashlib.sha256(input_path.read_bytes()).hexdigest()
    candidate_data["problem_input_sha256"] = input_hash
    _write_json(candidate_path, candidate_data)
    candidate_hash = hashlib.sha256(candidate_path.read_bytes()).hexdigest()
    verification_data = {
        "status": "independent_verification_complete",
        "input_sha256": input_hash,
        "candidate_sha256": candidate_hash,
        "candidate_result_input_sha256": input_hash,
        "geometry": [{
            "candidate_id": "candidate-1",
            "status": "geometric_checks_pass",
            "component_count": 1,
            "independent_geometry_violation_count": 0,
            "violations": [],
        }],
        "quality": {
            "status": "candidate_set_compared",
            "candidate_count": 1,
            "feasible_candidate_count": 1,
            "candidates": [{
                "candidate_id": "candidate-1",
                "component_count": 1,
                "feasible": True,
                "total_hpwl_mm": 12.0,
                "weighted_hpwl_mm": 10.0,
            }],
        },
        "hard_rule_status": {
            "verified": True,
            "unknown_hard_constraint_count": 0,
            "feasible_candidate_count": 1,
        },
    }
    _write_json(verification_path, verification_data)
    return input_path, candidate_path, verification_path


def _reference_evaluation_fixture(directory: Path, input_path: Path, candidate_path: Path) -> Path:
    input_data = json.loads(input_path.read_text(encoding="utf-8"))
    reference_path = directory / "reference-evaluation.json"
    _write_json(reference_path, {
        "status": "reference_routes_compared",
        "sources": {
            "normalized_problem_sha256": hashlib.sha256(input_path.read_bytes()).hexdigest(),
            "candidate_result_sha256": hashlib.sha256(candidate_path.read_bytes()).hexdigest(),
            "reference_schematic_sha256": (
                input_data["functional_analysis"]["source_schematic_sha256"]
            ),
            "reference_board_sha256": input_data["source"]["board_id"],
            "schematic_to_physical_pad_comparison": "pass",
        },
        "scope": "Post-generation comparison only.",
    })
    return reference_path


class PlacementExperimentTests(unittest.TestCase):
    def test_records_hash_bound_pose_free_case_scoped_summary(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            input_path, candidate_path, verification_path = _fixture(root)
            expected_input_hash = hashlib.sha256(input_path.read_bytes()).hexdigest()

            record = build_experiment_record(
                input_path,
                candidate_path,
                verification_path,
                experiment_id="test-run-1",
                hypothesis="A soft relation should affect candidate ranking.",
            )

        self.assertEqual(record["artifacts"]["normalized_input"]["sha256"], expected_input_hash)
        self.assertIsNone(record["artifacts"]["reference_evaluation"])
        self.assertEqual(record["hard_gate"]["eligible_candidate_count"], 0)
        self.assertFalse(record["optimizer_origin"]["verified"])
        self.assertIn("optimizer_origin_not_verified", record["failure_reasons"])
        self.assertEqual(record["parameters"]["optimizer"]["relation_weight"], 0.2)
        self.assertEqual(record["candidate_summaries"][0]["search_diagnostics"]["accepted_uphill_move_count"], 1)
        self.assertEqual(record["candidate_summaries"][0]["soft_guidance_status"], "blocked")
        self.assertEqual(record["learning_policy"]["disposition"], "recorded_no_promotion")
        self.assertEqual(record["learning_policy"]["cross_case_generalization"],
                         "not_supported_by_this_record")
        self.assertFalse(record["learning_policy"]["hard_constraints_can_be_overridden"])
        serialized = json.dumps(record)
        self.assertNotIn("poses", serialized)
        self.assertNotIn("x_mm", serialized)

    def test_accepts_reference_evaluation_bound_to_registered_sources(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            input_path, candidate_path, verification_path = _fixture(root)
            reference_path = _reference_evaluation_fixture(root, input_path, candidate_path)

            record = build_experiment_record(
                input_path,
                candidate_path,
                verification_path,
                experiment_id="reference-run",
                hypothesis="Record a source-bound reference-route comparison.",
                reference_evaluation_path=reference_path,
            )

        self.assertEqual(
            record["artifacts"]["reference_evaluation"]["status"],
            "reference_routes_compared",
        )

    def test_rejects_missing_or_forged_reference_evaluation_fields(self):
        mutations = (
            ("status", None, "Reference evaluation status"),
            ("normalized_problem_sha256", None, "different normalized input"),
            ("candidate_result_sha256", None, "different candidate result"),
            ("reference_schematic_sha256", None, "SHA-256"),
            ("reference_schematic_sha256", "d" * 64, "differs from the normalized input"),
            ("reference_board_sha256", None, "SHA-256"),
            ("reference_board_sha256", "e" * 64, "differs from the normalized input"),
            ("schematic_to_physical_pad_comparison", None, "comparison did not pass"),
            ("schematic_to_physical_pad_comparison", "fail", "comparison did not pass"),
        )
        for field, value, message in mutations:
            with self.subTest(field=field, value=value), TemporaryDirectory() as directory:
                root = Path(directory)
                input_path, candidate_path, verification_path = _fixture(root)
                reference_path = _reference_evaluation_fixture(root, input_path, candidate_path)
                reference_data = json.loads(reference_path.read_text(encoding="utf-8"))
                if value is None:
                    reference_data["sources"].pop(field, None)
                    if field == "status":
                        reference_data.pop(field, None)
                elif field == "status":
                    reference_data[field] = "fabricated_status"
                else:
                    reference_data["sources"][field] = value
                _write_json(reference_path, reference_data)

                with self.assertRaisesRegex(ValueError, message):
                    build_experiment_record(
                        input_path,
                        candidate_path,
                        verification_path,
                        experiment_id="invalid-reference-run",
                        hypothesis="Reject incomplete or forged reference evidence.",
                        reference_evaluation_path=reference_path,
                    )

    def test_legacy_experiment_list_keeps_history_without_promoting_it(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            input_path, candidate_path, verification_path = _fixture(root)
            output_path = root / "legacy-placement-experiment.experiment.json"
            record = record_experiment(
                input_path,
                candidate_path,
                verification_path,
                output_path,
                experiment_id="legacy-history",
                hypothesis="Keep an old unproven candidate readable.",
            )
            legacy = dict(record)
            legacy["schema_version"] = "pcb-placement-experiment/1.0.0"
            legacy.pop("optimizer_origin")
            legacy["hard_gate"] = {
                key: value for key, value in legacy["hard_gate"].items()
                if key != "optimizer_origin_verified"
            }
            legacy["hard_gate"]["eligible_candidate_count"] = 1
            legacy["learning_policy"] = {
                **legacy["learning_policy"],
                "disposition": "case_scoped_review_ready",
            }
            _write_json(output_path, legacy)

            rows = list_experiments(root)

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["recorded_disposition"], "case_scoped_review_ready")
        self.assertEqual(rows[0]["disposition"], "recorded_no_promotion")
        self.assertFalse(rows[0]["optimizer_origin_verified"])
        self.assertEqual(rows[0]["eligible_candidate_count"], 0)
        self.assertEqual(rows[0]["recorded_eligible_candidate_count"], 1)

    def test_legacy_candidate_without_search_diagnostics_remains_recordable(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            input_path, candidate_path, verification_path = _fixture(root)
            candidate = json.loads(candidate_path.read_text(encoding="utf-8"))
            candidate["candidates"][0].pop("search_diagnostics")
            _write_json(candidate_path, candidate)
            verification = json.loads(verification_path.read_text(encoding="utf-8"))
            verification["candidate_sha256"] = hashlib.sha256(candidate_path.read_bytes()).hexdigest()
            _write_json(verification_path, verification)

            record = build_experiment_record(
                input_path,
                candidate_path,
                verification_path,
                experiment_id="legacy-candidate-run",
                hypothesis="Retain compatibility with candidate receipts created before search diagnostics.",
            )

        self.assertIsNone(record["candidate_summaries"][0]["search_diagnostics"])

    def test_pre_relation_rejection_diagnostic_schema_is_normalized(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            input_path, candidate_path, verification_path = _fixture(root)
            candidate = json.loads(candidate_path.read_text(encoding="utf-8"))
            candidate["candidates"][0]["search_diagnostics"].pop(
                "hard_relation_rejected_move_count"
            )
            _write_json(candidate_path, candidate)
            verification = json.loads(verification_path.read_text(encoding="utf-8"))
            verification["candidate_sha256"] = hashlib.sha256(candidate_path.read_bytes()).hexdigest()
            _write_json(verification_path, verification)

            record = build_experiment_record(
                input_path,
                candidate_path,
                verification_path,
                experiment_id="prior-search-diagnostics-run",
                hypothesis="Preserve compatibility with diagnostics recorded before hard-relation move counts.",
            )

        self.assertEqual(
            record["candidate_summaries"][0]["search_diagnostics"]["hard_relation_rejected_move_count"],
            0,
        )

    def test_coordinated_move_diagnostics_are_normalized_and_partitioned(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            input_path, candidate_path, verification_path = _fixture(root)
            candidate = json.loads(candidate_path.read_text(encoding="utf-8"))
            candidate["candidates"][0]["search_diagnostics"].update({
                "coordinated_proposed_move_count": 2,
                "coordinated_scored_move_count": 2,
                "coordinated_accepted_move_count": 1,
                "coordinated_rejected_move_count": 1,
                "coordinated_geometry_rejected_move_count": 0,
                "coordinated_hard_relation_rejected_move_count": 0,
                "coordinated_rejected_uphill_move_count": 1,
            })
            _write_json(candidate_path, candidate)
            verification = json.loads(verification_path.read_text(encoding="utf-8"))
            verification["candidate_sha256"] = hashlib.sha256(candidate_path.read_bytes()).hexdigest()
            _write_json(verification_path, verification)

            record = build_experiment_record(
                input_path,
                candidate_path,
                verification_path,
                experiment_id="coordinated-move-run",
                hypothesis="Preserve coordinated-move search diagnostics in the experiment record.",
            )

        diagnostics = record["candidate_summaries"][0]["search_diagnostics"]
        self.assertEqual(diagnostics["coordinated_proposed_move_count"], 2)
        self.assertEqual(diagnostics["coordinated_accepted_move_count"], 1)
        self.assertEqual(diagnostics["coordinated_rejected_move_count"], 1)

    def test_rejects_inconsistent_coordinated_move_diagnostics(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            input_path, candidate_path, verification_path = _fixture(root)
            candidate = json.loads(candidate_path.read_text(encoding="utf-8"))
            candidate["candidates"][0]["search_diagnostics"].update({
                "coordinated_proposed_move_count": 2,
                "coordinated_scored_move_count": 1,
                "coordinated_accepted_move_count": 1,
                "coordinated_rejected_move_count": 0,
                "coordinated_geometry_rejected_move_count": 0,
                "coordinated_hard_relation_rejected_move_count": 0,
                "coordinated_rejected_uphill_move_count": 0,
            })
            _write_json(candidate_path, candidate)
            verification = json.loads(verification_path.read_text(encoding="utf-8"))
            verification["candidate_sha256"] = hashlib.sha256(candidate_path.read_bytes()).hexdigest()
            _write_json(verification_path, verification)

            with self.assertRaisesRegex(ValueError, "coordinated-move diagnostic counters"):
                build_experiment_record(
                    input_path,
                    candidate_path,
                    verification_path,
                    experiment_id="invalid-coordinated-move-run",
                    hypothesis="Reject inconsistent coordinated-move diagnostic partitions.",
                )

    def test_v29_style_unknown_hard_gates_block_soft_guidance_promotion(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            input_path, candidate_path, verification_path = _fixture(root)
            input_data = json.loads(input_path.read_text(encoding="utf-8"))
            input_data["hard_rules"]["verified"] = False
            input_data["connectivity"]["verified"] = False
            input_data["constraints"]["unknown_hard_constraints"] = ["mechanical sign-off unresolved"]
            _write_json(input_path, input_data)
            candidate_data = json.loads(candidate_path.read_text(encoding="utf-8"))
            input_hash = hashlib.sha256(input_path.read_bytes()).hexdigest()
            candidate_data["problem_input_sha256"] = input_hash
            _write_json(candidate_path, candidate_data)
            verification_data = json.loads(verification_path.read_text(encoding="utf-8"))
            candidate_hash = hashlib.sha256(candidate_path.read_bytes()).hexdigest()
            verification_data.update({
                "input_sha256": input_hash,
                "candidate_sha256": candidate_hash,
                "candidate_result_input_sha256": input_hash,
            })
            verification_data["hard_rule_status"].update({
                "verified": False,
                "unknown_hard_constraint_count": 1,
                "feasible_candidate_count": 0,
            })
            _write_json(verification_path, verification_data)

            record = build_experiment_record(
                input_path,
                candidate_path,
                verification_path,
                experiment_id="blocked-run",
                hypothesis="Test that unresolved hard constraints block promotion.",
            )

        self.assertEqual(record["hard_gate"]["eligible_candidate_count"], 0)
        self.assertEqual(record["learning_policy"]["disposition"], "recorded_no_promotion")
        self.assertIn("unknown_hard_constraint:mechanical sign-off unresolved",
                      record["failure_reasons"])

    def test_records_geometric_failure_even_when_quality_ranking_marks_candidate_feasible(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            input_path, candidate_path, verification_path = _fixture(root)
            verification = json.loads(verification_path.read_text(encoding="utf-8"))
            verification["geometry"][0].update({
                "status": "geometric_checks_fail",
                "independent_geometry_violation_count": 1,
                "violations": [{"code": "courtyard_collision", "objects": ["hidden-id"]}],
            })
            verification["hard_rule_status"]["feasible_candidate_count"] = 0
            _write_json(verification_path, verification)
            verification["candidate_sha256"] = hashlib.sha256(candidate_path.read_bytes()).hexdigest()
            _write_json(verification_path, verification)

            record = build_experiment_record(
                input_path,
                candidate_path,
                verification_path,
                experiment_id="geometry-failure",
                hypothesis="Record the independent geometry failure.",
            )

        self.assertEqual(record["hard_gate"]["eligible_candidate_count"], 0)
        self.assertIn("independent_geometry_violation:courtyard_collision", record["failure_reasons"])
        self.assertEqual(record["learning_policy"]["disposition"], "recorded_no_promotion")

    def test_rejects_hash_mismatch_and_duplicate_output(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            input_path, candidate_path, verification_path = _fixture(root)
            verification = json.loads(verification_path.read_text(encoding="utf-8"))
            verification["candidate_sha256"] = "0" * 64
            _write_json(verification_path, verification)

            with self.assertRaisesRegex(ValueError, "bound to different candidate"):
                build_experiment_record(
                    input_path,
                    candidate_path,
                    verification_path,
                    experiment_id="bad-binding",
                    hypothesis="Mismatched verification must fail closed.",
                )

            verification["candidate_sha256"] = hashlib.sha256(candidate_path.read_bytes()).hexdigest()
            _write_json(verification_path, verification)
            output_path = root / "test-placement-experiment-immutable-record.json"
            record_experiment(
                input_path,
                candidate_path,
                verification_path,
                output_path,
                experiment_id="immutable-record",
                hypothesis="Record once and reject overwrites.",
            )
            summaries = list_experiments(root)
            with self.assertRaises(FileExistsError):
                record_experiment(
                    input_path,
                    candidate_path,
                    verification_path,
                    output_path,
                    experiment_id="immutable-record",
                    hypothesis="A second write cannot replace the first record.",
                )

        self.assertEqual(len(summaries), 1)
        self.assertEqual(summaries[0]["experiment_id"], "immutable-record")


if __name__ == "__main__":
    unittest.main()
