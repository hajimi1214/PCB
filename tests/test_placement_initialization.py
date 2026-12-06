"""Independent regression checks for autonomous constructive relation prefixes."""
from __future__ import annotations

from dataclasses import replace
from itertools import product
import math
import unittest

from tests.test_placement_engine import hard_near_group_problem
from tools.placement_engine import (
    Evidence, OptimizerConfig, Pose, _construct_initial, _single_pose_violations,
    hard_violations, optimize_placement,
)
from tools.placement_evaluator import compare_candidate_quality
from tools.placement_verifier import verify_candidate_geometry


def autonomous_problem():
    # The fixture's separate feasibility witness is deliberately discarded.
    problem, _ = hard_near_group_problem()
    assert all(component.fixed_pose is None for component in problem.components if not component.locked)
    return problem


def config(seed=83, pitch=0.5, **kwargs):
    return OptimizerConfig(
        candidate_count=kwargs.pop("candidate_count", 1),
        iterations_per_candidate=kwargs.pop("iterations_per_candidate", 24),
        grid_step_mm=pitch, initial_grid_step_mm=pitch,
        edge_clearance_mm=0, random_seed=seed,
        coordinated_move_probability=0.8, **kwargs,
    )


class AutonomousInitializationIndependentTests(unittest.TestCase):
    def assert_independently_verified(self, problem, result, settings):
        self.assertGreater(result["candidate_count"], 0, result["failed_starts"])
        quality = compare_candidate_quality(problem, result["candidates"], settings)
        by_id = {item["candidate_id"]: item for item in quality["candidates"]}
        for candidate in result["candidates"]:
            poses = {key: Pose(**value) for key, value in candidate["poses"].items()}
            self.assertEqual(hard_violations(problem, poses, settings.edge_clearance_mm), ())
            self.assertTrue(candidate["feasible"])
            self.assertEqual(candidate["hard_violation_count"], 0)
            geometry = verify_candidate_geometry(
                problem, candidate, edge_clearance_mm=settings.edge_clearance_mm,
            )
            self.assertEqual(geometry["status"], "geometric_checks_pass")
            self.assertEqual(geometry["independent_geometry_violation_count"], 0)
            for metric, value in candidate["objectives"].items():
                self.assertAlmostEqual(value, by_id[candidate["candidate_id"]][metric], places=9)
            for component in problem.components:
                if component.locked:
                    self.assertEqual(poses[component.component_id], component.fixed_pose)

    def test_public_optimizer_builds_without_movable_poses_at_two_grid_pitches(self):
        for seed, pitch in product((47, 83, 137), (0.5, 0.25)):
            with self.subTest(seed=seed, pitch=pitch):
                problem = autonomous_problem()
                settings = config(seed, pitch)
                self.assert_independently_verified(problem, optimize_placement(problem, settings), settings)

    def test_public_optimizer_generates_multiple_independently_checked_candidates(self):
        problem = autonomous_problem()
        settings = config(candidate_count=3)
        result = optimize_placement(problem, settings)
        self.assertEqual(result["candidate_count"], 3, result["failed_starts"])
        self.assert_independently_verified(problem, result, settings)

    def test_near_prefix_predicate_matches_independent_pairwise_oracle(self):
        problem = autonomous_problem()
        relation = problem.relations[0]
        component = next(item for item in problem.components if item.component_id == "c-b")
        locations = ((1, 1), (2, 1), (3, 2), (5, 1))
        for left_xy, right_xy in product(locations, repeat=2):
            left = Pose(*left_xy, 0, "top")
            right = Pose(*right_xy, 0, "top")
            expected = math.dist(left_xy, right_xy) > relation.maximum_distance_mm + 1e-9
            incremental = _single_pose_violations(
                problem, component, right, {"c-a": left}, {}, 0,
            )
            self.assertEqual(any(item.code == "hard_near_relation" for item in incremental), expected)
            partial = hard_violations(problem, {"c-a": left, "c-b": right}, 0, require_complete=False)
            self.assertEqual(any(item.code == "hard_near_relation" for item in partial), expected)
            if expected:
                for third_xy in locations:
                    completed = hard_violations(problem, {
                        "c-a": left, "c-b": right, "c-c": Pose(*third_xy, 0, "top"),
                    }, 0, require_complete=False)
                    self.assertTrue(any(item.code == "hard_near_relation" for item in completed))

    def test_same_side_prefix_predicate_matches_independent_oracle(self):
        problem = autonomous_problem()
        problem = replace(problem, relations=(replace(problem.relations[0], kind="same_side"),))
        component = replace(problem.components[1], side="fixed")
        for left_side, right_side in product(("top", "bottom"), repeat=2):
            left, right = Pose(1, 1, 0, left_side), Pose(4, 1, 0, right_side)
            expected = left_side != right_side
            incremental = _single_pose_violations(problem, component, right, {"c-a": left}, {}, 0)
            self.assertEqual(any(item.code == "hard_side_relation" for item in incremental), expected)
            for final_side in ("top", "bottom"):
                partial = hard_violations(problem, {
                    "c-a": left, "c-b": right, "c-c": Pose(7, 1, 0, final_side),
                }, 0, require_complete=False)
                if expected:
                    self.assertTrue(any(item.code == "hard_side_relation" for item in partial))

    def test_already_invalid_placed_pair_blocks_third_member(self):
        problem = autonomous_problem()
        component = problem.components[2]
        # The proposed member is near A but cannot repair the existing A/B pair.
        incremental = _single_pose_violations(problem, component, Pose(2, 2, 0, "top"), {
            "c-a": Pose(1, 1, 0, "top"), "c-b": Pose(9, 1, 0, "top"),
        }, {}, 0)
        self.assertIn("hard_near_relation", {item.code for item in incremental})

    def test_impossible_near_constraint_stays_infeasible(self):
        problem = autonomous_problem()
        problem = replace(problem, relations=(replace(problem.relations[0], maximum_distance_mm=0),))
        result = optimize_placement(problem, config(iterations_per_candidate=1))
        self.assertEqual(result["status"], "infeasible")
        self.assertEqual(result["candidate_count"], 0)
        self.assertTrue(result["failed_starts"])

    def test_locked_subset_cannot_defer_contradiction_until_missing_member(self):
        problem = autonomous_problem()
        problem = replace(problem, components=tuple(
            replace(item, locked=True, fixed_pose=Pose(1 if item.component_id == "c-a" else 8, 1, 0, "top"))
            if item.component_id in {"c-a", "c-b"} else item
            for item in problem.components
        ))
        poses, failure = _construct_initial(problem, config(iterations_per_candidate=1), 83, 0)
        self.assertIsNone(poses)
        self.assertIn("hard_near_relation", failure)

    def test_cross_relation_checks_members_outside_primary_group(self):
        problem = autonomous_problem()
        outside = replace(problem.relations[0], relation_id="cross-to-locked",
                          components=("c-b", "c-c", "c-d"), maximum_distance_mm=2)
        problem = replace(problem, relations=(*problem.relations, outside))
        incremental = _single_pose_violations(problem, problem.components[1], Pose(3, 2, 0, "top"), {
            "c-a": Pose(1.5, 2, 0, "top"), "c-d": problem.components[3].fixed_pose,
        }, {}, 0)
        violations = [item for item in incremental if item.code == "hard_near_relation"]
        self.assertEqual([item.objects for item in violations], [("cross-to-locked",)])

    def test_unknown_hard_relation_still_blocks_even_exploratory_generation(self):
        problem = autonomous_problem()
        unknown = Evidence("unknown", "unresolved-relative-rule", "independent fixture")
        problem = replace(problem, relations=(replace(problem.relations[0], status="unknown", evidence=unknown),))
        for exploratory in (False, True):
            result = optimize_placement(problem, config(iterations_per_candidate=1, exploratory_only=exploratory))
            self.assertEqual(result["candidate_count"], 0)
            self.assertIn("unknown_hard_relation", result["failed_starts"][0]["reason"])

    def test_unknown_hard_constraint_blocks_or_marks_every_candidate_infeasible(self):
        problem = replace(autonomous_problem(), unknown_hard_constraints=("unresolved enclosure access",))
        with self.assertRaisesRegex(ValueError, "Unknown hard constraints"):
            optimize_placement(problem, config(iterations_per_candidate=1))
        result = optimize_placement(problem, config(iterations_per_candidate=1, exploratory_only=True))
        self.assertGreater(result["candidate_count"], 0)
        self.assertEqual(result["feasible_candidate_count"], 0)
        for candidate in result["candidates"]:
            self.assertFalse(candidate["feasible"])
            self.assertIn("unknown_hard_constraint", {item["code"] for item in candidate["violations"]})

    def test_unsigned_hard_rule_gate_cannot_be_promoted_by_good_geometry(self):
        problem = replace(autonomous_problem(), hard_rules_verified=False)
        with self.assertRaisesRegex(ValueError, "Hard mechanical"):
            optimize_placement(problem, config(iterations_per_candidate=1))
        result = optimize_placement(problem, config(iterations_per_candidate=1, exploratory_only=True))
        self.assertGreater(result["candidate_count"], 0)
        self.assertEqual(result["feasible_candidate_count"], 0)
        for candidate in result["candidates"]:
            self.assertIn("unverified_hard_rules", {item["code"] for item in candidate["violations"]})
            self.assertEqual(verify_candidate_geometry(problem, candidate, edge_clearance_mm=0)["status"],
                             "geometric_checks_pass")


if __name__ == "__main__":
    unittest.main()
