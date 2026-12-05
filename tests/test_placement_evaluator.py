"""Independent objective recomputation and candidate comparison tests."""
from __future__ import annotations

import math
import unittest
from dataclasses import replace

from tests.test_placement_engine import evidence, test_problem
from tools.placement_engine import DifferentialPair, OptimizerConfig, Pose, Relation, optimize_placement, score_candidate
from tools.placement_evaluator import (
    _assign_fractional_rank_scores,
    _assign_pareto_fronts,
    compare_candidate_quality,
    evaluate_candidate_quality,
)


class PlacementEvaluatorTests(unittest.TestCase):
    def test_quality_evaluator_rejects_pose_values_that_require_coercion(self):
        problem = test_problem()
        valid = {
            "poses": {
                "c-u1": {"x_mm": 1, "y_mm": 1, "rotation": 0, "side": "top"},
                "c-c1": {"x_mm": 9, "y_mm": 1, "rotation": 0, "side": "top"},
                "c-r1": {"x_mm": 1, "y_mm": 11, "rotation": 0, "side": "top"},
                "c-j1": {"x_mm": 18, "y_mm": 10, "rotation": 0, "side": "top"},
            },
        }
        invalid_values = (
            ("rotation", 0.5),
            ("rotation", True),
            ("rotation", "0"),
            ("x_mm", True),
            ("y_mm", "1"),
            ("side", None),
        )

        for field, value in invalid_values:
            with self.subTest(field=field, value=value):
                candidate = {
                    "poses": {key: dict(row) for key, row in valid["poses"].items()},
                }
                candidate["poses"]["c-u1"][field] = value

                with self.assertRaises(ValueError):
                    evaluate_candidate_quality(problem, candidate)

    def test_quality_metrics_match_independent_public_engine_metrics(self):
        problem = test_problem()
        config = OptimizerConfig(candidate_count=1, iterations_per_candidate=1, random_seed=19)
        result = optimize_placement(problem, config)
        candidate = result["candidates"][0]

        independent = evaluate_candidate_quality(problem, candidate)
        engine_score, _ = score_candidate(
            problem,
            {
                component_id: Pose(row["x_mm"], row["y_mm"], row["rotation"], row["side"])
                for component_id, row in candidate["poses"].items()
            },
            config,
        )

        self.assertAlmostEqual(
            independent["total_hpwl_mm"],
            engine_score.objective_vector["total_hpwl_mm"],
        )
        self.assertAlmostEqual(
            independent["weighted_hpwl_mm"],
            engine_score.objective_vector["weighted_hpwl_mm"],
        )
        self.assertAlmostEqual(
            independent["functional_cluster_dispersion_mm"],
            engine_score.objective_vector["functional_cluster_dispersion_mm"],
        )
        self.assertAlmostEqual(
            independent["occupied_area_ratio"],
            engine_score.objective_vector["occupied_area_ratio"],
        )
        for objective in (
            "soft_relation_excess_distance_mm",
            "soft_side_mismatch_count",
            "coarse_channel_congestion",
            "edge_access_cost",
        ):
            self.assertAlmostEqual(
                independent[objective],
                engine_score.objective_vector[objective],
            )

    def test_rudy_congestion_independent_evaluator_matches_engine(self):
        problem = test_problem()
        config = OptimizerConfig(
            candidate_count=1,
            iterations_per_candidate=1,
            random_seed=29,
            congestion_estimator="rudy_density_v1",
            congestion_min_box_dimension_mm=0.25,
        )
        result = optimize_placement(problem, config)
        candidate = result["candidates"][0]
        poses = {
            component_id: Pose(row["x_mm"], row["y_mm"], row["rotation"], row["side"])
            for component_id, row in candidate["poses"].items()
        }
        engine_score, _ = score_candidate(problem, poses, config)

        independent = evaluate_candidate_quality(problem, candidate, config)

        self.assertEqual(independent["congestion_estimator"], "rudy_density_v1")
        self.assertAlmostEqual(
            independent["coarse_channel_congestion"],
            engine_score.objective_vector["coarse_channel_congestion"],
        )

    def test_quality_evaluator_recomputes_supply_pad_relation_distance(self):
        problem = test_problem()
        relation = Relation(
            "c1-vcc-to-u1-vcc",
            "near",
            ("c-c1", "c-u1"),
            0,
            False,
            "derived",
            evidence("derived", "schematic-supply-pin-map"),
            supporting_net_ids=("n-vcc",),
            pad_groups=((
                ("c-c1", "c1-1"),
            ), (
                ("c-u1", "u1-1"),
            )),
        )
        problem = replace(problem, relations=(relation,))
        candidate = {"poses": {
            "c-u1": {"x_mm": 5, "y_mm": 5, "rotation": 0, "side": "top"},
            "c-c1": {"x_mm": 10.5, "y_mm": 5, "rotation": 0, "side": "top"},
            "c-r1": {"x_mm": 5, "y_mm": 13, "rotation": 0, "side": "top"},
            "c-j1": {"x_mm": 18, "y_mm": 10, "rotation": 0, "side": "top"},
        }}

        evaluated = evaluate_candidate_quality(problem, candidate)

        self.assertAlmostEqual(
            evaluated["soft_relation_excess_distance_mm"], math.hypot(5.25, 0.5)
        )
        self.assertEqual(evaluated["soft_relation_metrics"][0]["relation_id"], relation.relation_id)
        self.assertAlmostEqual(
            evaluated["soft_relation_metrics"][0]["distance_mm"], math.hypot(5.25, 0.5)
        )
        self.assertTrue(evaluated["soft_relation_metrics"][0]["pad_anchored"])

    def test_relation_specific_objective_weight_scales_aggregate_but_preserves_raw_distance(self):
        problem = test_problem()
        relation = Relation(
            "usb-series-pad-note",
            "near",
            ("c-c1", "c-u1"),
            6,
            False,
            "observed",
            evidence("observed", "source-schematic-note"),
            objective_weight=5.0,
        )
        problem = replace(problem, relations=(relation,))
        candidate = {"poses": {
            "c-u1": {"x_mm": 5, "y_mm": 5, "rotation": 0, "side": "top"},
            "c-c1": {"x_mm": 18, "y_mm": 5, "rotation": 0, "side": "top"},
            "c-r1": {"x_mm": 5, "y_mm": 13, "rotation": 0, "side": "top"},
            "c-j1": {"x_mm": 18, "y_mm": 10, "rotation": 0, "side": "top"},
        }}

        evaluated = evaluate_candidate_quality(problem, candidate)

        self.assertAlmostEqual(evaluated["soft_relation_excess_distance_mm"], 35.0)
        self.assertAlmostEqual(evaluated["soft_relation_metrics"][0]["distance_mm"], 13.0)
        self.assertEqual(evaluated["soft_relation_metrics"][0]["objective_weight"], 5.0)

    def test_differential_pair_imbalance_is_independently_recomputed(self):
        pair = DifferentialPair(
            "pair-fixture",
            "n-vcc",
            "n-conn",
            0.8,
            0.15,
            "derived",
            evidence("derived", "schematic-pair-mapping"),
            evidence("observed", "kicad-netclass"),
        )
        problem = replace(test_problem(), differential_pairs=(pair,))
        config = OptimizerConfig(candidate_count=1, iterations_per_candidate=1, random_seed=19)
        result = optimize_placement(problem, config)
        candidate = result["candidates"][0]
        independent = evaluate_candidate_quality(problem, candidate)
        engine_score, _ = score_candidate(
            problem,
            {
                component_id: Pose(row["x_mm"], row["y_mm"], row["rotation"], row["side"])
                for component_id, row in candidate["poses"].items()
            },
            config,
        )

        self.assertAlmostEqual(
            independent["differential_pair_hpwl_imbalance_mm"],
            engine_score.objective_vector["differential_pair_hpwl_imbalance_mm"],
        )
        self.assertEqual(independent["differential_pairs"][0]["trace_width_mm"], 0.8)
        self.assertEqual(independent["differential_pairs"][0]["trace_gap_mm"], 0.15)

    def test_infeasible_candidates_stay_infeasible_when_ranked(self):
        problem = replace(
            test_problem(),
            hard_rules_verified=False,
            hard_rules_evidence=evidence("unknown", "rule-source"),
            unknown_hard_constraints=("routing class rule remains unresolved",),
        )
        result = optimize_placement(
            problem,
            OptimizerConfig(
                candidate_count=2,
                iterations_per_candidate=2,
                random_seed=23,
                exploratory_only=True,
            ),
        )
        comparison = compare_candidate_quality(problem, result["candidates"])

        self.assertEqual(comparison["candidate_count"], 2)
        self.assertEqual(comparison["feasible_candidate_count"], 0)
        self.assertGreaterEqual(comparison["pareto_optimal_candidate_count"], 1)
        self.assertEqual(
            sorted(item["relative_rank"] for item in comparison["candidates"]),
            [1, 2],
        )
        self.assertTrue(all(not item["feasible"] for item in comparison["candidates"]))

    def test_pareto_ranking_preserves_tradeoffs_and_removes_dominated_candidates(self):
        def candidate(candidate_id, *, weighted_hpwl, congestion, occupancy, scale):
            return {
                "candidate_id": candidate_id,
                "feasible": True,
                "optimizer_hard_violation_count": 0,
                "weighted_hpwl_mm": weighted_hpwl,
                "total_hpwl_mm": weighted_hpwl,
                "differential_pair_hpwl_imbalance_mm": scale,
                "functional_cluster_dispersion_mm": scale,
                "soft_relation_excess_distance_mm": scale,
                "soft_side_mismatch_count": float(scale > 1),
                "coarse_channel_congestion": congestion,
                "occupied_area_ratio": occupancy,
                "edge_access_cost": scale,
            }

        low_hpwl = candidate(
            "low-hpwl", weighted_hpwl=10, congestion=10, occupancy=0.3, scale=1
        )
        low_congestion = candidate(
            "low-congestion", weighted_hpwl=11, congestion=2, occupancy=0.4, scale=2
        )
        dominated = candidate(
            "dominated", weighted_hpwl=12, congestion=12, occupancy=0.5, scale=3
        )
        candidates = [low_hpwl, low_congestion, dominated]

        _assign_pareto_fronts(candidates)
        _assign_fractional_rank_scores(candidates)

        self.assertEqual(low_hpwl["pareto_front"], 1)
        self.assertEqual(low_congestion["pareto_front"], 1)
        self.assertTrue(low_hpwl["is_pareto_optimal"])
        self.assertTrue(low_congestion["is_pareto_optimal"])
        self.assertEqual(dominated["pareto_front"], 2)
        self.assertFalse(dominated["is_pareto_optimal"])
        self.assertAlmostEqual(low_hpwl["fractional_rank_score"], 1 / 9)
        self.assertAlmostEqual(low_congestion["fractional_rank_score"], 8 / 9)
        self.assertAlmostEqual(dominated["fractional_rank_score"], 0.0)

    def test_fractional_rank_compromise_uses_normalized_objective_order_and_ties(self):
        def candidate(candidate_id, weighted_hpwl, congestion):
            return {
                "candidate_id": candidate_id,
                "feasible": True,
                "optimizer_hard_violation_count": 0,
                "weighted_hpwl_mm": weighted_hpwl,
                "total_hpwl_mm": weighted_hpwl,
                "differential_pair_hpwl_imbalance_mm": 5.0,
                "functional_cluster_dispersion_mm": 5.0,
                "soft_relation_excess_distance_mm": 5.0,
                "soft_side_mismatch_count": 5.0,
                "coarse_channel_congestion": congestion,
                "occupied_area_ratio": 5.0,
                "edge_access_cost": 5.0,
            }

        candidates = [
            candidate("low-hpwl", 10.0, 10.0),
            candidate("low-congestion", 11.0, 2.0),
            candidate("dominated", 12.0, 12.0),
        ]
        _assign_pareto_fronts(candidates)
        _assign_fractional_rank_scores(candidates)

        self.assertAlmostEqual(candidates[0]["fractional_rank_score"], 4 / 9)
        self.assertAlmostEqual(candidates[1]["fractional_rank_score"], 5 / 9)
        self.assertAlmostEqual(candidates[2]["fractional_rank_score"], 0.0)


if __name__ == "__main__":
    unittest.main()
