"""Tests for matched placement-pair evaluation and soft-note attribution."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tests.test_placement_cli import payload_from_problem
from tests.test_placement_engine import SOURCE_SHA
from tools.placement_cli import _read_problem_payload, run
from tools.placement_pair_evaluator import (
    _validated_search_diagnostics,
    _validate_relation_only_input_pair,
    _validate_surface_keepout_ablation_input_pair,
    _validate_search_budget_input_pair,
    _validate_soft_near_evidence_refinement,
    evaluate_optimizer_parameter_pair,
    evaluate_placement_pair,
    evaluate_search_budget_pair,
)
from tools.placement_verification import verify_candidate_set


def _write_json(path: Path, payload) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _build_pair(root: Path):
    baseline = payload_from_problem()
    baseline["problem_id"] = "paired-baseline"
    baseline["optimizer"].update({
        "candidate_count": 1,
        "iterations_per_candidate": 2,
        "random_seed": 53,
        "grid_step_mm": 0.5,
        "initial_grid_step_mm": 0.5,
        "edge_clearance_mm": 0,
        "relation_weight": 20,
    })
    baseline["functional_analysis"] = {
        "status": "derived",
        "source_id": "fixture.kicad_sch",
        "source_sha256": SOURCE_SHA,
        "source_schematic_sha256": SOURCE_SHA,
        "component_roles": [
            {"reference": item["reference"], "roles": []}
            for item in baseline["components"]
        ],
        "candidate_blocks": {"controller": []},
        "network_topology": {"component_count": len(baseline["components"]), "connected_net_count": 1},
        "limitations": [],
    }
    treatment = json.loads(json.dumps(baseline))
    treatment["problem_id"] = "paired-treatment"
    component_by_reference = {item["reference"]: item["component_id"] for item in treatment["components"]}
    treatment["constraints"]["relations"].append({
        "relation_id": "placement-note:fixture-note:U1:C1",
        "kind": "near",
        "components": [component_by_reference["U1"], component_by_reference["C1"]],
        "maximum_distance_mm": 2.0,
        "hard": False,
        "status": "observed",
        "evidence": {
            "status": "observed",
            "source_id": "fixture.kicad_sch",
            "locator": "placement note fixture-note",
            "sha256": SOURCE_SHA,
        },
        "rationale": ["Source schematic requests proximity."],
        "supporting_net_ids": [],
        "source_note": {"note_id": "fixture-note", "text": "Make sure C1 is close to U1"},
    })
    baseline_input = root / "baseline-input.json"
    treatment_input = root / "treatment-input.json"
    _write_json(baseline_input, baseline)
    _write_json(treatment_input, treatment)
    return baseline_input, treatment_input


class PlacementPairEvaluatorTests(unittest.TestCase):
    def test_surface_keepout_ablation_accepts_only_source_keepout_and_unknown_gate(self):
        baseline = payload_from_problem()
        baseline["schema_version"] = "pcb-placement-problem/1.6.0"
        baseline["problem_id"] = "keepout-control"
        baseline["constraints"]["fixed_mechanical_holes"] = []
        for index, center in enumerate(((10.0, 8.0), (20.0, 8.0), (20.0, 16.0), (10.0, 16.0)), start=1):
            baseline["constraints"]["fixed_mechanical_holes"].append({
                "hole_id": f"mounting-hole-{index}",
                "center_mm": list(center),
                "drill_diameter_mm": 2.75,
                "evidence": {
                    "status": "observed",
                    "source_id": "kicad-mechanical-geometry-source",
                    "locator": f"RP2040 source MH{index} non-plated mounting hole",
                    "sha256": SOURCE_SHA,
                },
            })
        treatment = json.loads(json.dumps(baseline))
        treatment["problem_id"] = "keepout-treatment"
        treatment["constraints"]["unknown_hard_constraints"] = [
            "The source two-layer design does not establish mounting-hole copper keepouts on internal layers of the four-layer target."
        ]
        for index, hole in enumerate(treatment["constraints"]["fixed_mechanical_holes"], start=1):
            hole["surface_copper_keepout_diameter_mm"] = 6.0
            hole["surface_copper_keepout_layers"] = ["F.Cu", "B.Cu"]
            hole["surface_copper_keepout_disallow"] = ["tracks", "vias", "pads", "copperpour", "footprints"]
            hole["surface_copper_keepout_placement_enabled"] = False
            hole["evidence"]["locator"] = f"RP2040 source MH{index} NPTH and outer-copper keepout"

        _validate_surface_keepout_ablation_input_pair(baseline, treatment)

        changed = json.loads(json.dumps(treatment))
        changed["components"][0]["allowed_rotations"] = [0]
        with self.assertRaisesRegex(ValueError, "differ outside"):
            _validate_surface_keepout_ablation_input_pair(baseline, changed)

        changed = json.loads(json.dumps(treatment))
        changed["constraints"]["fixed_mechanical_holes"][0]["surface_copper_keepout_layers"].append("In1.Cu")
        with self.assertRaisesRegex(ValueError, "authenticated source specification"):
            _validate_surface_keepout_ablation_input_pair(baseline, changed)

    def test_search_diagnostic_parser_preserves_legacy_and_coordinated_forms(self):
        legacy = {
            "proposed_move_count": 2,
            "geometry_rejected_move_count": 0,
            "scored_move_count": 2,
            "accepted_non_uphill_move_count": 2,
            "accepted_uphill_move_count": 0,
            "rejected_uphill_move_count": 0,
            "best_score_iteration": 2,
        }
        relation_aware = {**legacy, "hard_relation_rejected_move_count": 0}

        for diagnostics in (legacy, relation_aware):
            with self.subTest(counters=tuple(diagnostics)):
                normalized = _validated_search_diagnostics(
                    {"iteration": 2, "search_diagnostics": diagnostics},
                    "fixture",
                    41,
                )
                self.assertEqual(normalized["coordinated_proposed_move_count"], 0)

        coordinated = {
            **relation_aware,
            "coordinated_proposed_move_count": 1,
            "coordinated_scored_move_count": 1,
            "coordinated_accepted_move_count": 1,
            "coordinated_rejected_move_count": 0,
            "coordinated_geometry_rejected_move_count": 0,
            "coordinated_hard_relation_rejected_move_count": 0,
            "coordinated_rejected_uphill_move_count": 0,
        }
        normalized = _validated_search_diagnostics(
            {"iteration": 2, "search_diagnostics": coordinated},
            "fixture",
            41,
        )
        self.assertEqual(normalized["coordinated_proposed_move_count"], 1)
        self.assertEqual(normalized["coordinated_accepted_move_count"], 1)

    def test_relation_pair_accepts_only_source_bound_soft_near_net_evidence_narrowing(self):
        baseline = {
            "relation_id": "soft-near:U1:C1",
            "kind": "near",
            "components": ["c-u1", "c-c1"],
            "maximum_distance_mm": 7.0,
            "hard": False,
            "status": "derived",
            "evidence": {
                "status": "derived",
                "source_id": "fixture.kicad_sch",
                "locator": "shared schematic nets: +3V3, DATA; role: external_interface_candidate",
                "sha256": SOURCE_SHA,
            },
            "rationale": ["Prior spans shared signal and reference Nets."],
            "shared_net_ids": ["n-vcc", "n-data"],
            "supporting_net_ids": ["n-vcc", "n-data"],
        }
        treatment = json.loads(json.dumps(baseline))
        treatment["shared_net_ids"] = ["n-data"]
        treatment["supporting_net_ids"] = ["n-data"]
        treatment["evidence"]["locator"] = (
            "shared schematic nets: DATA; role: external_interface_candidate"
        )
        net_components = {
            "n-vcc": {"c-u1", "c-c1"},
            "n-data": {"c-u1", "c-c1"},
        }

        _validate_soft_near_evidence_refinement(
            baseline, treatment, "soft-near:U1:C1", SOURCE_SHA, net_components
        )
        invalid = json.loads(json.dumps(treatment))
        invalid["maximum_distance_mm"] = 0.0
        with self.assertRaisesRegex(ValueError, "placement semantics"):
            _validate_soft_near_evidence_refinement(
                baseline, invalid, "soft-near:U1:C1", SOURCE_SHA, net_components
            )
        invalid = json.loads(json.dumps(treatment))
        invalid["supporting_net_ids"] = ["n-missing"]
        invalid["shared_net_ids"] = ["n-missing"]
        with self.assertRaisesRegex(ValueError, "shared and supporting Net set"):
            _validate_soft_near_evidence_refinement(
                baseline, invalid, "soft-near:U1:C1", SOURCE_SHA, net_components
            )

    def test_compares_uniform_and_adaptive_search_under_equal_actual_budget(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            baseline = payload_from_problem()
            baseline["schema_version"] = "pcb-placement-problem/1.4.0"
            baseline["problem_id"] = "adaptive-search-budget"
            baseline["optimizer"].update({
                "candidate_count": 2,
                "iterations_per_candidate": 4,
                "random_seed": 41,
                "congestion_estimator": "rudy_density_v1",
                "congestion_min_box_dimension_mm": 0.25,
            })
            treatment = json.loads(json.dumps(baseline))
            treatment["optimizer"]["adaptive_search_batch_size"] = 1
            baseline_input = root / "baseline-input.json"
            treatment_input = root / "treatment-input.json"
            _write_json(baseline_input, baseline)
            _write_json(treatment_input, treatment)

            baseline_candidate_path = root / "baseline-candidates.json"
            treatment_candidate_path = root / "treatment-candidates.json"
            baseline_candidate_result = run(baseline_input)
            treatment_candidate_result = run(treatment_input)
            _write_json(baseline_candidate_path, baseline_candidate_result)
            _write_json(treatment_candidate_path, treatment_candidate_result)
            baseline_verification_path = root / "baseline-verification.json"
            treatment_verification_path = root / "treatment-verification.json"
            _write_json(
                baseline_verification_path,
                verify_candidate_set(baseline_input, baseline_candidate_path),
            )
            _write_json(
                treatment_verification_path,
                verify_candidate_set(treatment_input, treatment_candidate_path),
            )

            result = evaluate_search_budget_pair(
                baseline_input,
                baseline_candidate_path,
                baseline_verification_path,
                treatment_input,
                treatment_candidate_path,
                treatment_verification_path,
            )

            treatment_candidates = json.loads(treatment_candidate_path.read_text(encoding="utf-8"))
            treatment_candidates["search_budget"]["batches"][0]["proposal_count"] = 2
            _write_json(treatment_candidate_path, treatment_candidates)
            treatment_verification = json.loads(treatment_verification_path.read_text(encoding="utf-8"))
            treatment_hash = hashlib.sha256(treatment_candidate_path.read_bytes()).hexdigest()
            treatment_verification["candidate_sha256"] = treatment_hash
            _write_json(treatment_verification_path, treatment_verification)
            with self.assertRaisesRegex(ValueError, "adaptive batch"):
                evaluate_search_budget_pair(
                    baseline_input,
                    baseline_candidate_path,
                    baseline_verification_path,
                    treatment_input,
                    treatment_candidate_path,
                    treatment_verification_path,
                )

        self.assertEqual(result["changed_parameters"], ["adaptive_search_batch_size"])
        self.assertEqual(result["baseline"]["actual_steps"], 8)
        self.assertEqual(result["treatment"]["actual_steps"], 8)
        self.assertEqual(result["matched_seed_count"], 2)
        self.assertEqual(result["comparisons"][0]["baseline_actual_steps"], 4)
        self.assertEqual(sum(row["treatment_actual_steps"] for row in result["comparisons"]), 8)

    def test_compares_matched_seeds_across_equal_search_budgets(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            baseline = payload_from_problem()
            baseline["schema_version"] = "pcb-placement-problem/1.4.0"
            baseline["problem_id"] = "equal-search-budget"
            baseline["optimizer"].update({
                "candidate_count": 2,
                "iterations_per_candidate": 2,
                "random_seed": 41,
                "congestion_estimator": "rudy_density_v1",
                "congestion_min_box_dimension_mm": 0.25,
            })
            treatment = json.loads(json.dumps(baseline))
            treatment["optimizer"].update({
                "candidate_count": 1,
                "iterations_per_candidate": 4,
            })
            baseline_input = root / "baseline-input.json"
            treatment_input = root / "treatment-input.json"
            _write_json(baseline_input, baseline)
            _write_json(treatment_input, treatment)

            baseline_candidate_path = root / "baseline-candidates.json"
            treatment_candidate_path = root / "treatment-candidates.json"
            baseline_candidate_result = run(baseline_input)
            treatment_candidate_result = run(treatment_input)
            _write_json(baseline_candidate_path, baseline_candidate_result)
            _write_json(treatment_candidate_path, treatment_candidate_result)
            baseline_verification_path = root / "baseline-verification.json"
            treatment_verification_path = root / "treatment-verification.json"
            _write_json(
                baseline_verification_path,
                verify_candidate_set(baseline_input, baseline_candidate_path),
            )
            _write_json(
                treatment_verification_path,
                verify_candidate_set(treatment_input, treatment_candidate_path),
            )
            baseline_verification = json.loads(baseline_verification_path.read_text(encoding="utf-8"))
            treatment_verification = json.loads(treatment_verification_path.read_text(encoding="utf-8"))

            result = evaluate_search_budget_pair(
                baseline_input,
                baseline_candidate_path,
                baseline_verification_path,
                treatment_input,
                treatment_candidate_path,
                treatment_verification_path,
            )

        self.assertEqual(result["status"], "matched_seed_search_budget_evaluated")
        self.assertEqual(result["total_simulated_annealing_steps"], 4)
        self.assertEqual(result["matched_seed_count"], 1)
        self.assertEqual(result["baseline_unmatched_seed_count"], 1)
        self.assertEqual(result["treatment_unmatched_seed_count"], 0)
        self.assertEqual(result["candidate_pair_count"], 1)
        self.assertEqual(result["independent_geometry_feasible_candidate_count"]["baseline"], sum(
            item["status"] == "geometric_checks_pass"
            and item["independent_geometry_violation_count"] == 0
            for item in baseline_verification["geometry"]
        ))
        self.assertEqual(result["independent_geometry_feasible_candidate_count"]["treatment"], sum(
            item["status"] == "geometric_checks_pass"
            and item["independent_geometry_violation_count"] == 0
            for item in treatment_verification["geometry"]
        ))
        self.assertEqual(result["matched_seed_independent_geometry_feasible_candidate_count"], {
            "baseline": 1,
            "treatment": 1,
        })
        self.assertIn("weighted_hpwl_mm", result["comparisons"][0]["metric_deltas_treatment_minus_baseline"])
        baseline_candidate = next(
            row for row in baseline_candidate_result["candidates"]
            if row["candidate_id"] == result["comparisons"][0]["baseline_candidate_id"]
        )
        treatment_candidate = next(
            row for row in treatment_candidate_result["candidates"]
            if row["candidate_id"] == result["comparisons"][0]["treatment_candidate_id"]
        )
        self.assertAlmostEqual(
            result["comparisons"][0]["baseline_metrics_under_shared_objectives"]["coarse_channel_congestion"],
            baseline_candidate["objectives"]["coarse_channel_congestion"],
        )
        self.assertAlmostEqual(
            result["comparisons"][0]["treatment_metrics_under_shared_objectives"]["coarse_channel_congestion"],
            treatment_candidate["objectives"]["coarse_channel_congestion"],
        )

    def test_search_budget_pair_requires_equal_total_iterations(self):
        baseline = json.loads(json.dumps(payload_from_problem()))
        treatment = json.loads(json.dumps(baseline))
        treatment["optimizer"].update({
            "candidate_count": 1,
            "iterations_per_candidate": baseline["optimizer"]["iterations_per_candidate"] + 1,
        })
        baseline["optimizer"].update({"candidate_count": 2})
        _, baseline_config = _read_problem_payload(baseline)
        _, treatment_config = _read_problem_payload(treatment)

        with self.assertRaisesRegex(ValueError, "same total simulated-annealing step budget"):
            _validate_search_budget_input_pair(baseline, treatment, baseline_config, treatment_config)

    def test_search_budget_pair_rejects_changes_to_scoring_parameters(self):
        baseline = json.loads(json.dumps(payload_from_problem()))
        treatment = json.loads(json.dumps(baseline))
        baseline["optimizer"].update({"candidate_count": 2, "iterations_per_candidate": 2})
        treatment["optimizer"].update({
            "candidate_count": 1,
            "iterations_per_candidate": 4,
            "relation_weight": 5,
        })
        _, baseline_config = _read_problem_payload(baseline)
        _, treatment_config = _read_problem_payload(treatment)
        with self.assertRaisesRegex(ValueError, "change only candidate_count and iterations_per_candidate"):
            _validate_search_budget_input_pair(baseline, treatment, baseline_config, treatment_config)

    def test_search_budget_pair_rejects_candidate_seed_with_wrong_index(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            baseline = json.loads(json.dumps(payload_from_problem()))
            baseline["problem_id"] = "seed-index-binding"
            baseline["optimizer"].update({
                "candidate_count": 2,
                "iterations_per_candidate": 2,
                "random_seed": 41,
            })
            treatment = json.loads(json.dumps(baseline))
            treatment["optimizer"].update({
                "candidate_count": 1,
                "iterations_per_candidate": 4,
            })
            baseline_input = root / "baseline-input.json"
            treatment_input = root / "treatment-input.json"
            _write_json(baseline_input, baseline)
            _write_json(treatment_input, treatment)

            baseline_candidate_path = root / "baseline-candidates.json"
            treatment_candidate_path = root / "treatment-candidates.json"
            _write_json(baseline_candidate_path, run(baseline_input))
            treatment_candidates = run(treatment_input)
            treatment_candidates["candidates"][0]["seed"] += 104729
            _write_json(treatment_candidate_path, treatment_candidates)
            baseline_verification_path = root / "baseline-verification.json"
            treatment_verification_path = root / "treatment-verification.json"
            _write_json(
                baseline_verification_path,
                verify_candidate_set(baseline_input, baseline_candidate_path),
            )
            _write_json(
                treatment_verification_path,
                verify_candidate_set(treatment_input, treatment_candidate_path),
            )

            with self.assertRaisesRegex(ValueError, "seed does not identify a requested candidate index"):
                evaluate_search_budget_pair(
                    baseline_input,
                    baseline_candidate_path,
                    baseline_verification_path,
                    treatment_input,
                    treatment_candidate_path,
                    treatment_verification_path,
                )

    def test_search_budget_pair_rejects_input_mutation_during_model_loading(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            baseline = json.loads(json.dumps(payload_from_problem()))
            baseline["problem_id"] = "input-race-binding"
            baseline["optimizer"].update({
                "candidate_count": 2,
                "iterations_per_candidate": 2,
                "random_seed": 41,
            })
            treatment = json.loads(json.dumps(baseline))
            treatment["optimizer"].update({
                "candidate_count": 1,
                "iterations_per_candidate": 4,
            })
            baseline_input = root / "baseline-input.json"
            treatment_input = root / "treatment-input.json"
            _write_json(baseline_input, baseline)
            _write_json(treatment_input, treatment)

            baseline_candidate_path = root / "baseline-candidates.json"
            treatment_candidate_path = root / "treatment-candidates.json"
            _write_json(baseline_candidate_path, run(baseline_input))
            _write_json(treatment_candidate_path, run(treatment_input))
            baseline_verification_path = root / "baseline-verification.json"
            treatment_verification_path = root / "treatment-verification.json"
            _write_json(
                baseline_verification_path,
                verify_candidate_set(baseline_input, baseline_candidate_path),
            )
            _write_json(
                treatment_verification_path,
                verify_candidate_set(treatment_input, treatment_candidate_path),
            )

            original_read_problem_payload = _read_problem_payload
            parse_count = 0

            def parse_and_mutate(payload):
                nonlocal parse_count
                problem_and_config = original_read_problem_payload(payload)
                parse_count += 1
                if parse_count == 2:
                    treatment_input.write_text(
                        treatment_input.read_text(encoding="utf-8") + "\n",
                        encoding="utf-8",
                    )
                return problem_and_config

            with patch("tools.placement_pair_evaluator._read_problem_payload", side_effect=parse_and_mutate):
                with self.assertRaisesRegex(ValueError, "treatment input changed during paired evaluation"):
                    evaluate_search_budget_pair(
                        baseline_input,
                        baseline_candidate_path,
                        baseline_verification_path,
                        treatment_input,
                        treatment_candidate_path,
                        treatment_verification_path,
                    )

    def test_compares_same_seed_runs_and_reports_relation_distance_without_poses(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            baseline_input, treatment_input = _build_pair(root)
            baseline_result = run(baseline_input)
            treatment_result = run(treatment_input)
            baseline_candidate = root / "baseline-candidates.json"
            treatment_candidate = root / "treatment-candidates.json"
            _write_json(baseline_candidate, baseline_result)
            _write_json(treatment_candidate, treatment_result)
            baseline_verification = root / "baseline-verification.json"
            treatment_verification = root / "treatment-verification.json"
            _write_json(
                baseline_verification,
                verify_candidate_set(baseline_input, baseline_candidate),
            )
            _write_json(
                treatment_verification,
                verify_candidate_set(treatment_input, treatment_candidate),
            )

            result = evaluate_placement_pair(
                baseline_input,
                baseline_candidate,
                baseline_verification,
                treatment_input,
                treatment_candidate,
                treatment_verification,
            )

        self.assertEqual(result["status"], "matched_seed_pair_evaluated")
        self.assertEqual(result["added_soft_relation_ids"], ["placement-note:fixture-note:U1:C1"])
        self.assertEqual(result["candidate_pair_count"], 1)
        self.assertEqual(result["baseline"]["optimizer_parameters"]["relation_weight"], 20)
        comparison = result["comparisons"][0]
        self.assertEqual(comparison["seed"], 53)
        self.assertEqual(len(comparison["schematic_note_relation_comparisons"]), 1)
        self.assertIn("baseline_distance_mm", comparison["schematic_note_relation_comparisons"][0])
        serialized = json.dumps(result)
        self.assertNotIn("poses", serialized)
        self.assertNotIn("x_mm", serialized)

    def test_rejects_pair_with_optimizer_parameter_mismatch(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            baseline_input, treatment_input = _build_pair(root)
            treatment = json.loads(treatment_input.read_text(encoding="utf-8"))
            treatment["optimizer"]["relation_weight"] = 1.0
            _write_json(treatment_input, treatment)
            baseline_result = run(baseline_input)
            treatment_result = run(treatment_input)
            baseline_candidate = root / "baseline-candidates.json"
            treatment_candidate = root / "treatment-candidates.json"
            _write_json(baseline_candidate, baseline_result)
            _write_json(treatment_candidate, treatment_result)
            baseline_verification = root / "baseline-verification.json"
            treatment_verification = root / "treatment-verification.json"
            _write_json(baseline_verification, verify_candidate_set(baseline_input, baseline_candidate))
            _write_json(treatment_verification, verify_candidate_set(treatment_input, treatment_candidate))

            with self.assertRaisesRegex(ValueError, "differ outside relation inventory"):
                evaluate_placement_pair(
                    baseline_input,
                    baseline_candidate,
                    baseline_verification,
                    treatment_input,
                    treatment_candidate,
                    treatment_verification,
                )

    def test_relation_pair_accepts_removal_only_of_source_derived_soft_near_relations(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            _unused_baseline_path, note_input_path = _build_pair(root)
            baseline = json.loads(note_input_path.read_text(encoding="utf-8"))
            treatment = json.loads(json.dumps(baseline))
            component_by_reference = {
                item["reference"]: item["component_id"]
                for item in baseline["components"]
            }
            baseline["constraints"]["relations"].append({
                "relation_id": "soft-near:U1:C1",
                "kind": "near",
                "components": [component_by_reference["U1"], component_by_reference["C1"]],
                "maximum_distance_mm": 2.0,
                "hard": False,
                "status": "derived",
                "evidence": {
                    "status": "derived",
                    "source_id": "fixture.kicad_sch",
                "locator": "shared schematic nets: +3V3; role: external_interface_candidate",
                    "sha256": SOURCE_SHA,
                },
                "rationale": ["The test fixture carries a derived shared-Net proximity prior."],
                "shared_net_ids": ["n-vcc"],
                "supporting_net_ids": ["n-vcc"],
            })
            treatment["constraints"]["relations"] = [
                row for row in baseline["constraints"]["relations"]
                if row["relation_id"] != "soft-near:U1:C1"
            ]
            baseline_path = root / "relation-removal-baseline.json"
            treatment_path = root / "relation-removal-treatment.json"
            _write_json(baseline_path, baseline)
            _write_json(treatment_path, treatment)

            result = _validate_relation_only_input_pair(baseline, treatment)

            treatment["constraints"]["relations"].append(
                {**next(row for row in baseline["constraints"]["relations"]
                     if row["relation_id"] == "placement-note:fixture-note:U1:C1"),
                 "relation_id": "placement-note:bad-revision:U1:C1",
                 "evidence": {**next(row for row in baseline["constraints"]["relations"]
                     if row["relation_id"] == "placement-note:fixture-note:U1:C1")["evidence"],
                     "status": "derived"}}
            )
            with self.assertRaisesRegex(ValueError, "Added relation"):
                _validate_relation_only_input_pair(baseline, treatment)

        self.assertEqual(result["removed"], ["soft-near:U1:C1"])
        self.assertEqual(result["added"], [])
        self.assertEqual(result["refined"], [])

    def test_relation_pair_rejects_removal_of_user_note_or_unverified_near_relation(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            _unused_baseline_path, note_input_path = _build_pair(root)
            baseline = json.loads(note_input_path.read_text(encoding="utf-8"))
            treatment = json.loads(json.dumps(baseline))
            treatment["constraints"]["relations"] = []

            with self.assertRaisesRegex(ValueError, "supply/ground-only soft-near"):
                _validate_relation_only_input_pair(baseline, treatment)

    def test_compares_existing_soft_note_when_refined_from_centers_to_exact_pads(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            _unused_baseline, center_input = _build_pair(root)
            baseline = json.loads(center_input.read_text(encoding="utf-8"))
            treatment = json.loads(json.dumps(baseline))
            treatment["problem_id"] = "paired-refined"
            relation = treatment["constraints"]["relations"][0]
            relation["maximum_distance_mm"] = 0.0
            relation["shared_net_ids"] = ["n-vcc"]
            relation["supporting_net_ids"] = ["n-vcc"]
            relation["objective_weight"] = 3.0
            relation["pad_groups"] = [
                [["c-u1", "u1-1"]],
                [["c-c1", "c1-1"]],
            ]
            baseline_input = root / "center-input.json"
            baseline_candidate = root / "baseline-candidates.json"
            treatment_candidate = root / "treatment-candidates.json"
            _write_json(baseline_input, baseline)
            _write_json(center_input, baseline)
            treatment_input = root / "treatment-input.json"
            _write_json(treatment_input, treatment)
            _write_json(baseline_candidate, run(baseline_input))
            _write_json(treatment_candidate, run(treatment_input))
            baseline_verification = root / "baseline-verification.json"
            treatment_verification = root / "treatment-verification.json"
            _write_json(baseline_verification, verify_candidate_set(baseline_input, baseline_candidate))
            _write_json(treatment_verification, verify_candidate_set(treatment_input, treatment_candidate))

            result = evaluate_placement_pair(
                baseline_input,
                baseline_candidate,
                baseline_verification,
                treatment_input,
                treatment_candidate,
                treatment_verification,
            )

        self.assertEqual(result["added_soft_relation_ids"], [])
        self.assertEqual(result["refined_soft_relation_ids"], ["placement-note:fixture-note:U1:C1"])
        comparison = result["comparisons"][0]["schematic_note_relation_comparisons"][0]
        self.assertIsNotNone(comparison["baseline_distance_mm"])
        self.assertIsNotNone(comparison["treatment_distance_mm"])
        self.assertTrue(comparison["pad_anchored"])
        self.assertEqual(comparison["objective_weight"], 3.0)

    def test_relation_refinement_rejects_physical_pad_outside_supporting_net(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            _baseline_input, treatment_input = _build_pair(root)
            baseline = json.loads(treatment_input.read_text(encoding="utf-8"))
            treatment = json.loads(json.dumps(baseline))
            relation = treatment["constraints"]["relations"][0]
            relation["maximum_distance_mm"] = 0.0
            relation["supporting_net_ids"] = ["n-vcc"]
            relation["pad_groups"] = [
                [["c-u1", "u1-2"]],
                [["c-c1", "c1-1"]],
            ]
            _write_json(treatment_input, treatment)

            with self.assertRaisesRegex(ValueError, "outside its supporting Net"):
                _validate_relation_only_input_pair(baseline, treatment)

    def test_compares_relation_weight_runs_under_one_shared_objective_model(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            _baseline_input, note_input = _build_pair(root)
            note_payload = json.loads(note_input.read_text(encoding="utf-8"))
            baseline_payload = json.loads(json.dumps(note_payload))
            baseline_payload["schema_version"] = "pcb-placement-problem/1.4.0"
            note_payload["schema_version"] = "pcb-placement-problem/1.4.0"
            baseline_payload["optimizer"]["relation_weight"] = 1.0
            note_payload["optimizer"]["relation_weight"] = 5.0
            for payload in (baseline_payload, note_payload):
                payload["optimizer"].update({
                    "congestion_estimator": "rudy_density_v1",
                    "congestion_min_box_dimension_mm": 0.25,
                })
            baseline_input = root / "weight-one-input.json"
            treatment_input = root / "weight-five-input.json"
            _write_json(baseline_input, baseline_payload)
            _write_json(treatment_input, note_payload)
            baseline_candidate = root / "weight-one-candidates.json"
            treatment_candidate = root / "weight-five-candidates.json"
            baseline_candidates = run(baseline_input)
            treatment_candidates = run(treatment_input)
            _write_json(baseline_candidate, baseline_candidates)
            _write_json(treatment_candidate, treatment_candidates)
            baseline_verification = root / "weight-one-verification.json"
            treatment_verification = root / "weight-five-verification.json"
            _write_json(baseline_verification, verify_candidate_set(baseline_input, baseline_candidate))
            _write_json(treatment_verification, verify_candidate_set(treatment_input, treatment_candidate))

            result = evaluate_optimizer_parameter_pair(
                baseline_input,
                baseline_candidate,
                baseline_verification,
                treatment_input,
                treatment_candidate,
                treatment_verification,
            )

        self.assertEqual(result["changed_parameter"], "relation_weight")
        self.assertEqual(result["baseline"]["optimizer_parameters"]["relation_weight"], 1.0)
        self.assertEqual(result["treatment"]["optimizer_parameters"]["relation_weight"], 5.0)
        self.assertEqual(result["candidate_pair_count"], 1)
        self.assertEqual(len(result["comparisons"][0]["schematic_note_relation_comparisons"]), 1)
        baseline_candidate_row = baseline_candidates["candidates"][0]
        treatment_candidate_row = treatment_candidates["candidates"][0]
        comparison = result["comparisons"][0]
        self.assertAlmostEqual(
            comparison["baseline_metrics_under_shared_objectives"]["coarse_channel_congestion"],
            baseline_candidate_row["objectives"]["coarse_channel_congestion"],
        )
        self.assertAlmostEqual(
            comparison["treatment_metrics_under_shared_objectives"]["coarse_channel_congestion"],
            treatment_candidate_row["objectives"]["coarse_channel_congestion"],
        )
        serialized = json.dumps(result)
        self.assertNotIn('"poses":', serialized)
        self.assertNotIn("x_mm", serialized)

    def test_compares_congestion_weight_runs_under_the_selected_rudy_model(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            _baseline_input, shared_input = _build_pair(root)
            baseline_payload = json.loads(shared_input.read_text(encoding="utf-8"))
            treatment_payload = json.loads(json.dumps(baseline_payload))
            for payload in (baseline_payload, treatment_payload):
                payload["schema_version"] = "pcb-placement-problem/1.4.0"
                payload["optimizer"].update({
                    "congestion_estimator": "rudy_density_v1",
                    "congestion_min_box_dimension_mm": 0.25,
                })
            baseline_payload["optimizer"]["congestion_weight"] = 0.12
            treatment_payload["optimizer"]["congestion_weight"] = 0.48
            baseline_input = root / "congestion-weight-012-input.json"
            treatment_input = root / "congestion-weight-048-input.json"
            _write_json(baseline_input, baseline_payload)
            _write_json(treatment_input, treatment_payload)

            baseline_candidates = run(baseline_input)
            treatment_candidates = run(treatment_input)
            baseline_candidate_path = root / "congestion-weight-012-candidates.json"
            treatment_candidate_path = root / "congestion-weight-048-candidates.json"
            _write_json(baseline_candidate_path, baseline_candidates)
            _write_json(treatment_candidate_path, treatment_candidates)
            baseline_verification_path = root / "congestion-weight-012-verification.json"
            treatment_verification_path = root / "congestion-weight-048-verification.json"
            _write_json(
                baseline_verification_path,
                verify_candidate_set(baseline_input, baseline_candidate_path),
            )
            _write_json(
                treatment_verification_path,
                verify_candidate_set(treatment_input, treatment_candidate_path),
            )

            result = evaluate_optimizer_parameter_pair(
                baseline_input,
                baseline_candidate_path,
                baseline_verification_path,
                treatment_input,
                treatment_candidate_path,
                treatment_verification_path,
                changed_parameter="congestion_weight",
            )

        self.assertEqual(result["changed_parameter"], "congestion_weight")
        self.assertEqual(result["baseline"]["optimizer_parameters"]["congestion_weight"], 0.12)
        self.assertEqual(result["treatment"]["optimizer_parameters"]["congestion_weight"], 0.48)
        comparison = result["comparisons"][0]
        self.assertAlmostEqual(
            comparison["baseline_metrics_under_shared_objectives"]["coarse_channel_congestion"],
            baseline_candidates["candidates"][0]["objectives"]["coarse_channel_congestion"],
        )
        self.assertAlmostEqual(
            comparison["treatment_metrics_under_shared_objectives"]["coarse_channel_congestion"],
            treatment_candidates["candidates"][0]["objectives"]["coarse_channel_congestion"],
        )

    def test_compares_initial_temperature_runs_and_reports_search_diagnostics(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            baseline = json.loads(json.dumps(payload_from_problem()))
            baseline["schema_version"] = "pcb-placement-problem/1.4.0"
            baseline["problem_id"] = "temperature-parameter-pair"
            baseline["optimizer"].update({
                "candidate_count": 1,
                "iterations_per_candidate": 24,
                "random_seed": 73,
                "congestion_estimator": "rudy_density_v1",
                "congestion_min_box_dimension_mm": 0.25,
                "initial_temperature": 0.2,
            })
            treatment = json.loads(json.dumps(baseline))
            treatment["optimizer"]["initial_temperature"] = 2.0
            baseline_input = root / "temperature-020-input.json"
            treatment_input = root / "temperature-200-input.json"
            _write_json(baseline_input, baseline)
            _write_json(treatment_input, treatment)

            baseline_candidates = run(baseline_input)
            treatment_candidates = run(treatment_input)
            baseline_candidate_path = root / "temperature-020-candidates.json"
            treatment_candidate_path = root / "temperature-200-candidates.json"
            _write_json(baseline_candidate_path, baseline_candidates)
            _write_json(treatment_candidate_path, treatment_candidates)
            baseline_verification_path = root / "temperature-020-verification.json"
            treatment_verification_path = root / "temperature-200-verification.json"
            _write_json(
                baseline_verification_path,
                verify_candidate_set(baseline_input, baseline_candidate_path),
            )
            _write_json(
                treatment_verification_path,
                verify_candidate_set(treatment_input, treatment_candidate_path),
            )

            result = evaluate_optimizer_parameter_pair(
                baseline_input,
                baseline_candidate_path,
                baseline_verification_path,
                treatment_input,
                treatment_candidate_path,
                treatment_verification_path,
                changed_parameter="initial_temperature",
            )

        self.assertEqual(result["changed_parameter"], "initial_temperature")
        comparison = result["comparisons"][0]
        self.assertEqual(comparison["baseline_search_diagnostics"]["proposed_move_count"], 24)
        self.assertEqual(comparison["treatment_search_diagnostics"]["proposed_move_count"], 24)
        for diagnostics in (
            comparison["baseline_search_diagnostics"],
            comparison["treatment_search_diagnostics"],
        ):
            self.assertEqual(
                diagnostics["proposed_move_count"],
                diagnostics["geometry_rejected_move_count"]
                + diagnostics["hard_relation_rejected_move_count"]
                + diagnostics["scored_move_count"],
            )

    def test_parameter_pair_rejects_a_second_input_difference(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            _baseline_input, note_input = _build_pair(root)
            baseline_payload = json.loads(note_input.read_text(encoding="utf-8"))
            treatment_payload = json.loads(json.dumps(baseline_payload))
            baseline_payload["optimizer"]["relation_weight"] = 1.0
            treatment_payload["optimizer"]["relation_weight"] = 5.0
            treatment_payload["edge_clearance_mm"] = 0.25
            baseline_input = root / "baseline-input.json"
            treatment_input = root / "treatment-input.json"
            _write_json(baseline_input, baseline_payload)
            _write_json(treatment_input, treatment_payload)
            baseline_candidate = root / "baseline-candidates.json"
            treatment_candidate = root / "treatment-candidates.json"
            _write_json(baseline_candidate, run(baseline_input))
            _write_json(treatment_candidate, run(treatment_input))
            baseline_verification = root / "baseline-verification.json"
            treatment_verification = root / "treatment-verification.json"
            _write_json(baseline_verification, verify_candidate_set(baseline_input, baseline_candidate))
            _write_json(treatment_verification, verify_candidate_set(treatment_input, treatment_candidate))

            with self.assertRaisesRegex(ValueError, "outside the optimizer settings"):
                evaluate_optimizer_parameter_pair(
                    baseline_input,
                    baseline_candidate,
                    baseline_verification,
                    treatment_input,
                    treatment_candidate,
                    treatment_verification,
                )


if __name__ == "__main__":
    unittest.main()
