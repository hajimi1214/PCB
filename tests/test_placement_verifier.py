"""Independent geometry verifier tests using the normalized challenge model."""
from __future__ import annotations

import unittest

from tests.test_placement_engine import (
    board_edge_datum_problem,
    bound_mounting_hole_problem,
    evidence,
    pad_clearance_poses,
    pad_clearance_problem,
    test_problem,
    through_hole_rule_problem,
)
from tools.placement_engine import FixedMechanicalHole, Point, Pose, Relation, hard_violations
from tools.placement_verifier import verify_candidate_geometry


SURFACE_COPPER_KEEP_OUT_LAYERS = ("F.Cu", "B.Cu")
SURFACE_COPPER_KEEP_OUT_DISALLOW = ("tracks", "vias", "pads", "copperpour", "footprints")


def candidate_with_poses(poses):
    return {
        "candidate_id": "independent-verifier-fixture",
        "poses": {
            component_id: {
                "x_mm": pose[0],
                "y_mm": pose[1],
                "rotation": pose[2],
                "side": pose[3],
            }
            for component_id, pose in poses.items()
        },
    }


class PlacementVerifierTests(unittest.TestCase):
    def test_independent_checker_enforces_sourced_through_hole_minimum(self):
        poses={
            "c-u1":(1,1,0,"top"),"c-c1":(8,3,0,"top"),
            "c-r1":(15,3,0,"top"),"c-j1":(18,9,0,"top"),
        }

        below=verify_candidate_geometry(
            through_hole_rule_problem(0.249),candidate_with_poses(poses),edge_clearance_mm=0)
        equal=verify_candidate_geometry(
            through_hole_rule_problem(0.25),candidate_with_poses(poses),edge_clearance_mm=0)

        self.assertTrue(any(item["code"]=="through_hole_diameter"
                            and item["objects"]==["c-u1","u1-1"] for item in below["violations"]))
        self.assertFalse(any(item["code"] in {"through_hole_diameter","unknown_through_hole_diameter"}
                             for item in equal["violations"]))

    def test_independent_checker_locks_and_deduplicates_bound_source_hole(self):
        problem = bound_mounting_hole_problem()
        candidate = candidate_with_poses({
            "c-u1": (1, 1, 0, "top"),
            "c-c1": (6.5, 3, 0, "top"),
            "c-r1": (14, 4, 0, "top"),
            "c-j1": (18, 9, 0, "top"),
            "c-mh1": (8, 5, 0, "top"),
        })

        result = verify_candidate_geometry(problem, candidate, edge_clearance_mm=0)
        bound_pad_clearance = [
            violation for violation in result["violations"]
            if violation["code"] == "hole_to_copper_clearance"
            and violation["objects"][0] == "mounting-hole-1"
            and violation["objects"][2] == "c-c1"
        ]

        self.assertEqual(
            {item["objects"][3] for item in bound_pad_clearance},
            {"c1-1", "c1-2"},
        )
        self.assertFalse(any(
            item["code"] == "hole_to_copper_clearance"
            and item["objects"][0] == "c-mh1"
            for item in result["violations"]
        ))
        self.assertFalse(any(
            violation["code"] == "hole_clearance"
            for violation in result["violations"]
        ))

        candidate["poses"]["c-mh1"]["x_mm"] = 8.1
        moved_result = verify_candidate_geometry(problem, candidate, edge_clearance_mm=0)
        self.assertTrue(any(
            violation["code"] == "locked_pose_changed"
            and violation["objects"] == ["c-mh1"]
            for violation in moved_result["violations"]
        ))

    def test_independent_checker_recomputes_fixed_mechanical_hole_clearance(self):
        from dataclasses import replace

        problem = replace(
            test_problem(),
            fixed_mechanical_holes=(FixedMechanicalHole(
                "mounting-hole-1", Point(8, 5), 2.75,
                evidence("observed", "mechanical-board"),
            ),),
            minimum_hole_copper_clearance_mm=0.25,
        )
        candidate = candidate_with_poses({
            "c-u1": (1, 1, 0, "top"),
            "c-c1": (6.5, 3, 0, "top"),
            "c-r1": (14, 4, 0, "top"),
            "c-j1": (19, 4, 0, "top"),
        })

        result = verify_candidate_geometry(problem, candidate, edge_clearance_mm=0)

        self.assertTrue(any(
            item["code"] == "hole_to_copper_clearance"
            and item["objects"][0] == "mounting-hole-1"
            and item["objects"][2] == "c-c1"
            for item in result["violations"]
        ))

    def test_independent_checker_recomputes_fixed_hole_surface_copper_keepout(self):
        from dataclasses import replace

        problem = test_problem()
        geometries = dict(problem.geometries)
        capacitor = geometries["g-c1"]
        geometries["g-c1"] = replace(
            capacitor,
            pads=(replace(capacitor.pads[0], copper_layers=("F.Cu",)), *capacitor.pads[1:]),
        )
        hole = FixedMechanicalHole(
            "mounting-hole-1",
            Point(8, 5),
            2.75,
            problem.outline_evidence,
            surface_copper_keepout_diameter_mm=6.0,
            surface_copper_keepout_layers=SURFACE_COPPER_KEEP_OUT_LAYERS,
            surface_copper_keepout_disallow=SURFACE_COPPER_KEEP_OUT_DISALLOW,
            surface_copper_keepout_placement_enabled=False,
        )
        problem = replace(
            problem,
            geometries=geometries,
            fixed_mechanical_holes=(hole,),
            minimum_component_gap_mm=0,
        )
        result = verify_candidate_geometry(problem, candidate_with_poses({
            "c-u1": (1, 1, 0, "top"),
            "c-c1": (6.5, 3, 0, "top"),
            "c-r1": (14, 4, 0, "top"),
            "c-j1": (19, 4, 0, "top"),
        }), edge_clearance_mm=0)

        self.assertTrue(any(
            item["code"] == "fixed_hole_surface_copper_keepout"
            and item["objects"] == ["mounting-hole-1", "c-c1", "c1-1"]
            for item in result["violations"]
        ))

    def test_independent_checker_limits_fixed_hole_surface_keepout_to_outer_copper(self):
        from dataclasses import replace

        problem = test_problem()
        geometries = dict(problem.geometries)
        capacitor = geometries["g-c1"]
        geometries["g-c1"] = replace(
            capacitor,
            pads=(replace(capacitor.pads[0], copper_layers=("In1.Cu",)), *capacitor.pads[1:]),
        )
        problem = replace(
            problem,
            geometries=geometries,
            fixed_mechanical_holes=(FixedMechanicalHole(
                "mounting-hole-1", Point(8, 5), 2.75,
                problem.outline_evidence,
                surface_copper_keepout_diameter_mm=6.0,
                surface_copper_keepout_layers=SURFACE_COPPER_KEEP_OUT_LAYERS,
                surface_copper_keepout_disallow=SURFACE_COPPER_KEEP_OUT_DISALLOW,
                surface_copper_keepout_placement_enabled=False,
            ),),
            minimum_component_gap_mm=0,
        )
        result = verify_candidate_geometry(problem, candidate_with_poses({
            "c-u1": (1, 1, 0, "top"),
            "c-c1": (6.5, 3, 0, "top"),
            "c-r1": (14, 4, 0, "top"),
            "c-j1": (19, 4, 0, "top"),
        }), edge_clearance_mm=0)

        self.assertFalse(any(
            item["code"] == "fixed_hole_surface_copper_keepout"
            for item in result["violations"]
        ))

    def test_independent_checker_includes_fixed_holes_in_hole_gap_checks(self):
        from dataclasses import replace

        problem = test_problem()
        geometries = dict(problem.geometries)
        u1 = geometries["g-u1"]
        movable_hole = replace(
            u1.pads[0],
            local_x_mm=4.8,
            local_y_mm=4.8,
            plated=False,
            hole_diameter_mm=2.75,
            copper_layers=("*.Mask",),
        )
        geometries["g-u1"] = replace(u1, pads=(movable_hole, *u1.pads[1:]))
        problem = replace(
            problem,
            geometries=geometries,
            fixed_mechanical_holes=(FixedMechanicalHole(
                "mounting-hole-1", Point(8, 5), 2.75,
                problem.outline_evidence,
            ),),
            minimum_hole_gap_mm=0.25,
        )
        candidate = candidate_with_poses({
            "c-u1": (1, 1, 0, "top"),
            "c-c1": (9, 1, 0, "top"),
            "c-r1": (1, 11, 0, "top"),
            "c-j1": (18, 10, 0, "top"),
        })

        result = verify_candidate_geometry(problem, candidate, edge_clearance_mm=0)

        self.assertTrue(any(
            item["code"] == "hole_clearance"
            and "mounting-hole-1" in item["objects"]
            for item in result["violations"]
        ))

    def test_independent_checker_rejects_invalid_edge_clearance_values(self):
        problem = test_problem()
        candidate = candidate_with_poses({
            "c-u1": (1, 1, 0, "top"),
            "c-c1": (9, 1, 0, "top"),
            "c-r1": (1, 11, 0, "top"),
            "c-j1": (18, 10, 0, "top"),
        })

        for edge_clearance in (True, -0.1, float("inf"), "0.5"):
            with self.subTest(edge_clearance=edge_clearance), self.assertRaisesRegex(
                ValueError, "finite non-negative"
            ):
                verify_candidate_geometry(
                    problem, candidate, edge_clearance_mm=edge_clearance
                )

    def test_independent_checker_rejects_pose_values_that_require_coercion(self):
        problem = test_problem()
        valid = candidate_with_poses({
            "c-u1": (1, 1, 0, "top"),
            "c-c1": (9, 1, 0, "top"),
            "c-r1": (1, 11, 0, "top"),
            "c-j1": (18, 10, 0, "top"),
        })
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

                result = verify_candidate_geometry(problem, candidate, edge_clearance_mm=0)

                self.assertEqual(result["status"], "geometric_checks_fail")
                self.assertTrue(any(
                    violation["code"] == "invalid_pose"
                    and violation["objects"] == ["c-u1"]
                    for violation in result["violations"]
                ))

    def test_independent_checker_accepts_source_bound_connector_edge_datum_overhang(self):
        problem = board_edge_datum_problem()
        candidate = candidate_with_poses({
            "c-u1": (2, 2, 0, "top"),
            "c-c1": (9, 2, 0, "top"),
            "c-r1": (15, 2, 0, "top"),
            "c-j1": (10, 16.3, 0, "top"),
        })

        result = verify_candidate_geometry(problem, candidate, edge_clearance_mm=0.1)

        self.assertEqual(result["status"], "geometric_checks_pass")
        self.assertEqual(result["independent_geometry_violation_count"], 0)

    def test_independent_checker_rejects_misaligned_connector_edge_datum(self):
        problem = board_edge_datum_problem()
        candidate = candidate_with_poses({
            "c-u1": (2, 2, 0, "top"),
            "c-c1": (9, 2, 0, "top"),
            "c-r1": (15, 2, 0, "top"),
            "c-j1": (10, 16.2, 0, "top"),
        })

        result = verify_candidate_geometry(problem, candidate, edge_clearance_mm=0.1)

        self.assertTrue(any(
            violation["code"] == "board_edge_datum"
            for violation in result["violations"]
        ))

    def test_unknown_edge_datum_does_not_enable_courtyard_overhang(self):
        from dataclasses import replace

        problem = board_edge_datum_problem()
        anchor = replace(
            problem.edge_anchors[0], status="unknown", supporting_evidence=(),
            manufacturer_part_number=None, schematic_value=None,
        )
        problem = replace(problem, edge_anchors=(anchor,))
        candidate = candidate_with_poses({
            "c-u1": (2, 2, 0, "top"),
            "c-c1": (9, 2, 0, "top"),
            "c-r1": (15, 2, 0, "top"),
            "c-j1": (10, 16.3, 0, "top"),
        })

        result = verify_candidate_geometry(problem, candidate, edge_clearance_mm=0.1)

        self.assertTrue(any(v["code"] == "unknown_board_edge_datum" for v in result["violations"]))
        self.assertTrue(any(v["code"] == "outside_board" and v["objects"] == ["c-j1"]
                            for v in result["violations"]))

    def test_independent_checker_accepts_legal_complete_geometry(self):
        problem = test_problem()
        candidate = candidate_with_poses({
            "c-u1": (1, 1, 0, "top"),
            "c-c1": (9, 1, 0, "top"),
            "c-r1": (1, 11, 0, "top"),
            "c-j1": (18, 10, 0, "top"),
        })

        result = verify_candidate_geometry(problem, candidate, edge_clearance_mm=0.25)

        self.assertEqual(result["status"], "geometric_checks_pass")
        self.assertEqual(result["independent_geometry_violation_count"], 0)

    def test_independent_checker_rejects_unknown_hard_relation_like_optimizer(self):
        from dataclasses import replace

        relation = Relation(
            "unknown-clearance",
            "near",
            ("c-u1", "c-c1"),
            100.0,
            True,
            "unknown",
            evidence("unknown", "missing-clearance-source"),
        )
        problem = replace(test_problem(), relations=(relation,))
        poses = {
            "c-u1": Pose(1, 1, 0, "top"),
            "c-c1": Pose(9, 1, 0, "top"),
            "c-r1": Pose(1, 11, 0, "top"),
            "c-j1": Pose(18, 10, 0, "top"),
        }
        optimizer_violations = hard_violations(
            problem, poses, edge_clearance_mm=0.25, require_complete=False
        )

        result = verify_candidate_geometry(
            problem, candidate_with_poses({
                component_id: (pose.x_mm, pose.y_mm, pose.rotation, pose.side)
                for component_id, pose in poses.items()
            }), edge_clearance_mm=0.25,
        )

        self.assertTrue(any(
            violation.code == "unknown_hard_relation"
            and violation.objects == (relation.relation_id,)
            for violation in optimizer_violations
        ))
        self.assertEqual(result["status"], "geometric_checks_fail")
        self.assertTrue(any(
            violation["code"] == "unknown_hard_relation"
            and violation["objects"] == [relation.relation_id]
            for violation in result["violations"]
        ))

    def test_independent_checker_detects_different_net_pad_clearance(self):
        result = verify_candidate_geometry(
            pad_clearance_problem(),
            candidate_with_poses({
                component_id: (pose.x_mm, pose.y_mm, pose.rotation, pose.side)
                for component_id, pose in pad_clearance_poses().items()
            }),
            edge_clearance_mm=0,
        )

        self.assertTrue(any(
            violation["code"] == "different_net_pad_clearance"
            for violation in result["violations"]
        ))

    def test_independent_checker_blocks_missing_copper_layer_mapping_near_another_net(self):
        from dataclasses import replace

        problem = pad_clearance_problem()
        geometries = dict(problem.geometries)
        capacitor = geometries["g-c1"]
        geometries["g-c1"] = replace(
            capacitor,
            pads=(replace(capacitor.pads[0], copper_layers=()), *capacitor.pads[1:]),
        )
        problem = replace(problem, geometries=geometries, minimum_component_gap_mm=0)
        result = verify_candidate_geometry(
            problem,
            candidate_with_poses({
                component_id: (pose.x_mm, pose.y_mm, pose.rotation, pose.side)
                for component_id, pose in pad_clearance_poses().items()
            }),
            edge_clearance_mm=0,
        )

        self.assertEqual(result["status"], "geometric_checks_fail")
        self.assertTrue(any(
            violation["code"] == "unknown_pad_copper_layer"
            and violation["objects"] == ["c-u1", "u1-2", "c-c1", "c1-1"]
            for violation in result["violations"]
        ))

    def test_independent_checker_swaps_front_and_back_copper_for_bottom_components(self):
        from dataclasses import replace

        for source_layer, should_conflict in (("F.Cu", False), ("B.Cu", True)):
            with self.subTest(source_layer=source_layer):
                problem = pad_clearance_problem(split_copper_layers=source_layer == "B.Cu")
                problem = replace(
                    problem,
                    components=tuple(
                        replace(component, side="fixed")
                        if component.component_id == "c-c1" else component
                        for component in problem.components
                    ),
                )
                poses = {
                    **{
                        component_id: (
                            pose.x_mm, pose.y_mm, pose.rotation, pose.side
                        )
                        for component_id, pose in pad_clearance_poses().items()
                    },
                    "c-c1": (7.05, 5.5, 0, "bottom"),
                }

                result = verify_candidate_geometry(
                    problem,
                    candidate_with_poses(poses),
                    edge_clearance_mm=0,
                )

                has_conflict = any(
                    item["code"] == "different_net_pad_clearance"
                    for item in result["violations"]
                )
                self.assertEqual(should_conflict, has_conflict)

    def test_independent_checker_detects_sourced_pad_to_edge_clearance(self):
        from dataclasses import replace

        problem = replace(test_problem(), minimum_copper_edge_clearance_mm=0.3)
        candidate = candidate_with_poses({
            "c-u1": (0, 1, 0, "top"),
            "c-c1": (9, 1, 0, "top"),
            "c-r1": (1, 11, 0, "top"),
            "c-j1": (18, 10, 0, "top"),
        })

        result = verify_candidate_geometry(problem, candidate, edge_clearance_mm=0)

        self.assertTrue(any(
            violation["code"] == "copper_edge_clearance"
            for violation in result["violations"]
        ))

    def test_independent_edge_distance_checks_pad_edges_near_concave_vertices(self):
        from dataclasses import replace
        from tools.placement_engine import Point

        problem = replace(test_problem(), minimum_copper_edge_clearance_mm=0.4)
        concave_outline = (
            Point(0, 0), Point(10, 0), Point(10, 10), Point(6, 10),
            Point(6, 4), Point(4, 4), Point(4, 10), Point(0, 10),
        )
        geometries = dict(problem.geometries)
        u1 = geometries["g-u1"]
        first_pad = replace(
            u1.pads[0],
            local_x_mm=0.5,
            local_y_mm=0.1,
            width_mm=1.0,
            height_mm=0.2,
            copper_layers=("F.Cu",),
        )
        geometries["g-u1"] = replace(u1, pads=(first_pad, *u1.pads[1:]))
        problem = replace(problem, board_outline=concave_outline, geometries=geometries)
        candidate = candidate_with_poses({
            "c-u1": (3.5, 3.6, 0, "top"),
            "c-c1": (1, 1, 0, "top"),
            "c-r1": (1, 7, 0, "top"),
            "c-j1": (7, 1, 0, "top"),
        })

        result = verify_candidate_geometry(problem, candidate, edge_clearance_mm=0)

        self.assertTrue(any(
            violation["code"] == "copper_edge_clearance"
            and violation["objects"] == ["c-u1", "u1-1"]
            for violation in result["violations"]
        ))

    def test_independent_checker_excludes_same_net_copper_pad_pair(self):
        result = verify_candidate_geometry(
            pad_clearance_problem(same_net=True),
            candidate_with_poses({
                component_id: (pose.x_mm, pose.y_mm, pose.rotation, pose.side)
                for component_id, pose in pad_clearance_poses().items()
            }),
            edge_clearance_mm=0,
        )

        self.assertFalse(any(
            violation["code"] == "different_net_pad_clearance"
            for violation in result["violations"]
        ))

    def test_independent_sat_check_rejects_overlapping_courtyards(self):
        problem = test_problem()
        candidate = candidate_with_poses({
            "c-u1": (1, 1, 0, "top"),
            "c-c1": (4, 1, 0, "top"),
            "c-r1": (1, 11, 0, "top"),
            "c-j1": (18, 10, 0, "top"),
        })

        result = verify_candidate_geometry(problem, candidate, edge_clearance_mm=0)

        self.assertEqual(result["status"], "geometric_checks_fail")
        self.assertTrue(any(
            violation["code"] == "courtyard_collision"
            for violation in result["violations"]
        ))

    def test_independent_hole_to_copper_check_matches_hard_rule(self):
        from dataclasses import replace

        problem = test_problem()
        geometries = dict(problem.geometries)
        geometry = geometries["g-u1"]
        hole_pad = replace(
            geometry.pads[0],
            local_x_mm=4.8,
            local_y_mm=4.8,
            hole_diameter_mm=4.0,
            plated=True,
        )
        geometries["g-u1"] = replace(geometry, pads=(hole_pad, *geometry.pads[1:]))
        problem = replace(
            problem,
            geometries=geometries,
            minimum_hole_copper_clearance_mm=0.25,
        )
        candidate = candidate_with_poses({
            "c-u1": (1, 1, 0, "top"),
            "c-c1": (6.4, 3, 0, "top"),
            "c-r1": (14, 4, 0, "top"),
            "c-j1": (19, 4, 0, "top"),
        })

        result = verify_candidate_geometry(problem, candidate, edge_clearance_mm=0)

        self.assertTrue(any(
            violation["code"] == "hole_to_copper_clearance"
            for violation in result["violations"]
        ))

    def test_independent_checker_excludes_same_net_copper(self):
        from dataclasses import replace

        problem = test_problem()
        geometries = {}
        for geometry_id, source_geometry in problem.geometries.items():
            pads = tuple(replace(pad, net_id="n-vcc") for pad in source_geometry.pads)
            geometries[geometry_id] = replace(source_geometry, pads=pads)
        u1 = geometries["g-u1"]
        hole_pad = replace(
            u1.pads[0],
            local_x_mm=4.8,
            local_y_mm=4.8,
            hole_diameter_mm=4.0,
            plated=True,
        )
        geometries["g-u1"] = replace(u1, pads=(hole_pad, *u1.pads[1:]))
        problem = replace(
            problem,
            geometries=geometries,
            minimum_hole_copper_clearance_mm=0.25,
        )
        candidate = candidate_with_poses({
            "c-u1": (1, 1, 0, "top"),
            "c-c1": (6.4, 3, 0, "top"),
            "c-r1": (14, 4, 0, "top"),
            "c-j1": (19, 4, 0, "top"),
        })

        result = verify_candidate_geometry(problem, candidate, edge_clearance_mm=0)

        self.assertFalse(any(
            violation["code"] == "hole_to_copper_clearance"
            for violation in result["violations"]
        ))


if __name__ == "__main__":
    unittest.main()
