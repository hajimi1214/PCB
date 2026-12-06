"""Deterministic tests for EDA-independent component placement."""
from __future__ import annotations

import math
import random
import unittest
import hashlib
import json
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from tools.placement_engine import (
    Component,
    DifferentialPair,
    EdgeAnchor,
    Evidence,
    FixedMechanicalHole,
    FootprintGeometry,
    Keepout,
    Net,
    OptimizerConfig,
    Pad,
    Pose,
    PlacementProblem,
    Point,
    Relation,
    Score,
    Violation,
    hard_violations,
    optimize_placement,
    score_candidate,
    _rudy_wire_density_proxy,
    _integrate_squared_box_density,
    _single_pose_violations,
    transform_point,
    _initial_placement_order,
    _construct_initial,
    _anneal,
    _advance_anneal,
    _start_anneal,
    _coordinated_move_groups,
    _candidate_digest,
    _candidate_order,
    _candidate_pareto_fronts,
    _ParetoArchiveEntry,
    _add_to_pareto_archive,
    _scalar_score,
    _incremental_cluster_cost,
    _edge_access_cost,
)
from unittest.mock import patch
from tools.placement_evaluator import compare_candidate_quality


SOURCE_SHA = "a" * 64
SURFACE_COPPER_KEEP_OUT_LAYERS = ("F.Cu", "B.Cu")
SURFACE_COPPER_KEEP_OUT_DISALLOW = ("tracks", "vias", "pads", "copperpour", "footprints")


def evidence(status: str, source: str) -> Evidence:
    return Evidence(status, source, "fixture", SOURCE_SHA)


def rectangle(width: float, height: float, offset_x: float = 0, offset_y: float = 0):
    return (
        Point(offset_x, offset_y),
        Point(offset_x + width, offset_y),
        Point(offset_x + width, offset_y + height),
        Point(offset_x, offset_y + height),
    )


def test_problem() -> PlacementProblem:
    geometry_rows = [
        FootprintGeometry("g-u1", "fp-u1", rectangle(5, 5), (
            Pad("u1-1", "1", "n-vcc", 0.5, 0.5, 0.5, 0.5, "rect", evidence("observed", "u1-footprint")),
            Pad("u1-2", "2", "n-data", 4.5, 4.5, 0.5, 0.5, "rect", evidence("observed", "u1-footprint")),
        ), "observed", evidence("observed", "u1-footprint")),
        FootprintGeometry("g-c1", "fp-c1", rectangle(2, 2), (
            Pad("c1-1", "1", "n-vcc", 0.25, 1, 0.5, 1, "rect", evidence("observed", "c1-footprint")),
            Pad("c1-2", "2", "n-gnd", 1.75, 1, 0.5, 1, "rect", evidence("observed", "c1-footprint")),
        ), "observed", evidence("observed", "c1-footprint")),
        FootprintGeometry("g-r1", "fp-r1", rectangle(2, 1), (
            Pad("r1-1", "1", "n-data", 0.25, 0.5, 0.5, 0.5, "rect", evidence("observed", "r1-footprint")),
            Pad("r1-2", "2", "n-conn", 1.75, 0.5, 0.5, 0.5, "rect", evidence("observed", "r1-footprint")),
        ), "observed", evidence("observed", "r1-footprint")),
        FootprintGeometry("g-j1", "fp-j1", rectangle(3, 7), (
            Pad("j1-1", "1", "n-gnd", 1.5, 0.5, 1, 1, "rect", evidence("observed", "j1-footprint")),
            Pad("j1-2", "2", "n-conn", 1.5, 6.5, 1, 1, "rect", evidence("observed", "j1-footprint")),
        ), "observed", evidence("observed", "j1-footprint")),
    ]
    geometries = {row.geometry_id: row for row in geometry_rows}
    components = (
        Component("c-u1", "U1", "dev-u1", "fp-u1", "g-u1", False, (0, 90), "top",
                  evidence=evidence("observed", "netlist")),
        Component("c-c1", "C1", "dev-c", "fp-c1", "g-c1", False, (0, 90, 180, 270), "top",
                  evidence=evidence("observed", "netlist")),
        Component("c-r1", "R1", "dev-r", "fp-r1", "g-r1", False, (0, 90, 180, 270), "top",
                  evidence=evidence("observed", "netlist")),
        Component("c-j1", "J1", "dev-j", "fp-j1", "g-j1", False, (0, 90), "top",
                  functional_labels=("edge_access",), semantic_status="user",
                  evidence=evidence("observed", "netlist")),
    )
    nets = (
        Net("n-vcc", (("c-u1", "u1-1"), ("c-c1", "c1-1")), 0.8, "observed", evidence("observed", "native-netlist")),
        Net("n-data", (("c-u1", "u1-2"), ("c-r1", "r1-1")), 0.5, "observed", evidence("observed", "native-netlist")),
        Net("n-gnd", (("c-c1", "c1-2"), ("c-j1", "j1-1")), 0.3, "observed", evidence("observed", "native-netlist")),
        Net("n-conn", (("c-r1", "r1-2"), ("c-j1", "j1-2")), 0.5, "observed", evidence("observed", "native-netlist")),
    )
    return PlacementProblem(
        problem_id="fixture-board",
        source_project_id="fixture-project",
        source_board_id="fixture-board-id",
        source_sha256=SOURCE_SHA,
        unit="mm",
        board_outline=rectangle(24, 18),
        outline_evidence=evidence("observed", "mechanical-drawing"),
        components=components,
        geometries=geometries,
        nets=nets,
        minimum_component_gap_mm=0.4,
        connectivity_verified=True,
        connectivity_evidence=evidence("observed", "g0-comparison"),
        hard_rules_verified=True,
        hard_rules_evidence=evidence("user", "board-intake"),
    )


def through_hole_rule_problem(drill_diameter_mm: float, *, plated: bool | None = True):
    problem = test_problem()
    geometries = {
        key: replace(geometry, pads=tuple(replace(pad, plated=False) for pad in geometry.pads))
        for key, geometry in problem.geometries.items()
    }
    u1 = geometries["g-u1"]
    geometries["g-u1"] = replace(u1, pads=(
        replace(u1.pads[0], plated=plated, hole_diameter_mm=drill_diameter_mm),
        *u1.pads[1:],
    ))
    return replace(problem, geometries=geometries, minimum_through_hole_diameter_mm=0.25)


def hard_near_group_problem():
    """Three movable parts only share nets with a fourth, locked component."""
    base = test_problem()
    poses = {
        "c-a": Pose(2, 2, 0, "top"),
        "c-b": Pose(4, 2, 0, "top"),
        "c-c": Pose(3, 4, 0, "top"),
        "c-d": Pose(16, 3, 0, "top"),
    }
    components = []
    geometries = {}
    for name in "abcd":
        component_id = f"c-{name}"
        pads = tuple(
            Pad(f"{name}-{index + 1}", str(index + 1), f"n-{net_name}",
                0.25 + index * 0.2, 0.5, 0.1, 0.1, "rect", evidence("observed", "group-footprint"))
            for index, net_name in enumerate("abc" if name == "d" else name)
        )
        geometries[f"g-{name}"] = FootprintGeometry(
            f"g-{name}", f"fp-{name}", rectangle(1, 1), pads,
            "observed", evidence("observed", "group-footprint"),
        )
        components.append(Component(
            component_id, name.upper(), f"dev-{name}", f"fp-{name}", f"g-{name}",
            name == "d", (0,), "top", fixed_pose=poses[component_id] if name == "d" else None,
            evidence=evidence("observed", "group-netlist"),
        ))
    nets = tuple(
        Net(f"n-{name}", ((f"c-{name}", f"{name}-1"), ("c-d", f"d-{index + 1}")),
            1.0, "observed", evidence("observed", "group-netlist"))
        for index, name in enumerate("abc")
    )
    relation = Relation(
        "rigid-near-group", "near", ("c-a", "c-b", "c-c"), math.sqrt(5), True,
        "user", evidence("user", "relative-placement-requirement"),
    )
    return replace(
        base, board_outline=rectangle(20, 10), components=tuple(components),
        geometries=geometries, nets=nets, relations=(relation,), minimum_component_gap_mm=0.1,
    ), poses


def bound_mounting_hole_problem() -> PlacementProblem:
    problem = test_problem()
    hole_pose = Pose(8, 5, 0, "top")
    hole_geometry = FootprintGeometry(
        "g-mh1", "fp-mh1", rectangle(6.05, 6.05, -3.025, -3.025), (
            Pad(
                "mh1-pad", None, None, 0, 0, 3.15, 3.15, "circle",
                evidence("observed", "mh1-footprint"), plated=False,
                hole_diameter_mm=2.75, copper_layers=("*.Mask",),
            ),
        ), "observed", evidence("observed", "mh1-footprint"),
    )
    hole_component = Component(
        "c-mh1", "MH1", None, "fp-mh1", "g-mh1", True, (0,), "top",
        fixed_pose=hole_pose,
        evidence=evidence("observed", "mechanical-netlist"),
        physical_only=True,
        physical_classification_evidence=evidence("observed", "mechanical-netlist"),
    )
    fixed_hole = FixedMechanicalHole(
        "mounting-hole-1", Point(8, 5), 2.75, problem.outline_evidence,
        component_id="c-mh1", pad_primitive_id="mh1-pad",
    )
    return replace(
        problem,
        components=(*problem.components, hole_component),
        geometries={**problem.geometries, hole_geometry.geometry_id: hole_geometry},
        fixed_mechanical_holes=(fixed_hole,),
        minimum_component_gap_mm=0,
        minimum_hole_gap_mm=0.25,
        minimum_hole_copper_clearance_mm=0.25,
    )


def pad_clearance_problem(*, same_net: bool = False, split_copper_layers: bool = False):
    problem = test_problem()
    geometries = dict(problem.geometries)
    u1 = geometries["g-u1"]
    u1_pads = list(u1.pads)
    u1_pads[1] = replace(
        u1_pads[1],
        local_x_mm=4.9,
        width_mm=0.6,
        height_mm=0.6,
        copper_layers=("F.Cu",),
    )
    geometries["g-u1"] = replace(u1, pads=tuple(u1_pads))
    c1 = geometries["g-c1"]
    c1_pads = list(c1.pads)
    c1_pads[0] = replace(
        c1_pads[0],
        net_id="n-data" if same_net else c1_pads[0].net_id,
        width_mm=0.6,
        height_mm=0.6,
        copper_layers=("B.Cu",) if split_copper_layers else ("F.Cu",),
    )
    geometries["g-c1"] = replace(c1, pads=tuple(c1_pads))
    nets = problem.nets
    if same_net:
        nets = tuple(
            replace(
                net,
                endpoints=tuple(
                    endpoint for endpoint in net.endpoints
                    if endpoint != ("c-c1", "c1-1")
                ),
            ) if net.net_id == "n-vcc" else replace(
                net,
                endpoints=(*net.endpoints, ("c-c1", "c1-1")),
            ) if net.net_id == "n-data" else net
            for net in nets
        )
    return replace(
        problem,
        geometries=geometries,
        nets=nets,
        minimum_different_net_pad_clearance_mm=0.15,
    )


def copper_edge_clearance_problem():
    return replace(test_problem(), minimum_copper_edge_clearance_mm=0.3)


def board_edge_datum_problem():
    problem = test_problem()
    geometries = dict(problem.geometries)
    connector_geometry = geometries["g-j1"]
    connector_pads = tuple(
        replace(pad, local_x_mm=1.5, local_y_mm=local_y)
        for pad, local_y in zip(connector_geometry.pads, (0.2, 1.0))
    )
    geometries["g-j1"] = replace(
        connector_geometry,
        courtyard=(Point(-4, -3), Point(4, -3), Point(4, 3), Point(-4, 3)),
        pads=connector_pads,
    )
    anchor = EdgeAnchor(
        "j1-pcb-edge", "c-j1", "outline", 0.05, True, "derived",
        evidence("observed", "manufacturer-pcb-end-datum"),
        local_segment=(Point(-3.5, 1.7), Point(3.5, 1.7)),
        local_inward_normal=Point(0, -1),
        supporting_evidence=(evidence("observed", "manufacturer-pcb-end-datum"),),
        manufacturer_part_number="10103594-0001LF",
        schematic_value="10103594-0001LF",
    )
    return replace(problem, geometries=geometries, edge_anchors=(anchor,))


def pad_clearance_poses():
    return {
        "c-u1": Pose(2, 2, 0, "top"),
        "c-c1": Pose(7.05, 5.5, 0, "top"),
        "c-r1": Pose(12, 2, 0, "top"),
        "c-j1": Pose(17, 4, 0, "top"),
    }


def custom_pad_clearance_problem():
    problem = test_problem()
    geometries = dict(problem.geometries)
    custom_pad = Pad(
        "u1-custom",
        "3",
        "n-vcc",
        4.5,
        4.5,
        0.5,
        0.5,
        "custom",
        evidence("derived", "custom-pad-primitives"),
        copper_layers=("F.Cu",),
        geometry_is_conservative=True,
        custom_copper_polygons_local_mm=(((-0.8, -0.8), (0.8, -0.8), (0.8, 0.8), (-0.8, 0.8)),),
    )
    u1_pads = list(geometries["g-u1"].pads)
    u1_pads[1] = replace(u1_pads[1], copper_layers=("F.Cu",))
    geometries["g-u1"] = replace(
        geometries["g-u1"],
        pads=(*u1_pads, custom_pad),
    )
    nets = tuple(
        replace(net, endpoints=(*net.endpoints, ("c-u1", "u1-custom")))
        if net.net_id == "n-vcc" else net
        for net in problem.nets
    )
    return replace(
        problem,
        geometries=geometries,
        nets=nets,
        minimum_different_net_pad_clearance_mm=0.15,
    )


def custom_pad_clearance_poses():
    return {
        "c-u1": Pose(5, 5, 0, "top"),
        "c-c1": Pose(10, 5, 0, "top"),
        "c-r1": Pose(5, 13, 0, "top"),
        "c-j1": Pose(18, 10, 0, "top"),
    }


class PlacementEngineTests(unittest.TestCase):
    def test_sourced_through_hole_minimum_checks_plated_drills_and_keeps_unknowns_blocking(self):
        poses={
            "c-u1":Pose(1,1,0,"top"),"c-c1":Pose(8,3,0,"top"),
            "c-r1":Pose(15,3,0,"top"),"c-j1":Pose(18,9,0,"top"),
        }
        below=hard_violations(through_hole_rule_problem(0.249),poses,0)
        equal=hard_violations(through_hole_rule_problem(0.25),poses,0)
        npth=hard_violations(through_hole_rule_problem(0.1,plated=False),poses,0)
        unknown=hard_violations(through_hole_rule_problem(0.25,plated=None),poses,0)

        self.assertTrue(any(item.code=="through_hole_diameter" and item.objects==("c-u1","u1-1")
                            for item in below))
        self.assertFalse(any(item.code in {"through_hole_diameter","unknown_through_hole_diameter"}
                             for item in equal))
        self.assertFalse(any(item.code in {"through_hole_diameter","unknown_through_hole_diameter"}
                             for item in npth))
        self.assertTrue(any(item.code=="unknown_through_hole_diameter" and item.objects==("c-u1","u1-1")
                            for item in unknown))

    def test_optimizer_keeps_bound_source_mounting_hole_locked_and_counts_it_once(self):
        problem = bound_mounting_hole_problem()
        config = OptimizerConfig(
            candidate_count=1,
            iterations_per_candidate=8,
            grid_step_mm=1.0,
            initial_grid_step_mm=3.0,
            edge_clearance_mm=0,
            random_seed=19,
        )

        result = optimize_placement(problem, config)
        candidate = result["candidates"][0]
        hole_pose = candidate["poses"]["c-mh1"]

        self.assertEqual(hole_pose, {
            "x_mm": 8,
            "y_mm": 5,
            "rotation": 0,
            "side": "top",
        })
        self.assertFalse(any(
            violation["code"] == "hole_clearance"
            and "c-mh1" in violation["objects"]
            for violation in candidate["violations"]
        ))
        self.assertFalse(any(
            violation["code"] == "hole_to_copper_clearance"
            and violation["objects"][0] == "c-mh1"
            for violation in candidate["violations"]
        ))

    def test_bound_fixed_hole_component_pose_is_checked_and_not_double_counted(self):
        problem = bound_mounting_hole_problem()
        poses = {
            "c-u1": Pose(1, 1, 0, "top"),
            "c-c1": Pose(6.5, 3, 0, "top"),
            "c-r1": Pose(14, 4, 0, "top"),
            "c-j1": Pose(18, 9, 0, "top"),
            "c-mh1": Pose(8, 5, 0, "top"),
        }
        violations = hard_violations(problem, poses)
        bound_pad_clearance = [
            item for item in violations
            if item.code == "hole_to_copper_clearance"
            and item.objects[0] == "mounting-hole-1"
            and item.objects[2] == "c-c1"
        ]

        self.assertEqual(
            {item.objects[3] for item in bound_pad_clearance},
            {"c1-1", "c1-2"},
        )
        self.assertFalse(any(
            item.code == "hole_to_copper_clearance" and item.objects[0] == "c-mh1"
            for item in violations
        ))
        self.assertFalse(any(item.code == "hole_clearance" for item in violations))
        changed_poses = {**poses, "c-mh1": Pose(8.1, 5, 0, "top")}
        self.assertTrue(any(
            item.code == "locked_pose_changed"
            for item in hard_violations(problem, changed_poses)
        ))

    def test_candidate_ranking_matches_configured_annealing_score_after_hard_gate(self):
        base_objectives = {
            "weighted_hpwl_mm": 0.0,
            "differential_pair_hpwl_imbalance_mm": 0.0,
            "functional_cluster_dispersion_mm": 0.0,
            "soft_relation_excess_distance_mm": 0.0,
            "soft_side_mismatch_count": 0.0,
            "coarse_channel_congestion": 0.0,
            "edge_access_cost": 0.0,
            "occupied_area_ratio": 0.0,
        }
        connector_sensitive = dict(base_objectives, weighted_hpwl_mm=1.0, edge_access_cost=100.0)
        hpwl_focused = dict(base_objectives, weighted_hpwl_mm=3.0)
        candidates = [
            SimpleNamespace(candidate_id="a", score=Score(0, connector_sensitive)),
            SimpleNamespace(candidate_id="b", score=Score(0, hpwl_focused)),
            SimpleNamespace(candidate_id="infeasible", score=Score(1, base_objectives)),
        ]
        config = OptimizerConfig(
            candidate_count=1,
            iterations_per_candidate=1,
            net_length_weight=1.0,
            differential_pair_weight=0.0,
            cluster_compactness_weight=0.0,
            relation_weight=0.0,
            congestion_weight=0.0,
            edge_access_weight=0.2,
        )

        pareto_fronts = _candidate_pareto_fronts(candidates)
        ranked_with_edge_access = sorted(
            candidates,
            key=lambda item: _candidate_order(item, config, pareto_fronts[item.candidate_id]),
        )
        ranked_without_edge_access = sorted(
            candidates,
            key=lambda item: _candidate_order(
                item,
                replace(config, edge_access_weight=0.0),
                pareto_fronts[item.candidate_id],
            ),
        )

        self.assertEqual(
            [candidate.candidate_id for candidate in ranked_with_edge_access],
            ["b", "a", "infeasible"],
        )
        self.assertEqual(
            [candidate.candidate_id for candidate in ranked_without_edge_access],
            ["a", "b", "infeasible"],
        )

    def test_candidate_pareto_fronts_preserve_objective_tradeoffs(self):
        objectives = {
            "weighted_hpwl_mm": 0.0,
            "total_hpwl_mm": 0.0,
            "differential_pair_hpwl_imbalance_mm": 0.0,
            "functional_cluster_dispersion_mm": 0.0,
            "soft_relation_excess_distance_mm": 0.0,
            "soft_side_mismatch_count": 0.0,
            "coarse_channel_congestion": 0.0,
            "occupied_area_ratio": 0.0,
            "edge_access_cost": 0.0,
        }
        low_hpwl = dict(objectives, weighted_hpwl_mm=1.0, coarse_channel_congestion=10.0)
        low_congestion = dict(objectives, weighted_hpwl_mm=10.0, coarse_channel_congestion=1.0)
        dominated = dict(objectives, weighted_hpwl_mm=11.0, coarse_channel_congestion=11.0)
        candidates = [
            SimpleNamespace(candidate_id="low-hpwl", score=Score(0, low_hpwl)),
            SimpleNamespace(candidate_id="low-congestion", score=Score(0, low_congestion)),
            SimpleNamespace(candidate_id="dominated", score=Score(0, dominated)),
        ]

        pareto_fronts = _candidate_pareto_fronts(candidates)

        self.assertEqual(pareto_fronts["low-hpwl"], 1)
        self.assertEqual(pareto_fronts["low-congestion"], 1)
        self.assertEqual(pareto_fronts["dominated"], 2)

    def test_search_archive_keeps_tradeoffs_and_drops_dominated_entries(self):
        archive = []
        _add_to_pareto_archive(
            archive,
            {"c1": Pose(1, 1, 0, "top")},
            Score(0, {"length": 1.0, "congestion": 5.0}),
        )
        _add_to_pareto_archive(
            archive,
            {"c1": Pose(2, 1, 0, "top")},
            Score(0, {"length": 5.0, "congestion": 1.0}),
        )
        _add_to_pareto_archive(
            archive,
            {"c1": Pose(3, 1, 0, "top")},
            Score(0, {"length": 3.0, "congestion": 6.0}),
        )

        self.assertEqual(len(archive), 2)
        self.assertEqual(
            {tuple(entry.score.objective_vector.values()) for entry in archive},
            {(1.0, 5.0), (5.0, 1.0)},
        )

    def test_search_archive_prefers_lower_hard_violation_count(self):
        archive = [
            _ParetoArchiveEntry(
                {"c1": Pose(1, 1, 0, "top")},
                Score(1, {"length": 0.1, "congestion": 0.1}),
            )
        ]

        _add_to_pareto_archive(
            archive,
            {"c1": Pose(2, 1, 0, "top")},
            Score(0, {"length": 10.0, "congestion": 10.0}),
        )

        self.assertEqual(len(archive), 1)
        self.assertEqual(archive[0].score.hard_violation_count, 0)

    def test_search_archive_capacity_prunes_crowded_interior_entries(self):
        archive = []
        for x, length, congestion in (
            (1, 0.0, 3.0),
            (2, 1.0, 2.0),
            (3, 2.0, 1.5),
            (4, 3.0, 0.0),
        ):
            _add_to_pareto_archive(
                archive,
                {"c1": Pose(x, 1, 0, "top")},
                Score(0, {"length": length, "congestion": congestion}),
                capacity=2,
            )

        self.assertEqual(len(archive), 2)
        self.assertEqual(
            {entry.score.objective_vector["length"] for entry in archive},
            {0.0, 3.0},
        )

    def test_candidate_order_prioritizes_hard_violations_before_pareto_front(self):
        objectives = {
            "weighted_hpwl_mm": 0.0,
            "total_hpwl_mm": 0.0,
            "differential_pair_hpwl_imbalance_mm": 0.0,
            "functional_cluster_dispersion_mm": 0.0,
            "soft_relation_excess_distance_mm": 0.0,
            "soft_side_mismatch_count": 0.0,
            "coarse_channel_congestion": 0.0,
            "occupied_area_ratio": 0.0,
            "edge_access_cost": 0.0,
        }
        best = SimpleNamespace(candidate_id="feasible-best", score=Score(0, objectives))
        dominated = SimpleNamespace(
            candidate_id="feasible-dominated",
            score=Score(0, dict(objectives, weighted_hpwl_mm=10.0, coarse_channel_congestion=10.0)),
        )
        infeasible = SimpleNamespace(candidate_id="infeasible", score=Score(1, objectives))
        candidates = [infeasible, dominated, best]
        config = OptimizerConfig(candidate_count=1, iterations_per_candidate=1)
        pareto_fronts = _candidate_pareto_fronts(candidates)

        ranked = sorted(candidates, key=lambda item: _candidate_order(
            item, config, pareto_fronts[item.candidate_id]
        ))

        self.assertEqual(pareto_fronts["feasible-best"], 1)
        self.assertEqual(pareto_fronts["feasible-dominated"], 2)
        self.assertEqual(pareto_fronts["infeasible"], 1)
        self.assertEqual(
            [candidate.candidate_id for candidate in ranked],
            ["feasible-best", "feasible-dominated", "infeasible"],
        )

    def test_pose_validation_rejects_boolean_and_coerced_coordinate_types(self):
        invalid_poses = (
            Pose(True, 1, 0, "top"),
            Pose(1, False, 0, "top"),
            Pose("1", 1, 0, "top"),
            Pose(1, 1, False, "top"),
            Pose(1, 1, 0.5, "top"),
            Pose(1, 1, 0, None),
        )

        for pose in invalid_poses:
            with self.subTest(pose=pose), self.assertRaises(ValueError):
                pose.validate()

    def test_rudy_wire_density_penalizes_overlapping_net_boxes(self):
        problem = test_problem()
        first_net, second_net = problem.nets[:2]
        shared_box = {
            first_net.endpoints[0]: Point(1, 1),
            first_net.endpoints[1]: Point(5, 5),
            second_net.endpoints[0]: Point(1, 1),
            second_net.endpoints[1]: Point(5, 5),
        }
        disjoint_boxes = {
            first_net.endpoints[0]: Point(1, 1),
            first_net.endpoints[1]: Point(5, 5),
            second_net.endpoints[0]: Point(12, 1),
            second_net.endpoints[1]: Point(16, 5),
        }
        two_net_problem = replace(problem, nets=(first_net, second_net))

        shared_score = _rudy_wire_density_proxy(two_net_problem, shared_box)
        disjoint_score = _rudy_wire_density_proxy(two_net_problem, disjoint_boxes)

        self.assertGreater(shared_score, disjoint_score)

    def test_rudy_density_sweep_matches_analytic_rectangle_integrals(self):
        first = (0.0, 0.0, 4.0, 2.0, 1.0)
        identical = (0.0, 0.0, 4.0, 2.0, 1.0)
        separate = (5.0, 0.0, 9.0, 2.0, 1.0)

        overlap_energy = _integrate_squared_box_density((first, identical))
        separate_energy = _integrate_squared_box_density((first, separate))

        self.assertAlmostEqual(overlap_energy, 32.0)
        self.assertAlmostEqual(separate_energy, 16.0)

    def test_rudy_wire_density_is_scale_invariant_with_dimensionless_regularization(self):
        problem = test_problem()
        poses = {
            "c-u1": Pose(7, 7, 0, "top"),
            "c-c1": Pose(15, 7, 0, "top"),
            "c-r1": Pose(7, 20, 90, "top"),
            "c-j1": Pose(28, 17, 180, "top"),
        }
        pad_locations = {}
        for component in problem.components:
            geometry = problem.geometries[component.geometry_id]
            for pad in geometry.pads:
                pad_locations[(component.component_id, pad.primitive_id)] = transform_point(
                    Point(pad.local_x_mm, pad.local_y_mm), poses[component.component_id]
                )
        scale = 3.0
        scaled_pad_locations = {
            endpoint: Point(point.x_mm * scale, point.y_mm * scale)
            for endpoint, point in pad_locations.items()
        }
        scaled_problem = replace(
            problem,
            board_outline=tuple(Point(point.x_mm * scale, point.y_mm * scale)
                                for point in problem.board_outline),
        )

        actual = _rudy_wire_density_proxy(problem, pad_locations, 0.25)
        scaled = _rudy_wire_density_proxy(scaled_problem, scaled_pad_locations, 0.25 * scale)

        self.assertAlmostEqual(actual, scaled, places=12)

    def test_rudy_wire_density_is_finite_for_zero_span_nets(self):
        problem = test_problem()
        points = {}
        for net in problem.nets:
            for endpoint in net.endpoints:
                points[endpoint] = Point(10, 10)

        result = _rudy_wire_density_proxy(problem, points)

        self.assertEqual(result, 0.0)

    def test_generates_multiple_deterministic_hard_legal_candidates(self):
        problem = test_problem()
        config = OptimizerConfig(candidate_count=3, iterations_per_candidate=160, random_seed=37,
                                 grid_step_mm=1.5, edge_clearance_mm=0.25)
        first = optimize_placement(problem, config)
        second = optimize_placement(problem, config)
        self.assertEqual(first["status"], "candidates_generated")
        self.assertEqual(first["candidate_count"], 3)
        self.assertEqual(first["feasible_candidate_count"], 3)
        self.assertEqual(first["candidates"], second["candidates"])
        self.assertEqual(first["selected_candidate_id"], first["candidates"][0]["candidate_id"])
        self.assertEqual(
            first["pareto_optimal_candidate_count"],
            sum(candidate["pareto_front"] == 1 for candidate in first["candidates"]),
        )
        independent_quality = compare_candidate_quality(problem, first["candidates"], config)
        independently_ranked = {
            candidate["candidate_id"]: candidate["pareto_front"]
            for candidate in independent_quality["candidates"]
        }
        self.assertEqual(
            {candidate["candidate_id"]: candidate["pareto_front"] for candidate in first["candidates"]},
            independently_ranked,
        )
        independently_ranked_fractional_scores = {
            candidate["candidate_id"]: candidate["fractional_rank_score"]
            for candidate in independent_quality["candidates"]
        }
        for candidate in first["candidates"]:
            self.assertAlmostEqual(
                candidate["fractional_rank_score"],
                independently_ranked_fractional_scores[candidate["candidate_id"]],
            )
        expected_order = sorted(first["candidates"], key=lambda candidate: (
            candidate["hard_violation_count"],
            candidate["pareto_front"],
            candidate["fractional_rank_score"],
            _scalar_score(candidate["objectives"], config),
            candidate["candidate_id"],
        ))
        self.assertEqual(
            [candidate["candidate_id"] for candidate in first["candidates"]],
            [candidate["candidate_id"] for candidate in expected_order],
        )
        self.assertEqual(
            [candidate["candidate_id"] for candidate in first["candidates"]],
            [candidate["candidate_id"] for candidate in independent_quality["candidates"]],
        )
        self.assertTrue(all(candidate["algorithm"] == "constructive-grid+simulated-annealing-v12"
                            for candidate in first["candidates"]))
        self.assertEqual(first["engine_version"], "0.3.28")
        self.assertEqual(first["search_archive"]["capacity_per_seed"], 16)
        self.assertTrue(all(
            row["retained_count"] >= 1
            for row in first["search_archive"]["seed_summaries"]
        ))
        self.assertTrue(all(
            row["full_hard_status_consistent"]
            for row in first["search_archive"]["seed_summaries"]
        ))
        self.assertIn("Pareto front ascending", first["fitness_order"][1])
        self.assertIn("fractional rank", first["fitness_order"][2])
        self.assertIn("edge_access_cost", first["fitness_order"][3])
        self.assertEqual(
            first["optimizer_weights"]["differential_pair"],
            config.differential_pair_weight,
        )
        self.assertTrue(all(candidate["hard_violation_count"] == 0 for candidate in first["candidates"]))
        self.assertTrue(any(candidate["poses"] != first["candidates"][0]["poses"]
                            for candidate in first["candidates"][1:]))

    def test_incremental_cluster_cost_uses_connectivity_weights(self):
        candidate = Pose(0, 0, 0, "top")
        placed = {
            "near": Pose(1, 0, 0, "top"),
            "far": Pose(100, 0, 0, "top"),
        }

        weighted_cost = _incremental_cluster_cost(
            "candidate", candidate, placed, {"near": 9.0, "far": 1.0}
        )

        self.assertAlmostEqual(weighted_cost, 10.9)
        self.assertNotEqual(weighted_cost, _incremental_cluster_cost(
            "candidate", candidate, placed, {"near": 1.0, "far": 9.0}
        ))

    def test_incremental_cluster_cost_falls_back_to_equal_weights_when_all_weights_are_nonpositive(self):
        candidate = Pose(0, 0, 0, "top")
        placed = {
            "near": Pose(1, 0, 0, "top"),
            "far": Pose(100, 0, 0, "top"),
        }

        zero_weight_cost = _incremental_cluster_cost(
            "candidate", candidate, placed, {"near": 0.0, "far": 0.0}
        )
        negative_weight_cost = _incremental_cluster_cost(
            "candidate", candidate, placed, {"near": -9.0, "far": -1.0}
        )

        self.assertEqual(zero_weight_cost, 50.5)
        self.assertEqual(negative_weight_cost, zero_weight_cost)

    def test_incremental_cluster_cost_clamps_negative_weights_when_positive_weight_exists(self):
        candidate = Pose(0, 0, 0, "top")
        placed = {
            "near": Pose(1, 0, 0, "top"),
            "far": Pose(100, 0, 0, "top"),
        }

        cost = _incremental_cluster_cost(
            "candidate", candidate, placed, {"near": 4.0, "far": -3.0}
        )

        self.assertEqual(cost, 1.0)

    def test_edge_access_cost_matches_rectangle_distance(self):
        problem = test_problem()
        pose = Pose(3.0, 7.0, 0, "top")

        self.assertAlmostEqual(_edge_access_cost(problem, {"c-j1": pose}), 3.0)

    def test_edge_access_cost_uses_concave_outline_segments(self):
        problem = test_problem()
        concave_outline = (
            Point(0, 0),
            Point(10, 0),
            Point(10, 4),
            Point(4, 4),
            Point(4, 10),
            Point(0, 10),
        )
        problem = replace(problem, board_outline=concave_outline)
        pose = Pose(3.0, 8.0, 0, "top")

        self.assertAlmostEqual(_edge_access_cost(problem, {"c-j1": pose}), 1.0)

    def test_edge_access_cost_uses_slanted_outline_segments(self):
        problem = test_problem()
        triangle_outline = (
            Point(0, 0),
            Point(10, 0),
            Point(5, 10),
        )
        problem = replace(problem, board_outline=triangle_outline)
        pose = Pose(3.0, 4.0, 0, "top")

        self.assertAlmostEqual(_edge_access_cost(problem, {"c-j1": pose}), math.sqrt(0.8))

    def test_edge_access_cost_ignores_non_interface_component_poses(self):
        problem = test_problem()
        interface_pose = Pose(3.0, 7.0, 0, "top")
        near_edge_non_interface = Pose(1.0, 1.0, 0, "top")
        far_from_edge_non_interface = Pose(12.0, 9.0, 0, "top")

        near_cost = _edge_access_cost(
            problem,
            {"c-j1": interface_pose, "c-u1": near_edge_non_interface},
        )
        far_cost = _edge_access_cost(
            problem,
            {"c-j1": interface_pose, "c-u1": far_from_edge_non_interface},
        )

        self.assertEqual(near_cost, far_cost)

    def test_initial_edge_access_cost_only_affects_interface_candidates(self):
        problem = test_problem()
        shared = {
            "candidate_count": 2,
            "iterations_per_candidate": 1,
            "random_seed": 13,
            "grid_step_mm": 3.0,
            "initial_grid_step_mm": 3.0,
            "net_length_weight": 0.0,
            "cluster_compactness_weight": 0.0,
            "relation_weight": 0.0,
        }
        no_edge_weight = OptimizerConfig(**shared, edge_access_weight=0.0)
        interface_edge_weight = OptimizerConfig(**shared, edge_access_weight=1.0)

        with (
            patch("tools.placement_engine._incremental_net_cost", return_value=0.0),
            patch("tools.placement_engine._incremental_cluster_cost", return_value=0.0),
            patch("tools.placement_engine._incremental_relation_cost", return_value=0.0),
            patch("tools.placement_engine._single_pose_violations", return_value=[]),
        ):
            baseline, baseline_failure = _construct_initial(
                problem, no_edge_weight, no_edge_weight.random_seed, 0
            )
            candidate, candidate_failure = _construct_initial(
                problem, interface_edge_weight, interface_edge_weight.random_seed, 0
            )

        self.assertIsNone(baseline_failure)
        self.assertIsNone(candidate_failure)
        self.assertIsNotNone(baseline)
        self.assertIsNotNone(candidate)
        for component_id in ("c-u1", "c-c1", "c-r1"):
            self.assertEqual(baseline[component_id], candidate[component_id])

    def test_search_diagnostics_partition_proposals_without_changing_determinism(self):
        problem = test_problem()
        config = OptimizerConfig(
            candidate_count=2,
            iterations_per_candidate=40,
            random_seed=81,
            edge_clearance_mm=0.25,
        )

        first = optimize_placement(problem, config)
        second = optimize_placement(problem, config)

        self.assertEqual(first["candidates"], second["candidates"])
        for candidate in first["candidates"]:
            diagnostics = candidate["search_diagnostics"]
            self.assertEqual(diagnostics["proposed_move_count"], config.iterations_per_candidate)
            self.assertEqual(
                diagnostics["proposed_move_count"],
                diagnostics["geometry_rejected_move_count"]
                + diagnostics["hard_relation_rejected_move_count"]
                + diagnostics["scored_move_count"],
            )
            self.assertEqual(
                diagnostics["scored_move_count"],
                diagnostics["accepted_non_uphill_move_count"]
                + diagnostics["accepted_uphill_move_count"]
                + diagnostics["rejected_uphill_move_count"],
            )
            self.assertEqual(
                diagnostics["coordinated_proposed_move_count"],
                diagnostics["coordinated_geometry_rejected_move_count"]
                + diagnostics["coordinated_hard_relation_rejected_move_count"]
                + diagnostics["coordinated_scored_move_count"],
            )
            self.assertEqual(
                diagnostics["coordinated_scored_move_count"],
                diagnostics["coordinated_accepted_move_count"]
                + diagnostics["coordinated_rejected_uphill_move_count"],
            )
            self.assertEqual(
                diagnostics["coordinated_proposed_move_count"],
                diagnostics["coordinated_accepted_move_count"]
                + diagnostics["coordinated_rejected_move_count"],
            )
            self.assertGreaterEqual(diagnostics["best_score_iteration"], 0)
            self.assertLessEqual(diagnostics["best_score_iteration"], config.iterations_per_candidate)

    def test_adaptive_search_batches_are_deterministic_and_spend_the_eligible_budget(self):
        problem = test_problem()
        config = OptimizerConfig(
            candidate_count=3,
            iterations_per_candidate=18,
            adaptive_search_batch_size=3,
            random_seed=97,
            edge_clearance_mm=0.25,
        )

        first = optimize_placement(problem, config)
        second = optimize_placement(problem, config)

        self.assertEqual(first["candidates"], second["candidates"])
        self.assertEqual(first["search_budget"], second["search_budget"])
        budget = first["search_budget"]
        self.assertEqual(budget["mode"], "adaptive_batches_v1")
        self.assertEqual(budget["requested_proposal_count"], 54)
        self.assertEqual(budget["eligible_proposal_count"], 54)
        self.assertEqual(budget["actual_proposal_count"], 54)
        self.assertEqual(
            budget["batches"][:3],
            [
                {"candidate_index": 0, "proposal_count": 3},
                {"candidate_index": 1, "proposal_count": 3},
                {"candidate_index": 2, "proposal_count": 3},
            ],
        )
        self.assertEqual(
            sum(candidate["iteration"] for candidate in first["candidates"]),
            budget["actual_proposal_count"],
        )
        for candidate in first["candidates"]:
            self.assertEqual(
                candidate["search_diagnostics"]["proposed_move_count"],
                candidate["iteration"],
            )

    def test_adaptive_search_requires_valid_batch_and_multiple_candidates(self):
        invalid = (
            {"candidate_count": 1, "iterations_per_candidate": 8, "adaptive_search_batch_size": 2},
            {"candidate_count": 2, "iterations_per_candidate": 8, "adaptive_search_batch_size": 8},
            {"candidate_count": 2, "iterations_per_candidate": 8, "adaptive_search_batch_size": True},
        )
        for values in invalid:
            with self.subTest(values=values), self.assertRaisesRegex(ValueError, "Adaptive search"):
                OptimizerConfig(**values).validate()

    def test_optimizer_integer_settings_reject_booleans(self):
        invalid_fields = ("candidate_count", "iterations_per_candidate", "random_seed")
        for field_name in invalid_fields:
            with self.subTest(field=field_name), self.assertRaisesRegex(ValueError, "integer"):
                OptimizerConfig(**{field_name: True}).validate()

    def test_optimizer_numeric_settings_reject_booleans(self):
        invalid_fields = (
            "grid_step_mm",
            "initial_grid_step_mm",
            "edge_clearance_mm",
            "net_length_weight",
            "cluster_compactness_weight",
            "relation_weight",
            "congestion_weight",
            "edge_access_weight",
            "differential_pair_weight",
            "initial_temperature",
            "minimum_temperature",
            "congestion_grid_size_mm",
            "congestion_min_box_dimension_mm",
            "coordinated_move_probability",
        )
        for field_name in invalid_fields:
            with self.subTest(field=field_name), self.assertRaisesRegex(ValueError, "numbers, not booleans"):
                OptimizerConfig(**{field_name: True}).validate()

    def test_search_diagnostics_leave_preexisting_seeded_pose_trajectory_unchanged(self):
        problem = test_problem()
        config = OptimizerConfig(
            candidate_count=2,
            iterations_per_candidate=32,
            random_seed=83,
            grid_step_mm=1.5,
            edge_clearance_mm=0.25,
        )

        with patch("tools.placement_engine.ENGINE_VERSION", "0.3.9"):
            pre_diagnostic_result = optimize_placement(problem, config)
        post_diagnostic_result = optimize_placement(problem, config)

        pre_by_seed = {row["seed"]: row for row in pre_diagnostic_result["candidates"]}
        post_by_seed = {row["seed"]: row for row in post_diagnostic_result["candidates"]}
        self.assertEqual(set(pre_by_seed), set(post_by_seed))
        for seed in pre_by_seed:
            self.assertEqual(pre_by_seed[seed]["poses"], post_by_seed[seed]["poses"])
            self.assertEqual(pre_by_seed[seed]["objectives"], post_by_seed[seed]["objectives"])
            self.assertEqual(pre_by_seed[seed]["search_diagnostics"], post_by_seed[seed]["search_diagnostics"])

    def test_zero_coordinated_move_probability_preserves_single_component_search(self):
        problem = test_problem()
        config = OptimizerConfig(
            candidate_count=3,
            iterations_per_candidate=160,
            random_seed=37,
            grid_step_mm=1.5,
            edge_clearance_mm=0.25,
            coordinated_move_probability=0.0,
        )

        with patch("tools.placement_engine.ENGINE_VERSION", "0.3.11"), patch(
            "tools.placement_engine.ALGORITHM_ID", "constructive-grid+simulated-annealing-v10"
        ):
            result = optimize_placement(problem, config)

        digest = hashlib.sha256(
            json.dumps(result, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        self.assertEqual(digest, "1c28b53ebe4d7c38f5bf786077c0647c3b3c15d57939a16c5bf591da7c9dce39")
        self.assertTrue(all(
            candidate["search_diagnostics"]["coordinated_proposed_move_count"] == 0
            for candidate in result["candidates"]
        ))
        first_seed = next(candidate for candidate in result["candidates"] if candidate["seed"] == 37)
        first_seed_poses = {
            component_id: Pose(**pose)
            for component_id, pose in first_seed["poses"].items()
        }
        self.assertEqual(
            _candidate_digest(problem, first_seed_poses, config, 0, engine_version="0.3.11")[:20],
            first_seed["candidate_id"],
        )

    def test_coordinated_move_probability_is_bounded(self):
        for value in (-0.01, 1.01):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "probability must be in 0..1"):
                OptimizerConfig(coordinated_move_probability=value).validate()

    def test_coordinated_translation_moves_connected_components_atomically(self):
        problem = test_problem()
        config = OptimizerConfig(
            candidate_count=1,
            iterations_per_candidate=1,
            random_seed=83,
            grid_step_mm=1.5,
            edge_clearance_mm=0.25,
            coordinated_move_probability=1.0,
        )
        initial, failure = _construct_initial(problem, config, config.random_seed, 0)
        self.assertIsNone(failure)

        class ControlledRandom:
            def __init__(self):
                self.gaussian_samples = iter((-2.0, 0.0))

            def random(self):
                return 0.0

            def choice(self, rows):
                return next(
                    row for row in rows
                    if {row[0].component_id, row[1].component_id} == {"c-c1", "c-j1"}
                )

            def gauss(self, _mean, _scale):
                return next(self.gaussian_samples)

        state = _start_anneal(problem, initial, config, ControlledRandom())
        before, _ = score_candidate(problem, state.current, config)

        _advance_anneal(problem, config, state, 1)

        after, violations = score_candidate(problem, state.current, config)
        self.assertEqual(violations, ())
        self.assertEqual(state.diagnostics["scored_move_count"], 1)
        self.assertEqual(state.diagnostics["coordinated_proposed_move_count"], 1)
        self.assertEqual(state.diagnostics["coordinated_scored_move_count"], 1)
        self.assertEqual(state.diagnostics["coordinated_accepted_move_count"], 1)
        self.assertEqual(state.diagnostics["coordinated_rejected_move_count"], 0)
        self.assertLess(_scalar_score(after.objective_vector, config), _scalar_score(before.objective_vector, config))
        moved = {
            component_id for component_id in initial
            if initial[component_id] != state.current[component_id]
        }
        self.assertEqual(moved, {"c-c1", "c-j1"})
        for component_id in moved:
            self.assertAlmostEqual(state.current[component_id].x_mm - initial[component_id].x_mm, -2.0)
            self.assertAlmostEqual(state.current[component_id].y_mm - initial[component_id].y_mm, 0.0)

    def test_coordinated_translation_rejects_collision_without_partial_move(self):
        problem = test_problem()
        config = OptimizerConfig(
            candidate_count=1,
            iterations_per_candidate=1,
            random_seed=83,
            grid_step_mm=1.5,
            edge_clearance_mm=0.25,
            coordinated_move_probability=1.0,
        )
        initial, failure = _construct_initial(problem, config, config.random_seed, 0)
        self.assertIsNone(failure)

        class InvalidTranslationRandom:
            def __init__(self):
                self.gaussian_samples = iter((-8.0, -1.0))

            def random(self):
                return 0.0

            def choice(self, rows):
                return next(
                    row for row in rows
                    if {row[0].component_id, row[1].component_id} == {"c-c1", "c-j1"}
                )

            def gauss(self, _mean, _scale):
                return next(self.gaussian_samples)

        state = _start_anneal(problem, initial, config, InvalidTranslationRandom())
        original = dict(state.current)

        _advance_anneal(problem, config, state, 1)

        self.assertEqual(state.current, original)
        self.assertEqual(state.diagnostics["scored_move_count"], 0)
        self.assertEqual(state.diagnostics["geometry_rejected_move_count"], 1)
        self.assertEqual(state.diagnostics["coordinated_proposed_move_count"], 1)
        self.assertEqual(state.diagnostics["coordinated_scored_move_count"], 0)
        self.assertEqual(state.diagnostics["coordinated_accepted_move_count"], 0)
        self.assertEqual(state.diagnostics["coordinated_rejected_move_count"], 1)
        self.assertEqual(state.diagnostics["coordinated_geometry_rejected_move_count"], 1)

    def test_hard_near_group_can_translate_without_direct_mutual_nets(self):
        problem, initial = hard_near_group_problem()
        problem.validate()
        config = OptimizerConfig(
            candidate_count=1, iterations_per_candidate=1,
            edge_clearance_mm=0, coordinated_move_probability=1.0,
        )

        class GroupTranslationRandom:
            def __init__(self):
                self.offsets = iter((1.0, 0.0))

            def random(self):
                return 0.0

            def choice(self, groups):
                return next(group for group in groups if len(group) == 3)

            def gauss(self, _mean, _scale):
                return next(self.offsets)

        # Moving only the first two parts by this same delta violates the third part's near limit.
        partial = dict(initial)
        for component_id in ("c-a", "c-b"):
            pose = partial[component_id]
            partial[component_id] = replace(pose, x_mm=pose.x_mm + 1.0)
        self.assertTrue(any(row.code == "hard_near_relation" for row in hard_violations(problem, partial)))
        before, violations = score_candidate(problem, initial, config)
        self.assertEqual(violations, ())
        state = _start_anneal(problem, initial, config, GroupTranslationRandom())

        _advance_anneal(problem, config, state, 1)

        after, violations = score_candidate(problem, state.current, config)
        self.assertEqual(violations, ())
        self.assertLess(after.objective_vector["weighted_hpwl_mm"], before.objective_vector["weighted_hpwl_mm"])
        self.assertEqual(state.diagnostics["coordinated_accepted_move_count"], 1)
        self.assertEqual(state.current["c-d"], initial["c-d"])
        for component_id in ("c-a", "c-b", "c-c"):
            self.assertEqual(state.current[component_id], replace(initial[component_id], x_mm=initial[component_id].x_mm + 1))

    def test_partial_hard_near_rejects_an_irreparable_prefix_before_last_member(self):
        problem, _unused_initial = hard_near_group_problem()
        placed = {"c-a": Pose(2, 2, 0, "top"), "c-d": problem.components[-1].fixed_pose}
        proposal = Pose(8, 2, 0, "top")
        polygons = {
            component_id: tuple(Point(point.x_mm + pose.x_mm, point.y_mm + pose.y_mm)
                                for point in problem.geometries[f"g-{component_id[-1]}"].courtyard)
            for component_id, pose in placed.items()
        }
        component = next(item for item in problem.components if item.component_id == "c-b")

        violations = _single_pose_violations(problem, component, proposal, placed, polygons, 0)
        prefix_violations = hard_violations(problem, {**placed, "c-b": proposal}, require_complete=False)

        self.assertTrue(any(item.code == "hard_near_relation" for item in violations))
        self.assertTrue(any(item.code == "hard_near_relation" for item in prefix_violations))
        self.assertNotIn("c-c", placed)

    def test_partial_same_side_rejects_conflict_without_waiting_for_third_member(self):
        problem, _unused_initial = hard_near_group_problem()
        problem = replace(problem, relations=(replace(problem.relations[0], kind="same_side"),),
                          components=tuple(replace(component, side="fixed")
                                           for component in problem.components))
        component = next(item for item in problem.components if item.component_id == "c-b")
        placed = {"c-a": Pose(2, 2, 0, "top")}

        violations = _single_pose_violations(problem, component, Pose(5, 2, 0, "bottom"), placed, {}, 0)
        prefix_violations = hard_violations(
            problem, {**placed, "c-b": Pose(5, 2, 0, "bottom")}, require_complete=False,
        )

        self.assertTrue(any(item.code == "hard_side_relation" for item in violations))
        self.assertTrue(any(item.code == "hard_side_relation" for item in prefix_violations))

    def test_partial_hard_relation_checks_ignore_placed_components_outside_the_relation(self):
        problem, _unused_initial = hard_near_group_problem()
        component = next(item for item in problem.components if item.component_id == "c-a")
        placed = {"c-d": problem.components[-1].fixed_pose}

        violations = _single_pose_violations(problem, component, Pose(2, 2, 0, "top"), placed, {}, 0)

        self.assertFalse(any(item.code.startswith("hard_") for item in violations))

    def test_hard_near_initialization_generates_three_seed_candidates_without_movable_coordinates(self):
        from tools.placement_verifier import verify_candidate_geometry

        problem, _unused_initial = hard_near_group_problem()
        self.assertTrue(all(component.fixed_pose is None for component in problem.components if not component.locked))
        for seed in (47, 83, 137):
            with self.subTest(seed=seed):
                config = OptimizerConfig(
                    candidate_count=1, iterations_per_candidate=24,
                    grid_step_mm=0.5, initial_grid_step_mm=0.5,
                    random_seed=seed, edge_clearance_mm=0, coordinated_move_probability=0.8,
                )
                first = optimize_placement(problem, config)
                second = optimize_placement(problem, config)

                self.assertEqual(first, second)
                self.assertEqual(first["failed_starts"], [])
                self.assertEqual(first["candidate_count"], 1)
                self.assertEqual(first["feasible_candidate_count"], 1)
                candidate = first["candidates"][0]
                self.assertEqual(candidate["poses"]["c-d"], asdict(problem.components[-1].fixed_pose))
                verified = verify_candidate_geometry(problem, candidate, edge_clearance_mm=0)
                self.assertEqual(verified["independent_geometry_violation_count"], 0)

    def test_unrelated_initialization_keeps_pre_v12_pose_trajectory(self):
        problem = test_problem()
        snapshots = {}
        for seed in (47, 83, 137):
            config = OptimizerConfig(candidate_count=1, iterations_per_candidate=24,
                                     grid_step_mm=1.5, edge_clearance_mm=0.25, random_seed=seed)
            poses, failure = _construct_initial(problem, config, seed, 0)
            self.assertIsNone(failure)
            snapshots[str(seed)] = {key: asdict(pose) for key, pose in sorted(poses.items())}
        digest = hashlib.sha256(json.dumps(snapshots, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        self.assertEqual(digest, "0f489b77f1da027fe31cff8dede2886a3c11ab17bf30b32ab723887b41e105bc")

    def test_hard_near_impossible_grid_reports_enumeration_exhaustion_without_relaxing_rules(self):
        problem, _unused_initial = hard_near_group_problem()
        problem = replace(problem, relations=(replace(problem.relations[0], maximum_distance_mm=0.5),))
        config = OptimizerConfig(candidate_count=1, iterations_per_candidate=2,
                                 grid_step_mm=0.5, edge_clearance_mm=0, random_seed=83)

        result = optimize_placement(problem, config)

        self.assertEqual(result["candidate_count"], 0)
        self.assertEqual(result["feasible_candidate_count"], 0)
        self.assertIn("enumerated poses were exhausted", result["failed_starts"][0]["reason"])
        self.assertIn("does not prove continuous-layout infeasibility", result["failed_starts"][0]["reason"])
        self.assertEqual(problem.relations[0].maximum_distance_mm, 0.5)

    def test_conflicting_partial_locked_relations_fail_before_grid_enumeration(self):
        problem, initial = hard_near_group_problem()
        for kind, second_pose in (("near", Pose(8, 2, 0, "top")),
                                  ("same_side", Pose(5, 2, 0, "bottom"))):
            with self.subTest(kind=kind):
                relation = replace(problem.relations[0], kind=kind)
                components = tuple(
                    replace(component, locked=True, side="fixed", fixed_pose=(
                        second_pose if component.component_id == "c-b" else initial[component.component_id]
                    )) if component.component_id in {"c-a", "c-b"} else component
                    for component in problem.components
                )
                partial_locked = replace(problem, components=components, relations=(relation,))
                partial_locked.validate()
                with patch("tools.placement_engine._grid_values", side_effect=AssertionError("No grid enumeration expected")):
                    poses, failure = _construct_initial(partial_locked, OptimizerConfig(edge_clearance_mm=0), 83, 0)
                self.assertIsNone(poses)
                self.assertIn("hard_near_relation" if kind == "near" else "hard_side_relation", failure)

    def test_all_locked_valid_hard_near_members_remain_unchanged(self):
        problem, initial = hard_near_group_problem()
        problem = replace(problem, components=tuple(
            replace(component, locked=True, fixed_pose=initial[component.component_id])
            for component in problem.components
        ))

        result = optimize_placement(problem, OptimizerConfig(candidate_count=1, iterations_per_candidate=2,
                                                            edge_clearance_mm=0, random_seed=83))

        self.assertEqual(result["feasible_candidate_count"], 1)
        self.assertEqual(result["candidates"][0]["poses"], {key: asdict(value) for key, value in initial.items()})
        self.assertEqual(result["candidates"][0]["search_diagnostics"]["proposed_move_count"], 0)

    def test_unknown_hard_near_is_not_promoted_by_partial_prefix_checks(self):
        problem, _unused_initial = hard_near_group_problem()
        problem = replace(problem, relations=(replace(problem.relations[0], status="unknown",
                                                      evidence=evidence("unknown", "pending-near-rule")),))
        config = OptimizerConfig(candidate_count=1, iterations_per_candidate=2,
                                 exploratory_only=True, edge_clearance_mm=0)

        with patch("tools.placement_engine._grid_values", side_effect=AssertionError("No grid enumeration expected")):
            result = optimize_placement(problem, config)

        self.assertEqual(result["candidate_count"], 0)
        self.assertIn("unknown_hard_relation", result["failed_starts"][0]["reason"])

    def test_overlapping_hard_near_relations_initialize_without_mutable_coordinates(self):
        from tools.placement_verifier import verify_candidate_geometry

        problem, _unused_initial = hard_near_group_problem()
        problem = replace(problem, relations=(*problem.relations, replace(
            problem.relations[0], relation_id="overlapping-bcd", components=("c-b", "c-c", "c-d"),
            maximum_distance_mm=4.0,
        )))
        for seed in (47, 83, 137):
            with self.subTest(seed=seed):
                result = optimize_placement(problem, OptimizerConfig(
                    candidate_count=1, iterations_per_candidate=16,
                    grid_step_mm=0.5, edge_clearance_mm=0, random_seed=seed,
                ))
                self.assertEqual(result["candidate_count"], 1)
                candidate = result["candidates"][0]
                self.assertEqual(candidate["hard_violation_count"], 0)
                self.assertEqual(verify_candidate_geometry(problem, candidate, edge_clearance_mm=0)[
                    "independent_geometry_violation_count"], 0)

    def test_tight_overlapping_relation_grid_failure_stays_explicit(self):
        problem, _unused_initial = hard_near_group_problem()
        problem = replace(problem, relations=(*problem.relations, replace(
            problem.relations[0], relation_id="tight-overlapping-bcd", components=("c-b", "c-c", "c-d"),
            maximum_distance_mm=3.0,
        )))
        config = OptimizerConfig(candidate_count=1, iterations_per_candidate=2,
                                 grid_step_mm=0.5, edge_clearance_mm=0, random_seed=137)

        result = optimize_placement(problem, config)

        self.assertEqual(result["candidate_count"], 0)
        self.assertIn("enumerated poses were exhausted", result["failed_starts"][0]["reason"])
        self.assertIn("does not prove continuous-layout infeasibility", result["failed_starts"][0]["reason"])

    def test_hard_near_pad_groups_remain_rejected_by_model_validation(self):
        problem, _unused_initial = hard_near_group_problem()
        relation = replace(problem.relations[0], pad_groups=(
            (("c-a", "a-1"),), (("c-b", "b-1"), ("c-c", "c-1")),
        ))

        with self.assertRaisesRegex(ValueError, "two nonempty pad groups on a soft near relation"):
            replace(problem, relations=(relation,)).validate()

    def test_hard_near_group_inventory_includes_transitive_closures(self):
        problem, _initial = hard_near_group_problem()
        template = problem.relations[0]
        problem = replace(problem, relations=(
            replace(template, relation_id="ab", components=("c-a", "c-b")),
            replace(template, relation_id="bc", components=("c-b", "c-c")),
        ))

        groups = _coordinated_move_groups(problem)
        reordered = replace(problem, components=tuple(reversed(problem.components)), relations=tuple(
            replace(relation, components=tuple(reversed(relation.components)))
            for relation in reversed(problem.relations)
        ))

        identities = lambda rows: tuple(tuple(item.component_id for item in group) for group in rows)
        self.assertEqual(identities(groups), (("c-a", "c-b"), ("c-a", "c-b", "c-c"), ("c-b", "c-c")))
        self.assertEqual(identities(groups), identities(_coordinated_move_groups(reordered)))

    def test_near_group_inventory_does_not_promote_unknown_soft_or_side_relations(self):
        problem, _initial = hard_near_group_problem()
        template = problem.relations[0]
        relations = (
            replace(template, status="unknown", evidence=evidence("unknown", "pending-rule")),
            replace(template, hard=False),
            replace(template, kind="same_side"),
        )
        for relation in relations:
            with self.subTest(hard=relation.hard, status=relation.status, kind=relation.kind):
                self.assertEqual(_coordinated_move_groups(replace(problem, relations=(relation,))), ())

    def test_hard_near_group_never_moves_locked_member_or_bypasses_external_relation(self):
        problem, initial = hard_near_group_problem()
        problem = replace(problem, relations=(*problem.relations, Relation(
            "group-to-locked-part", "near", ("c-a", "c-d"), math.sqrt(197), True,
            "user", evidence("user", "fixed-connector-locality"),
        )))
        config = OptimizerConfig(candidate_count=1, iterations_per_candidate=1,
                                 edge_clearance_mm=0, coordinated_move_probability=1.0)

        class AwayFromLockedRandom:
            def __init__(self):
                self.offsets = iter((-1.0, 0.0))

            def random(self):
                return 0.0

            def choice(self, groups):
                return next(group for group in groups if len(group) == 3)

            def gauss(self, _mean, _scale):
                return next(self.offsets)

        state = _start_anneal(problem, initial, config, AwayFromLockedRandom())
        self.assertFalse(any(component.locked for group in state.coordinated_groups for component in group))
        self.assertEqual(hard_violations(problem, initial), ())

        _advance_anneal(problem, config, state, 1)

        self.assertEqual(state.current, initial)
        self.assertEqual(state.diagnostics["coordinated_hard_relation_rejected_move_count"], 1)
        self.assertEqual(state.diagnostics["coordinated_rejected_move_count"], 1)
        self.assertEqual(state.diagnostics["scored_move_count"], 0)

    def test_hard_near_group_translation_rejects_boundary_without_partial_move(self):
        problem, initial = hard_near_group_problem()
        config = OptimizerConfig(candidate_count=1, iterations_per_candidate=1,
                                 edge_clearance_mm=0, coordinated_move_probability=1.0)

        class OutsideBoardRandom:
            def __init__(self):
                self.offsets = iter((0.0, 8.0))

            def random(self):
                return 0.0

            def choice(self, groups):
                return next(group for group in groups if len(group) == 3)

            def gauss(self, _mean, _scale):
                return next(self.offsets)

        state = _start_anneal(problem, initial, config, OutsideBoardRandom())

        _advance_anneal(problem, config, state, 1)

        self.assertEqual(state.current, initial)
        self.assertEqual(state.best, initial)
        self.assertEqual(state.diagnostics["coordinated_geometry_rejected_move_count"], 1)
        self.assertEqual(state.diagnostics["coordinated_rejected_move_count"], 1)
        self.assertEqual(state.diagnostics["scored_move_count"], 0)

    def test_hard_near_group_segmented_search_is_deterministic_and_keeps_full_hard_gates(self):
        problem, initial = hard_near_group_problem()
        problem = replace(problem, hard_rules_verified=False,
                          hard_rules_evidence=evidence("unknown", "unsigned-rule-pack"),
                          unknown_hard_constraints=("Target stackup not confirmed",))
        config = OptimizerConfig(candidate_count=1, iterations_per_candidate=60,
                                 edge_clearance_mm=0, coordinated_move_probability=0.8,
                                 exploratory_only=True)
        continuous = _start_anneal(problem, initial, config, random.Random(47))
        segmented = _start_anneal(problem, initial, config, random.Random(47))

        _advance_anneal(problem, config, continuous, 60)
        for steps in (17, 11, 32):
            _advance_anneal(problem, config, segmented, steps)

        self.assertEqual(continuous.current, segmented.current)
        self.assertEqual(continuous.best, segmented.best)
        self.assertEqual(continuous.diagnostics, segmented.diagnostics)
        self.assertEqual(continuous.pareto_archive, segmented.pareto_archive)
        self.assertGreater(continuous.diagnostics["coordinated_accepted_move_count"], 0)
        score, violations = score_candidate(problem, continuous.best, config)
        self.assertEqual(score.hard_violation_count, 2)
        self.assertEqual({row.code for row in violations}, {"unverified_hard_rules", "unknown_hard_constraint"})

    def test_segmented_anneal_matches_one_continuous_run(self):
        problem = test_problem()
        config = OptimizerConfig(
            candidate_count=1,
            iterations_per_candidate=80,
            random_seed=83,
            grid_step_mm=1.5,
            edge_clearance_mm=0.25,
        )
        initial, failure = _construct_initial(problem, config, config.random_seed, 0)
        self.assertIsNone(failure)

        continuous = _anneal(problem, initial, config, random.Random(config.random_seed))
        segmented_state = _start_anneal(problem, initial, config, random.Random(config.random_seed))
        _advance_anneal(problem, config, segmented_state, 17)
        _advance_anneal(problem, config, segmented_state, 21)
        _advance_anneal(problem, config, segmented_state, 42)

        self.assertEqual(segmented_state.best, continuous[0])
        self.assertEqual(segmented_state.diagnostics, continuous[2])
        self.assertEqual(segmented_state.diagnostics["proposed_move_count"], continuous[1])

    def test_adaptive_search_is_deterministic_and_uses_the_equal_total_budget(self):
        problem = test_problem()
        config = OptimizerConfig(
            candidate_count=3,
            iterations_per_candidate=37,
            adaptive_search_batch_size=10,
            random_seed=37,
            grid_step_mm=1.5,
            edge_clearance_mm=0.25,
        )

        first = optimize_placement(problem, config)
        second = optimize_placement(problem, config)

        self.assertEqual(first, second)
        budget = first["search_budget"]
        self.assertEqual(budget["mode"], "adaptive_batches_v1")
        self.assertEqual(budget["batch_size"], 10)
        self.assertEqual(budget["requested_proposal_count"], 111)
        self.assertEqual(budget["eligible_proposal_count"], 111)
        self.assertEqual(budget["actual_proposal_count"], 111)
        self.assertEqual(
            budget["batches"][:3],
            [
                {"candidate_index": 0, "proposal_count": 10},
                {"candidate_index": 1, "proposal_count": 10},
                {"candidate_index": 2, "proposal_count": 10},
            ],
        )
        self.assertTrue(all(1 <= row["proposal_count"] <= 10 for row in budget["batches"]))
        proposals_by_candidate = {
            index: sum(row["proposal_count"] for row in budget["batches"]
                       if row["candidate_index"] == index)
            for index in range(config.candidate_count)
        }
        self.assertGreater(len(set(proposals_by_candidate.values())), 1)
        for candidate in first["candidates"]:
            candidate_index = (candidate["seed"] - config.random_seed) // 104729
            expected = proposals_by_candidate[candidate_index]
            self.assertEqual(candidate["iteration"], expected)
            self.assertEqual(candidate["search_diagnostics"]["proposed_move_count"], expected)
            self.assertEqual(
                expected,
                candidate["search_diagnostics"]["geometry_rejected_move_count"]
                + candidate["search_diagnostics"]["hard_relation_rejected_move_count"]
                + candidate["search_diagnostics"]["scored_move_count"],
            )

    def test_adaptive_search_keeps_unknown_hard_constraints_infeasible(self):
        problem = replace(
            test_problem(),
            hard_rules_verified=False,
            hard_rules_evidence=evidence("unknown", "unknown-rules"),
            unknown_hard_constraints=("Enclosure clearance remains unknown",),
        )
        config = OptimizerConfig(
            candidate_count=2,
            iterations_per_candidate=20,
            adaptive_search_batch_size=5,
            random_seed=91,
            edge_clearance_mm=0.25,
            exploratory_only=True,
        )

        result = optimize_placement(problem, config)

        self.assertEqual(result["search_budget"]["actual_proposal_count"], 40)
        self.assertEqual(result["feasible_candidate_count"], 0)
        self.assertTrue(all(not candidate["feasible"] for candidate in result["candidates"]))
        self.assertTrue(all(any(
            violation["code"] in {"unknown_hard_constraint", "unverified_hard_rules"}
            for violation in candidate["violations"]
        ) for candidate in result["candidates"]))

    def test_adaptive_search_validation_requires_a_real_multi_candidate_partition(self):
        invalid_values = [0, 1.5, True, 40]
        for batch_size in invalid_values:
            with self.subTest(batch_size=batch_size):
                with self.assertRaisesRegex(ValueError, "Adaptive search requires"):
                    replace(
                        OptimizerConfig(candidate_count=2, iterations_per_candidate=40),
                        adaptive_search_batch_size=batch_size,
                    ).validate()

        with self.assertRaisesRegex(ValueError, "Adaptive search requires"):
            OptimizerConfig(
                candidate_count=1,
                iterations_per_candidate=40,
                adaptive_search_batch_size=10,
            ).validate()

    def test_adaptive_search_records_zero_actual_budget_for_locked_candidates(self):
        problem = test_problem()
        fixed_poses = (
            Pose(3, 3, 0, "top"),
            Pose(10, 3, 0, "top"),
            Pose(3, 12, 0, "top"),
            Pose(18, 10, 0, "top"),
        )
        problem = replace(
            problem,
            components=tuple(
                replace(component, locked=True, fixed_pose=pose)
                for component, pose in zip(problem.components, fixed_poses, strict=True)
            ),
        )

        result = optimize_placement(
            problem,
            OptimizerConfig(
                candidate_count=2,
                iterations_per_candidate=20,
                adaptive_search_batch_size=5,
                random_seed=31,
                edge_clearance_mm=0.25,
            ),
        )

        budget = result["search_budget"]
        self.assertEqual(budget["requested_proposal_count"], 40)
        self.assertEqual(budget["eligible_proposal_count"], 0)
        self.assertEqual(budget["actual_proposal_count"], 0)
        self.assertEqual(budget["batches"], [])
        self.assertTrue(all(candidate["iteration"] == 0 for candidate in result["candidates"]))

    def test_initial_placement_reserves_interface_access_before_controller(self):
        ordered = _initial_placement_order(test_problem())

        self.assertEqual(ordered[0].reference, "J1")

    def test_candidates_search_both_sides_when_component_side_is_unfixed(self):
        problem = test_problem()
        flexible_components = tuple(
            replace(component, side="fixed") for component in problem.components
        )
        problem = replace(problem, components=flexible_components)

        result = optimize_placement(
            problem,
            OptimizerConfig(
                candidate_count=3,
                iterations_per_candidate=1,
                random_seed=5,
                grid_step_mm=2,
                edge_clearance_mm=0.25,
            ),
        )

        candidate_sides = {
            pose["side"]
            for candidate in result["candidates"]
            for pose in candidate["poses"].values()
        }
        self.assertEqual(candidate_sides, {"top", "bottom"})
        self.assertTrue(all(candidate["hard_violation_count"] == 0
                            for candidate in result["candidates"]))

    def test_unknown_hard_constraints_and_unverified_inputs_block_solver(self):
        problem = test_problem()
        with self.assertRaisesRegex(ValueError, "Unknown hard constraints"):
            optimize_placement(PlacementProblem(**{
                **problem.__dict__,
                "unknown_hard_constraints": ("stackup not confirmed",),
            }))
        with self.assertRaisesRegex(ValueError, "G0 connectivity"):
            optimize_placement(PlacementProblem(**{
                **problem.__dict__,
                "connectivity_verified": False,
            }))

    def test_exploratory_candidates_keep_unknown_constraints_infeasible(self):
        problem = test_problem()
        exploratory_problem = replace(
            problem,
            hard_rules_verified=False,
            hard_rules_evidence=evidence("unknown", "unresolved-rule-pack"),
            unknown_hard_constraints=("USB pair impedance constraints need review",),
        )
        result = optimize_placement(
            exploratory_problem,
            OptimizerConfig(
                candidate_count=1,
                iterations_per_candidate=2,
                exploratory_only=True,
                edge_clearance_mm=0.25,
            ),
        )

        self.assertEqual(result["status"], "exploratory_candidates_generated")
        self.assertEqual(result["candidate_count"], 1)
        self.assertEqual(result["feasible_candidate_count"], 0)
        candidate = result["candidates"][0]
        self.assertFalse(candidate["feasible"])
        self.assertEqual(candidate["hard_violation_count"], 2)
        self.assertTrue(all(
            row["full_hard_status_consistent"]
            for row in result["search_archive"]["seed_summaries"]
        ))
        self.assertTrue(any(
            item["code"] in {"unknown_hard_constraint", "unverified_hard_rules"}
            for item in candidate["violations"]
        ))

    def test_higher_initial_temperature_records_more_uphill_acceptance_without_changing_seed_stream(self):
        problem = replace(
            test_problem(),
            hard_rules_verified=False,
            hard_rules_evidence=evidence("unknown", "unknown-rules"),
            unknown_hard_constraints=("External enclosure clearance remains unknown",),
        )
        baseline_config = OptimizerConfig(
            candidate_count=1,
            iterations_per_candidate=80,
            random_seed=37,
            grid_step_mm=1.5,
            edge_clearance_mm=0.25,
            exploratory_only=True,
        )
        hotter_config = replace(baseline_config, initial_temperature=2.0)

        baseline = optimize_placement(problem, baseline_config)
        hotter = optimize_placement(problem, hotter_config)
        baseline_candidate = baseline["candidates"][0]
        hotter_candidate = hotter["candidates"][0]

        self.assertEqual(baseline_candidate["seed"], hotter_candidate["seed"])
        self.assertEqual(baseline_candidate["search_diagnostics"]["proposed_move_count"], 80)
        self.assertEqual(hotter_candidate["search_diagnostics"]["proposed_move_count"], 80)
        self.assertGreater(
            hotter_candidate["search_diagnostics"]["accepted_uphill_move_count"],
            baseline_candidate["search_diagnostics"]["accepted_uphill_move_count"],
        )
        self.assertEqual(baseline["feasible_candidate_count"], 0)
        self.assertEqual(hotter["feasible_candidate_count"], 0)

    def test_pad_declared_net_must_match_exact_physical_endpoint_net(self):
        problem = test_problem()
        geometry = problem.geometries["g-u1"]
        first_pad = replace(geometry.pads[0], net_id="n-gnd")
        changed_geometry = replace(geometry, pads=(first_pad, *geometry.pads[1:]))
        geometries = {**problem.geometries, changed_geometry.geometry_id: changed_geometry}

        with self.assertRaisesRegex(ValueError, "declares net 'n-gnd', but its endpoint model declares 'n-vcc'"):
            replace(problem, geometries=geometries).validate()

    def test_physical_pad_cannot_belong_to_multiple_nets(self):
        problem = test_problem()
        duplicate_endpoint_net = Net(
            "n-other",
            (("c-u1", "u1-1"), ("c-r1", "r1-2")),
            0.2,
            "observed",
            evidence("observed", "native-netlist"),
        )

        with self.assertRaisesRegex(ValueError, "belongs to multiple nets"):
            replace(problem, nets=(*problem.nets, duplicate_endpoint_net)).validate()

    def test_missing_exact_footprint_geometry_blocks_solver(self):
        problem = test_problem()
        component = problem.components[0]
        unknown_geometry = FootprintGeometry(
            component.geometry_id, component.footprint_id, (), (), "unknown",
            evidence("unknown", "missing-library-source"))
        geometries = dict(problem.geometries)
        geometries[component.geometry_id] = unknown_geometry
        with self.assertRaisesRegex(ValueError, "geometry is unknown"):
            optimize_placement(PlacementProblem(**{**problem.__dict__, "geometries": geometries}))

    def test_padless_physical_component_requires_verified_classification(self):
        problem = test_problem()
        component = problem.components[0]
        geometry = problem.geometries[component.geometry_id]
        padless_geometry = replace(geometry, pads=())
        geometries = {component.geometry_id: padless_geometry}

        with self.assertRaisesRegex(ValueError, "requires explicit physical-only classification"):
            component.validate(geometries)

        classified_component = replace(
            component,
            physical_only=True,
            physical_classification_evidence=evidence("observed", "mechanical-drawing"),
        )
        classified_component.validate(geometries)

    def test_unnumbered_mechanical_pad_requires_nonplated_hole_evidence(self):
        hole = Pad(
            "mount-hole-1",
            None,
            None,
            0,
            0,
            2.75,
            2.75,
            "circle",
            evidence("observed", "mechanical-footprint"),
            plated=False,
            hole_diameter_mm=2.75,
        )
        hole.validate()

        with self.assertRaisesRegex(ValueError, "unnumbered pad requires observed"):
            replace(hole, plated=True).validate()

    def test_unknown_vendor_device_identity_remains_explicit(self):
        problem = test_problem()
        components = tuple(
            replace(component, device_id=None, semantic_status="unknown")
            for component in problem.components
        )

        self.assertTrue(replace(problem, components=components).validate() is None)

    def test_hard_component_collision_cannot_be_offset_by_soft_score(self):
        problem = test_problem()
        poses = {
            "c-u1": Pose(4, 4, 0, "top"),
            "c-c1": Pose(5, 5, 0, "top"),
            "c-r1": Pose(14, 4, 0, "top"),
            "c-j1": Pose(19, 4, 0, "top"),
        }
        violations = hard_violations(problem, poses, 0.2)
        self.assertTrue(any(item.code == "component_collision" for item in violations))

    def test_hole_to_hole_clearance_is_a_hard_constraint(self):
        problem = test_problem()
        geometries = dict(problem.geometries)
        for geometry_id in ("g-u1", "g-c1"):
            geometry = geometries[geometry_id]
            hole_pad = replace(geometry.pads[0], hole_diameter_mm=2.0, plated=True)
            geometries[geometry_id] = replace(
                geometry,
                pads=(hole_pad, *geometry.pads[1:]),
            )
        problem = replace(problem, geometries=geometries, minimum_hole_gap_mm=0.25)
        poses = {
            "c-u1": Pose(1, 1, 0, "top"),
            "c-c1": Pose(2.5, 1, 0, "top"),
            "c-r1": Pose(14, 4, 0, "top"),
            "c-j1": Pose(19, 4, 0, "top"),
        }

        violations = hard_violations(problem, poses)

        self.assertTrue(any(item.code == "hole_clearance" for item in violations))

    def test_hole_to_copper_clearance_is_a_hard_constraint(self):
        problem = test_problem()
        geometries = dict(problem.geometries)
        u1 = geometries["g-u1"]
        large_hole = replace(
            u1.pads[0],
            local_x_mm=4.8,
            local_y_mm=4.8,
            hole_diameter_mm=4.0,
            plated=True,
        )
        geometries["g-u1"] = replace(u1, pads=(large_hole, *u1.pads[1:]))
        c1 = geometries["g-c1"]
        geometries["g-c1"] = replace(
            c1,
            pads=(replace(c1.pads[0], net_id="n-gnd"), *c1.pads[1:]),
        )
        problem = replace(
            problem,
            geometries=geometries,
            minimum_hole_copper_clearance_mm=0.25,
        )
        poses = {
            "c-u1": Pose(1, 1, 0, "top"),
            "c-c1": Pose(6.4, 3, 0, "top"),
            "c-r1": Pose(14, 4, 0, "top"),
            "c-j1": Pose(19, 4, 0, "top"),
        }

        violations = hard_violations(problem, poses)

        hole_copper = [item for item in violations if item.code == "hole_to_copper_clearance"]
        self.assertTrue(hole_copper)
        self.assertTrue(any(item.objects[0] == item.objects[2] for item in hole_copper))

    def test_fixed_mechanical_hole_blocks_component_copper_with_source_clearance(self):
        problem = test_problem()
        fixed_hole = FixedMechanicalHole(
            "mounting-hole-1",
            Point(8, 5),
            2.75,
            problem.outline_evidence,
        )
        problem = replace(
            problem,
            fixed_mechanical_holes=(fixed_hole,),
            minimum_hole_copper_clearance_mm=0.25,
            minimum_hole_gap_mm=0.25,
        )
        poses = {
            "c-u1": Pose(1, 1, 0, "top"),
            "c-c1": Pose(6.5, 3, 0, "top"),
            "c-r1": Pose(14, 4, 0, "top"),
            "c-j1": Pose(19, 4, 0, "top"),
        }

        violations = hard_violations(problem, poses)

        self.assertTrue(any(
            item.code == "hole_to_copper_clearance"
            and item.objects[0] == "mounting-hole-1"
            and item.objects[2] == "c-c1"
            for item in violations
        ))

    def test_fixed_hole_surface_copper_keepout_blocks_same_net_pad_and_matches_incremental_check(self):
        from tools.placement_engine import components_by_id

        problem = test_problem()
        capacitor = problem.geometries["g-c1"]
        geometries = dict(problem.geometries)
        geometries["g-c1"] = replace(
            capacitor,
            pads=(replace(
                capacitor.pads[0],
                net_id="n-gnd",
                copper_layers=("F.Cu",),
            ), *capacitor.pads[1:]),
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
        poses = {
            "c-u1": Pose(1, 1, 0, "top"),
            "c-c1": Pose(6.5, 3, 0, "top"),
            "c-r1": Pose(14, 4, 0, "top"),
            "c-j1": Pose(19, 4, 0, "top"),
        }
        full = hard_violations(problem, poses)
        component = components_by_id(problem)["c-c1"]
        placed = {key: value for key, value in poses.items() if key != "c-c1"}
        incremental = _single_pose_violations(
            problem,
            component,
            poses["c-c1"],
            placed,
            {},
            0,
        )

        self.assertTrue(any(
            item.code == "fixed_hole_surface_copper_keepout"
            and item.objects == ("mounting-hole-1", "c-c1", "c1-1")
            for item in full
        ))
        self.assertTrue(any(
            item.code == "fixed_hole_surface_copper_keepout"
            for item in incremental
        ))

    def test_fixed_hole_surface_keepout_only_applies_to_outer_copper_layers(self):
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
        violations = hard_violations(problem, {
            "c-u1": Pose(1, 1, 0, "top"),
            "c-c1": Pose(6.5, 3, 0, "top"),
            "c-r1": Pose(14, 4, 0, "top"),
            "c-j1": Pose(19, 4, 0, "top"),
        })

        self.assertFalse(any(
            item.code == "fixed_hole_surface_copper_keepout"
            for item in violations
        ))

    def test_fixed_mechanical_hole_incremental_check_matches_full_check(self):
        problem = replace(
            test_problem(),
            fixed_mechanical_holes=(FixedMechanicalHole(
                "mounting-hole-1",
                Point(8, 5),
                2.75,
                evidence("observed", "mechanical-board"),
            ),),
            minimum_hole_copper_clearance_mm=0.25,
        )
        from tools.placement_engine import components_by_id

        component = components_by_id(problem)["c-c1"]
        placed = {
            "c-u1": Pose(1, 1, 0, "top"),
            "c-r1": Pose(14, 4, 0, "top"),
            "c-j1": Pose(19, 4, 0, "top"),
        }
        proposed = Pose(6.5, 3, 0, "top")
        full_codes = {
            violation.code
            for violation in hard_violations(problem, {**placed, "c-c1": proposed})
        }
        incremental_codes = {
            violation.code
            for violation in _single_pose_violations(problem, component, proposed, placed, {}, 0.0)
        }

        self.assertEqual(incremental_codes, full_codes)
        self.assertIn("hole_to_copper_clearance", incremental_codes)

    def test_fixed_mechanical_hole_participates_in_hole_to_hole_clearance(self):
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
        poses = {
            "c-u1": Pose(1, 1, 0, "top"),
            "c-c1": Pose(9, 1, 0, "top"),
            "c-r1": Pose(1, 11, 0, "top"),
            "c-j1": Pose(18, 10, 0, "top"),
        }

        violations = hard_violations(problem, poses)

        self.assertTrue(any(
            item.code == "hole_clearance"
            and "mounting-hole-1" in item.objects
            for item in violations
        ))

    def test_fixed_mechanical_holes_require_matching_board_source_and_fit(self):
        problem = test_problem()
        mismatched_source = FixedMechanicalHole(
            "mounting-hole-1", Point(8, 5), 2.75,
            Evidence("observed", "other-board", "fixture", "b" * 64),
        )
        outside_board = FixedMechanicalHole(
            "mounting-hole-2", Point(0.5, 0.5), 2.75, problem.outline_evidence,
        )

        with self.assertRaisesRegex(ValueError, "match the exact board-outline source hash"):
            replace(problem, fixed_mechanical_holes=(mismatched_source,)).validate(exploratory=True)
        with self.assertRaisesRegex(ValueError, "drill must fit inside the board outline"):
            replace(problem, fixed_mechanical_holes=(outside_board,)).validate(exploratory=True)

    def test_nonplated_mounting_hole_does_not_count_as_copper(self):
        problem = test_problem()
        geometries = dict(problem.geometries)
        geometry = geometries["g-u1"]
        hole_pad = replace(
            geometry.pads[0],
            number=None,
            net_id=None,
            width_mm=4,
            height_mm=4,
            plated=False,
            hole_diameter_mm=2.75,
            copper_layers=("*.Mask",),
        )
        geometries["g-u1"] = replace(geometry, pads=(hole_pad, *geometry.pads[1:]))
        problem = replace(problem, geometries=geometries, minimum_hole_copper_clearance_mm=0.25)
        poses = {
            "c-u1": Pose(5, 5, 0, "top"),
            "c-c1": Pose(12, 2, 0, "top"),
            "c-r1": Pose(2, 12, 0, "top"),
            "c-j1": Pose(18, 9, 0, "top"),
        }

        violations = hard_violations(problem, poses)

        self.assertFalse(any(item.code == "hole_to_copper_clearance" for item in violations))

    def test_same_net_copper_is_excluded_from_hole_clearance(self):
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
        problem = replace(problem, geometries=geometries, minimum_hole_copper_clearance_mm=0.25)
        poses = {
            "c-u1": Pose(1, 1, 0, "top"),
            "c-c1": Pose(6.4, 3, 0, "top"),
            "c-r1": Pose(14, 4, 0, "top"),
            "c-j1": Pose(19, 4, 0, "top"),
        }

        violations = hard_violations(problem, poses)

        self.assertFalse(any(item.code == "hole_to_copper_clearance" for item in violations))

    def test_incremental_collision_gate_rejects_the_same_move_as_full_check(self):
        from tools.placement_engine import (
            _single_pose_violations,
            components_by_id,
            transform_polygon,
        )

        problem = test_problem()
        component_map = components_by_id(problem)
        legal_poses = {
            "c-u1": Pose(1, 1, 0, "top"),
            "c-c1": Pose(9, 1, 0, "top"),
            "c-r1": Pose(1, 11, 0, "top"),
            "c-j1": Pose(18, 10, 0, "top"),
        }
        other_poses = {key: value for key, value in legal_poses.items() if key != "c-u1"}
        other_polygons = {
            key: transform_polygon(problem.geometries[component_map[key].geometry_id].courtyard, pose)
            for key, pose in other_poses.items()
        }
        proposed_pose = Pose(8, 1, 0, "top")
        full_violations = hard_violations(problem, {**other_poses, "c-u1": proposed_pose})
        incremental_violations = _single_pose_violations(
            problem,
            component_map["c-u1"],
            proposed_pose,
            other_poses,
            other_polygons,
            0,
        )

        self.assertTrue(any(item.code == "component_collision" for item in full_violations))
        self.assertTrue(any(item.code == "component_collision" for item in incremental_violations))

    def test_soft_near_relation_changes_objective_without_becoming_hard(self):
        problem = test_problem()
        relation = Relation(
            "u1-local-support",
            "near",
            ("c-u1", "c-c1"),
            6,
            False,
            "user",
            evidence("user", "board-intake"),
        )
        constrained_problem = replace(problem, relations=(relation,))
        nearby = {
            "c-u1": Pose(5, 5, 0, "top"),
            "c-c1": Pose(10.5, 5, 0, "top"),
            "c-r1": Pose(5, 13, 0, "top"),
            "c-j1": Pose(18, 10, 0, "top"),
        }
        distant = {**nearby, "c-c1": Pose(18, 5, 0, "top")}
        config = OptimizerConfig(edge_clearance_mm=0)

        nearby_score, nearby_violations = score_candidate(constrained_problem, nearby, config)
        distant_score, distant_violations = score_candidate(constrained_problem, distant, config)

        self.assertFalse(nearby_violations)
        self.assertFalse(distant_violations)
        self.assertEqual(nearby_score.hard_violation_count, distant_score.hard_violation_count)
        self.assertEqual(nearby_score.objective_vector["soft_relation_excess_distance_mm"], 0)
        self.assertEqual(distant_score.objective_vector["soft_relation_excess_distance_mm"], 7)

    def test_incremental_placement_rejects_a_known_hard_near_relation_violation(self):
        problem = test_problem()
        relation = Relation(
            "hard-u1-c1-locality",
            "near",
            ("c-u1", "c-c1"),
            4.0,
            True,
            "user",
            evidence("user", "mechanical-placement-constraint"),
        )
        problem = replace(problem, relations=(relation,))
        stationary_pose = Pose(5, 5, 0, "top")
        proposed_pose = Pose(10.5, 5, 0, "top")

        full_violations = hard_violations(problem, {
            "c-u1": stationary_pose,
            "c-c1": proposed_pose,
        })
        incremental_violations = _single_pose_violations(
            problem,
            next(item for item in problem.components if item.component_id == "c-c1"),
            proposed_pose,
            {"c-u1": stationary_pose},
            {},
            0,
        )

        self.assertTrue(any(item.code == "hard_near_relation" for item in full_violations))
        self.assertTrue(any(item.code == "hard_near_relation" for item in incremental_violations))

    def test_incremental_placement_rejects_a_known_hard_same_side_relation_violation(self):
        problem = test_problem()
        relation = Relation(
            "hard-u1-c1-same-side",
            "same_side",
            ("c-u1", "c-c1"),
            0,
            True,
            "user",
            evidence("user", "assembly-policy"),
        )
        problem = replace(problem, relations=(relation,))
        stationary_pose = Pose(5, 5, 0, "top")
        proposed_pose = Pose(10.5, 5, 0, "bottom")

        full_violations = hard_violations(problem, {
            "c-u1": stationary_pose,
            "c-c1": proposed_pose,
        })
        incremental_violations = _single_pose_violations(
            problem,
            next(item for item in problem.components if item.component_id == "c-c1"),
            proposed_pose,
            {"c-u1": stationary_pose},
            {},
            0,
        )

        self.assertTrue(any(item.code == "hard_side_relation" for item in full_violations))
        self.assertTrue(any(item.code == "hard_side_relation" for item in incremental_violations))

    def test_hard_relation_rejects_duplicate_component_references(self):
        problem = test_problem()
        relation = Relation(
            "duplicate-member-hard-near",
            "near",
            ("c-u1", "c-u1"),
            1.0,
            True,
            "user",
            evidence("user", "placement-intake"),
        )

        with self.assertRaisesRegex(ValueError, "distinct component identities"):
            relation.validate({component.component_id for component in problem.components})

    def test_relation_with_unknown_evidence_cannot_claim_known_status(self):
        problem = test_problem()
        relation = Relation(
            "unknown-evidence-marked-observed",
            "same_side",
            ("c-u1", "c-c1"),
            0.0,
            True,
            "observed",
            evidence("unknown", "unresolved-placement-source"),
        )

        with self.assertRaisesRegex(ValueError, "evidence is unknown"):
            relation.validate({component.component_id for component in problem.components})

    def test_three_member_hard_near_relation_uses_maximum_pairwise_distance(self):
        problem = test_problem()
        relation = Relation(
            "three-member-hard-near",
            "near",
            ("c-u1", "c-c1", "c-r1"),
            10.0,
            True,
            "user",
            evidence("user", "placement-intake"),
        )
        problem = replace(problem, relations=(relation,))
        stationary_poses = {
            "c-u1": Pose(5, 5, 0, "top"),
            "c-c1": Pose(14, 5, 0, "top"),
        }
        proposed_pose = Pose(20.5, 5, 0, "top")

        full_violations = hard_violations(
            problem,
            {**stationary_poses, "c-r1": proposed_pose, "c-j1": Pose(19, 14, 0, "top")},
        )
        incremental_violations = _single_pose_violations(
            problem,
            next(item for item in problem.components if item.component_id == "c-r1"),
            proposed_pose,
            stationary_poses,
            {},
            0,
        )

        self.assertTrue(any(item.code == "hard_near_relation" for item in full_violations))
        self.assertTrue(any(item.code == "hard_near_relation" for item in incremental_violations))

    def test_optimizer_keeps_generated_placements_within_known_hard_near_relation(self):
        problem = test_problem()
        relation = Relation(
            "hard-u1-c1-proximity",
            "near",
            ("c-u1", "c-c1"),
            11.0,
            True,
            "user",
            evidence("user", "placement-intake"),
        )
        problem = replace(problem, relations=(relation,))

        result = optimize_placement(
            problem,
            OptimizerConfig(
                candidate_count=3,
                iterations_per_candidate=60,
                random_seed=701,
                grid_step_mm=1,
                edge_clearance_mm=0.25,
            ),
        )

        self.assertEqual(result["candidate_count"], 3)
        for candidate in result["candidates"]:
            near_violations = [row for row in candidate["violations"]
                               if row["code"] == "hard_near_relation"]
            self.assertFalse(near_violations)

    def test_optimizer_keeps_generated_placements_within_known_hard_same_side_relation(self):
        problem = test_problem()
        components = tuple(replace(component, side="fixed") for component in problem.components)
        relation = Relation(
            "hard-u1-c1-same-side-generation",
            "same_side",
            ("c-u1", "c-c1"),
            0.0,
            True,
            "user",
            evidence("user", "assembly-policy"),
        )
        problem = replace(problem, components=components, relations=(relation,))

        result = optimize_placement(
            problem,
            OptimizerConfig(
                candidate_count=3,
                iterations_per_candidate=50,
                random_seed=703,
                grid_step_mm=1,
                edge_clearance_mm=0.25,
            ),
        )

        self.assertEqual(result["candidate_count"], 3)
        for candidate in result["candidates"]:
            self.assertEqual(
                candidate["poses"]["c-u1"]["side"],
                candidate["poses"]["c-c1"]["side"],
            )
            self.assertFalse(any(
                row["code"] == "hard_side_relation"
                for row in candidate["violations"]
            ))

    def test_unknown_hard_relation_remains_infeasible_after_incremental_gate(self):
        relation = Relation(
            "unknown-hard-assembly-relation",
            "same_side",
            ("c-u1", "c-c1"),
            0.0,
            True,
            "unknown",
            evidence("unknown", "pending-assembly-signoff"),
        )
        problem = replace(test_problem(), relations=(relation,))

        result = optimize_placement(
            problem,
            OptimizerConfig(
                candidate_count=1,
                iterations_per_candidate=8,
                random_seed=702,
                exploratory_only=True,
                edge_clearance_mm=0.25,
            ),
        )

        self.assertEqual(result["candidate_count"], 0)
        self.assertEqual(result["feasible_candidate_count"], 0)
        self.assertIn("unknown_hard_relation", result["failed_starts"][0]["reason"])

    def test_anneal_diagnostics_count_hard_relation_rejections_separately(self):
        problem = test_problem()
        config = OptimizerConfig(candidate_count=1, iterations_per_candidate=5, edge_clearance_mm=0)
        initial = {
            "c-u1": Pose(2, 2, 0, "top"),
            "c-c1": Pose(9, 2, 0, "top"),
            "c-r1": Pose(2, 12, 0, "top"),
            "c-j1": Pose(18, 10, 0, "top"),
        }

        with patch(
            "tools.placement_engine._single_pose_violations",
            return_value=(Violation("hard_near_relation", ("hard-u1-c1-locality",), "Fixture."),),
        ):
            _best, steps, diagnostics = _anneal(problem, initial, config, random.Random(7))

        self.assertEqual(steps, 5)
        self.assertEqual(diagnostics["proposed_move_count"], 5)
        self.assertEqual(diagnostics["geometry_rejected_move_count"], 0)
        self.assertEqual(diagnostics["hard_relation_rejected_move_count"], 5)
        self.assertEqual(diagnostics["scored_move_count"], 0)

    def test_soft_near_relation_weight_scales_only_its_own_distance_penalty(self):
        problem = test_problem()
        relation = Relation(
            "usb-termination-locality",
            "near",
            ("c-u1", "c-c1"),
            6,
            False,
            "observed",
            evidence("observed", "source-schematic-note"),
            objective_weight=5.0,
        )
        constrained = replace(problem, relations=(relation,))
        poses = {
            "c-u1": Pose(5, 5, 0, "top"),
            "c-c1": Pose(18, 5, 0, "top"),
            "c-r1": Pose(5, 13, 0, "top"),
            "c-j1": Pose(18, 10, 0, "top"),
        }

        score, violations = score_candidate(constrained, poses, OptimizerConfig(edge_clearance_mm=0))

        self.assertEqual(violations, ())
        self.assertEqual(score.objective_vector["soft_relation_excess_distance_mm"], 35.0)

    def test_greedy_initial_placement_uses_source_bound_soft_near_relation(self):
        problem = test_problem()
        relation = Relation(
            "u1-to-c1-proximity",
            "near",
            ("c-u1", "c-c1"),
            0.5,
            False,
            "observed",
            evidence("observed", "source-schematic-note"),
        )
        constrained_problem = replace(problem, relations=(relation,))
        config = OptimizerConfig(
            candidate_count=1,
            iterations_per_candidate=1,
            grid_step_mm=0.5,
            initial_grid_step_mm=0.5,
            edge_clearance_mm=0,
            random_seed=53,
            relation_weight=20,
        )

        baseline, failure = _construct_initial(problem, config, config.random_seed, 0)
        constrained, constrained_failure = _construct_initial(
            constrained_problem, config, config.random_seed, 0
        )

        self.assertIsNone(failure)
        self.assertIsNone(constrained_failure)
        baseline_score, _ = score_candidate(constrained_problem, baseline, config)
        constrained_score, _ = score_candidate(constrained_problem, constrained, config)
        self.assertLess(
            constrained_score.objective_vector["soft_relation_excess_distance_mm"],
            baseline_score.objective_vector["soft_relation_excess_distance_mm"] + 1e-9,
        )
        self.assertNotEqual(baseline["c-c1"], constrained["c-c1"])

    def test_greedy_initial_placement_uses_exact_soft_pad_group_relation(self):
        problem = test_problem()
        relation = Relation(
            "c1-vcc-to-u1-vcc-note",
            "near",
            ("c-c1", "c-u1"),
            0,
            False,
            "observed",
            evidence("observed", "source-schematic-note"),
            supporting_net_ids=("n-vcc",),
            pad_groups=((
                ("c-c1", "c1-1"),
            ), (
                ("c-u1", "u1-1"),
            )),
        )
        constrained_problem = replace(problem, relations=(relation,))
        config = OptimizerConfig(
            candidate_count=1,
            iterations_per_candidate=1,
            grid_step_mm=0.5,
            initial_grid_step_mm=0.5,
            edge_clearance_mm=0,
            random_seed=53,
            relation_weight=5,
        )

        baseline, failure = _construct_initial(problem, config, config.random_seed, 0)
        constrained, constrained_failure = _construct_initial(
            constrained_problem, config, config.random_seed, 0
        )

        self.assertIsNone(failure)
        self.assertIsNone(constrained_failure)
        baseline_score, _ = score_candidate(constrained_problem, baseline, config)
        constrained_score, _ = score_candidate(constrained_problem, constrained, config)
        self.assertLess(
            constrained_score.objective_vector["soft_relation_excess_distance_mm"],
            baseline_score.objective_vector["soft_relation_excess_distance_mm"],
        )
        self.assertNotEqual(baseline["c-c1"], constrained["c-c1"])

    def test_derived_supply_relation_scores_exact_physical_pads(self):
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
        constrained = replace(problem, relations=(relation,))
        poses = {
            "c-u1": Pose(5, 5, 0, "top"),
            "c-c1": Pose(10.5, 5, 0, "top"),
            "c-r1": Pose(5, 13, 0, "top"),
            "c-j1": Pose(18, 10, 0, "top"),
        }

        score, violations = score_candidate(
            constrained, poses, OptimizerConfig(edge_clearance_mm=0)
        )

        self.assertFalse(violations)
        self.assertAlmostEqual(
            score.objective_vector["soft_relation_excess_distance_mm"],
            math.hypot(5.25, 0.5),
        )

        wrong_net_relation = replace(relation, supporting_net_ids=("n-gnd",))
        with self.assertRaisesRegex(ValueError, "exact physical pads"):
            replace(constrained, relations=(wrong_net_relation,)).validate(exploratory=True)

    def test_differential_pair_hpwl_imbalance_is_scored_as_a_soft_objective(self):
        pair = DifferentialPair(
            "usb-diff-pair",
            "n-vcc",
            "n-conn",
            0.8,
            0.15,
            "derived",
            evidence("derived", "schematic-pair-mapping"),
            evidence("observed", "kicad-netclass"),
        )
        problem = replace(test_problem(), differential_pairs=(pair,))
        far_endpoint = {
            "c-u1": Pose(3, 3, 0, "top"),
            "c-c1": Pose(12, 3, 0, "top"),
            "c-r1": Pose(3, 12, 0, "top"),
            "c-j1": Pose(18, 5, 0, "top"),
        }
        nearer_endpoint = {**far_endpoint, "c-j1": Pose(9, 10, 0, "top")}
        config = OptimizerConfig(edge_clearance_mm=0)

        far_score, far_violations = score_candidate(problem, far_endpoint, config)
        near_score, near_violations = score_candidate(problem, nearer_endpoint, config)

        self.assertFalse(far_violations)
        self.assertFalse(near_violations)
        self.assertEqual(far_score.hard_violation_count, 0)
        self.assertEqual(near_score.hard_violation_count, 0)
        self.assertGreater(
            far_score.objective_vector["differential_pair_hpwl_imbalance_mm"],
            near_score.objective_vector["differential_pair_hpwl_imbalance_mm"],
        )

    def test_different_net_pad_copper_clearance_is_a_hard_constraint(self):
        violations = hard_violations(pad_clearance_problem(), pad_clearance_poses())

        self.assertTrue(any(item.code == "different_net_pad_clearance" for item in violations))

    def test_missing_copper_layer_mapping_blocks_full_and_incremental_clearance_checks(self):
        from tools.placement_engine import components_by_id, transform_polygon

        problem = pad_clearance_problem()
        geometries = dict(problem.geometries)
        capacitor = geometries["g-c1"]
        geometries["g-c1"] = replace(
            capacitor,
            pads=(replace(capacitor.pads[0], copper_layers=()), *capacitor.pads[1:]),
        )
        problem = replace(problem, geometries=geometries, minimum_component_gap_mm=0)
        poses = pad_clearance_poses()

        full_violations = hard_violations(problem, poses)
        component_map = components_by_id(problem)
        other_poses = {key: value for key, value in poses.items() if key != "c-c1"}
        other_polygons = {
            key: transform_polygon(
                problem.geometries[component_map[key].geometry_id].courtyard,
                pose,
            )
            for key, pose in other_poses.items()
        }
        incremental_violations = _single_pose_violations(
            problem,
            component_map["c-c1"],
            poses["c-c1"],
            other_poses,
            other_polygons,
            0,
        )

        self.assertTrue(any(
            item.code == "unknown_pad_copper_layer"
            and item.objects in {
                ("c-u1", "u1-2", "c-c1", "c1-1"),
                ("c-c1", "c1-1", "c-u1", "u1-2"),
            }
            for item in full_violations
        ))
        self.assertTrue(any(
            item.code == "unknown_pad_copper_layer"
            and item.objects in {
                ("c-u1", "u1-2", "c-c1", "c1-1"),
                ("c-c1", "c1-1", "c-u1", "u1-2"),
            }
            for item in incremental_violations
        ))

    def test_custom_pad_uses_its_conservative_primitive_polygons_for_clearance(self):
        violations = hard_violations(custom_pad_clearance_problem(), custom_pad_clearance_poses())

        self.assertTrue(any(item.code == "different_net_pad_clearance" for item in violations))

    def test_same_net_pad_copper_is_excluded_from_clearance(self):
        violations = hard_violations(
            pad_clearance_problem(same_net=True),
            pad_clearance_poses(),
        )

        self.assertFalse(any(item.code == "different_net_pad_clearance" for item in violations))

    def test_different_copper_layers_do_not_conflict(self):
        violations = hard_violations(
            pad_clearance_problem(split_copper_layers=True),
            pad_clearance_poses(),
        )

        self.assertFalse(any(item.code == "different_net_pad_clearance" for item in violations))

    def test_bottom_side_copper_layers_are_swapped_in_full_and_incremental_checks(self):
        from tools.placement_engine import components_by_id, transform_polygon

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
                    **pad_clearance_poses(),
                    "c-c1": Pose(7.05, 5.5, 0, "bottom"),
                }
                full_violations = hard_violations(problem, poses)
                full_conflict = any(
                    item.code == "different_net_pad_clearance"
                    for item in full_violations
                )

                component_map = components_by_id(problem)
                other_poses = {
                    component_id: pose
                    for component_id, pose in poses.items()
                    if component_id != "c-c1"
                }
                other_polygons = {
                    component_id: transform_polygon(
                        problem.geometries[component_map[component_id].geometry_id].courtyard,
                        pose,
                    )
                    for component_id, pose in other_poses.items()
                }
                incremental_violations = _single_pose_violations(
                    problem,
                    component_map["c-c1"],
                    poses["c-c1"],
                    other_poses,
                    other_polygons,
                    0,
                )
                incremental_conflict = any(
                    item.code == "different_net_pad_clearance"
                    for item in incremental_violations
                )

                self.assertEqual(should_conflict, full_conflict)
                self.assertEqual(should_conflict, incremental_conflict)

    def test_incremental_pad_clearance_gate_matches_full_check(self):
        from tools.placement_engine import (
            _single_pose_violations,
            components_by_id,
            transform_polygon,
        )

        problem = pad_clearance_problem()
        poses = pad_clearance_poses()
        component_map = components_by_id(problem)
        other_poses = {key: value for key, value in poses.items() if key != "c-u1"}
        other_polygons = {
            key: transform_polygon(problem.geometries[component_map[key].geometry_id].courtyard, pose)
            for key, pose in other_poses.items()
        }
        full = hard_violations(problem, poses)
        incremental = _single_pose_violations(
            problem,
            component_map["c-u1"],
            poses["c-u1"],
            other_poses,
            other_polygons,
            0,
        )

        self.assertTrue(any(item.code == "different_net_pad_clearance" for item in full))
        self.assertTrue(any(item.code == "different_net_pad_clearance" for item in incremental))

    def test_copper_pad_obeys_sourced_board_edge_clearance(self):
        problem = copper_edge_clearance_problem()
        poses = {
            "c-u1": Pose(0, 1, 0, "top"),
            "c-c1": Pose(9, 1, 0, "top"),
            "c-r1": Pose(1, 11, 0, "top"),
            "c-j1": Pose(18, 10, 0, "top"),
        }

        violations = hard_violations(problem, poses, edge_clearance_mm=0)

        self.assertTrue(any(item.code == "copper_edge_clearance" for item in violations))

    def test_copper_pad_at_exact_board_edge_clearance_is_accepted(self):
        problem = copper_edge_clearance_problem()
        poses = {
            "c-u1": Pose(0.05, 0.1, 0, "top"),
            "c-c1": Pose(9, 1, 0, "top"),
            "c-r1": Pose(1, 11, 0, "top"),
            "c-j1": Pose(18, 10, 0, "top"),
        }

        violations = hard_violations(problem, poses, edge_clearance_mm=0)

        self.assertFalse(any(item.code == "copper_edge_clearance" for item in violations))

    def test_copper_edge_distance_checks_pad_edges_near_concave_outline_vertices(self):
        problem = copper_edge_clearance_problem()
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
        poses = {
            "c-u1": Pose(3.5, 3.6, 0, "top"),
            "c-c1": Pose(1, 1, 0, "top"),
            "c-r1": Pose(1, 7, 0, "top"),
            "c-j1": Pose(7, 1, 0, "top"),
        }

        violations = hard_violations(problem, poses, edge_clearance_mm=0)

        self.assertTrue(any(
            item.code == "copper_edge_clearance" and item.objects == ("c-u1", "u1-1")
            for item in violations
        ))

    def test_incremental_copper_edge_gate_matches_full_check(self):
        from tools.placement_engine import (
            _single_pose_violations,
            components_by_id,
            transform_polygon,
        )

        problem = copper_edge_clearance_problem()
        component_map = components_by_id(problem)
        poses = {
            "c-u1": Pose(0, 1, 0, "top"),
            "c-c1": Pose(9, 1, 0, "top"),
            "c-r1": Pose(1, 11, 0, "top"),
            "c-j1": Pose(18, 10, 0, "top"),
        }
        other_poses = {key: value for key, value in poses.items() if key != "c-u1"}
        other_polygons = {
            key: transform_polygon(problem.geometries[component_map[key].geometry_id].courtyard, pose)
            for key, pose in other_poses.items()
        }

        full = hard_violations(problem, poses, edge_clearance_mm=0)
        incremental = _single_pose_violations(
            problem,
            component_map["c-u1"],
            poses["c-u1"],
            other_poses,
            other_polygons,
            0,
        )

        self.assertTrue(any(item.code == "copper_edge_clearance" for item in full))
        self.assertTrue(any(item.code == "copper_edge_clearance" for item in incremental))

    def test_soft_same_side_relation_is_scored_without_becoming_hard(self):
        problem = test_problem()
        components = tuple(
            replace(component, side="fixed") if component.component_id in {"c-u1", "c-c1"} else component
            for component in problem.components
        )
        relation = Relation(
            "same-side-support",
            "same_side",
            ("c-u1", "c-c1"),
            0,
            False,
            "user",
            evidence("user", "board-intake"),
        )
        constrained_problem = replace(problem, components=components, relations=(relation,))
        poses = {
            "c-u1": Pose(4, 5, 0, "top"),
            "c-c1": Pose(17, 5, 0, "bottom"),
            "c-r1": Pose(4, 13, 0, "top"),
            "c-j1": Pose(17, 10, 0, "top"),
        }

        score, violations = score_candidate(constrained_problem, poses, OptimizerConfig(edge_clearance_mm=0))

        self.assertFalse(violations)
        self.assertEqual(score.objective_vector["soft_side_mismatch_count"], 1)

    def test_locked_component_cannot_move_in_candidate_pose(self):
        problem = test_problem()
        component = problem.components[0]
        fixed_pose = Pose(6, 6, 0, "top")
        locked_component = replace(component, locked=True, fixed_pose=fixed_pose)
        locked_problem = replace(
            problem,
            components=(locked_component, *problem.components[1:]),
        )
        changed_pose = {
            "c-u1": Pose(7, 6, 0, "top"),
            "c-c1": Pose(12, 4, 0, "top"),
            "c-r1": Pose(15, 4, 0, "top"),
            "c-j1": Pose(19, 6, 0, "top"),
        }

        violations = hard_violations(locked_problem, changed_pose)

        self.assertTrue(any(item.code == "locked_pose_changed" for item in violations))

    def test_unimplemented_hard_relation_kind_is_rejected(self):
        problem = test_problem()
        unsupported_relation = Relation(
            "edge-placement",
            "fixed_edge",
            ("c-u1", "c-j1"),
            3,
            True,
            "user",
            evidence("user", "board-intake"),
        )

        with self.assertRaisesRegex(ValueError, "Placement relation identity or kind is invalid"):
            replace(problem, relations=(unsupported_relation,)).validate()

    def test_outline_edge_anchor_requires_exact_schematic_manufacturer_part_match(self):
        problem = board_edge_datum_problem()
        anchor = problem.edge_anchors[0]

        with self.assertRaisesRegex(ValueError, "exact schematic part-number match"):
            replace(problem, edge_anchors=(replace(anchor, schematic_value="10103594-0002LF"),)).validate(
                exploratory=True,
            )

    def test_self_intersecting_board_outline_is_rejected(self):
        problem = test_problem()
        bow_tie = (
            Point(0, 0),
            Point(24, 18),
            Point(24, 0),
            Point(0, 18),
        )

        with self.assertRaisesRegex(ValueError, "Board outline self-intersects"):
            replace(problem, board_outline=bow_tie).validate()

    def test_reference_footprint_coordinates_do_not_change_extracted_geometry(self):
        from tools.board_challenge import extract_kicad_footprint_geometry

        footprint_template = """
        (kicad_pcb
          (footprint "Test:Part"
            (layer "F.Cu")
            (property "Reference" "R1")
            (path "/component-uuid")
            (at {x} {y} 90)
            (fp_rect (start 0 0) (end 2 1) (layer "F.CrtYd"))
            (pad "1" smd rect (at 0.25 0.5) (size 0.4 0.5)
              (layers "F.Cu") (net "/DATA") (uuid "pad-1"))
            (pad "2" smd rect (at 1.75 0.5) (size 0.4 0.5)
              (layers "F.Cu") (uuid "pad-2"))))
        """
        with TemporaryDirectory() as directory:
            first_path = Path(directory) / "first.kicad_pcb"
            second_path = Path(directory) / "second.kicad_pcb"
            first_path.write_text(footprint_template.format(x=15, y=22), encoding="utf-8")
            second_source = footprint_template.format(x=95, y=108).replace('"/DATA"', '"/OTHER"')
            second_path.write_text(second_source, encoding="utf-8")

            first_geometry = extract_kicad_footprint_geometry(first_path)[0]
            second_geometry = extract_kicad_footprint_geometry(second_path)[0]

        self.assertEqual(first_geometry["geometry_sha256"], second_geometry["geometry_sha256"])
        self.assertNotEqual(first_geometry["source_sha256"], second_geometry["source_sha256"])
        self.assertNotIn("x", first_geometry)
        self.assertNotIn("y", first_geometry)
        self.assertEqual(first_geometry["schematic_component_id"], "component-uuid")
        self.assertEqual(first_geometry["pads"][0]["net_name"], "/DATA")

    def test_multi_primitive_courtyard_uses_conservative_envelope(self):
        from tools.board_challenge import extract_kicad_footprint_geometry

        board = """
        (kicad_pcb
          (footprint "Test:Mount"
            (layer "F.Cu")
            (at 0 0 0)
            (property "Reference" "MH1")
            (fp_circle (center 0 0) (end 1 0) (layer "F.CrtYd"))
            (fp_circle (center 0 0) (end 1.5 0) (layer "F.CrtYd"))))
        """
        with TemporaryDirectory() as directory:
            path = Path(directory) / "mount.kicad_pcb"
            path.write_text(board, encoding="utf-8")
            geometry = extract_kicad_footprint_geometry(path)[0]

        self.assertEqual(geometry["geometry_status"], "observed")
        self.assertTrue(geometry["courtyard_is_conservative"])
        self.assertEqual(geometry["courtyard_source_shape_count"], 2)
        self.assertEqual(len(geometry["courtyard_local_mm"]), 24)
        self.assertEqual(geometry["pads"], [])

    def test_missing_exact_pad_primitive_identity_blocks_geometry(self):
        from tools.board_challenge import extract_kicad_footprint_geometry

        board = """
        (kicad_pcb
          (footprint "Test:Part"
            (layer "F.Cu")
            (property "Reference" "R1")
            (fp_rect (start 0 0) (end 2 1) (layer "F.CrtYd"))
            (pad "1" smd rect (at 0.25 0.5) (size 0.4 0.5) (layers "F.Cu"))))
        """
        with TemporaryDirectory() as directory:
            path = Path(directory) / "missing-pad-id.kicad_pcb"
            path.write_text(board, encoding="utf-8")
            geometry = extract_kicad_footprint_geometry(path)[0]

        self.assertEqual(geometry["geometry_status"], "unknown")
        self.assertIn("no exact UUID", geometry["geometry_reason"])

    def test_board_boundary_uses_only_edge_cuts_geometry(self):
        from tools.board_challenge import extract_kicad_board_outline

        board_template = """
        (kicad_pcb
          (gr_rect (start 0 0) (end 30 20) (layer "Edge.Cuts"))
          (footprint "Test:Part"
            (layer "F.Cu")
            (property "Reference" "R1")
            (at {x} {y} 0))
          (segment (start 1 1) (end 20 20) (width 0.2) (layer "F.Cu")))
        """
        with TemporaryDirectory() as directory:
            first_path = Path(directory) / "first.kicad_pcb"
            second_path = Path(directory) / "second.kicad_pcb"
            first_path.write_text(board_template.format(x=5, y=6), encoding="utf-8")
            second_path.write_text(board_template.format(x=100, y=90), encoding="utf-8")

            first_outline = extract_kicad_board_outline(first_path)
            second_outline = extract_kicad_board_outline(second_path)

        self.assertEqual(first_outline["outline_local_mm"], second_outline["outline_local_mm"])
        self.assertEqual(
            first_outline["outline_local_mm"],
            [[0, 0], [30, 0], [30, 20], [0, 20], [0, 0]],
        )

    def test_explicit_board_edge_datum_allows_sourced_connector_courtyard_overhang(self):
        problem = board_edge_datum_problem()
        poses = {
            "c-u1": Pose(2, 2, 0, "top"),
            "c-c1": Pose(9, 2, 0, "top"),
            "c-r1": Pose(15, 2, 0, "top"),
            "c-j1": Pose(10, 16.3, 0, "top"),
        }

        violations = hard_violations(problem, poses)

        self.assertEqual(violations, ())

    def test_board_edge_datum_rejects_misaligned_line_and_wrong_inward_side(self):
        problem = board_edge_datum_problem()
        poses = {
            "c-u1": Pose(2, 2, 0, "top"),
            "c-c1": Pose(9, 2, 0, "top"),
            "c-r1": Pose(15, 2, 0, "top"),
            "c-j1": Pose(10, 16.2, 0, "top"),
        }

        misaligned = hard_violations(problem, poses)
        self.assertTrue(any(item.code == "hard_outline_edge_datum" for item in misaligned))

        wrong_side_pose = dict(poses, **{"c-j1": Pose(10, 16.3, 180, "top")})
        wrong_side = hard_violations(problem, wrong_side_pose)
        self.assertTrue(any(item.code == "hard_outline_edge_datum" for item in wrong_side))

    def test_initial_placement_constructs_a_sourced_edge_datum_without_coordinates(self):
        problem = board_edge_datum_problem()
        config = OptimizerConfig(candidate_count=1, iterations_per_candidate=20)

        poses, failure = _construct_initial(problem, config, seed=41, variant=0)

        self.assertIsNone(failure)
        self.assertIsNotNone(poses)
        self.assertEqual(hard_violations(problem, poses), ())
        self.assertNotEqual(poses["c-j1"], Pose(10, 16.3, 0, "top"))

    def test_optimizer_moves_edge_mounted_connector_along_edge_and_preserves_datum(self):
        problem = board_edge_datum_problem()
        result = optimize_placement(
            problem,
            OptimizerConfig(candidate_count=3, iterations_per_candidate=80, edge_clearance_mm=0.1),
        )

        self.assertEqual(result["candidate_count"], 3)
        self.assertEqual(result["feasible_candidate_count"], 3)
        connector_poses = [candidate["poses"]["c-j1"] for candidate in result["candidates"]]
        self.assertTrue(all(pose["rotation"] == 0 for pose in connector_poses))
        self.assertTrue(all(abs(pose["y_mm"] - 16.3) < 1e-8 for pose in connector_poses))
        self.assertGreater(len({round(pose["x_mm"], 3) for pose in connector_poses}), 1)

    def test_unknown_functional_labels_remain_unnamed_graph_clusters(self):
        from tools.placement_engine import detect_functional_clusters
        clusters = detect_functional_clusters(test_problem())
        self.assertEqual(sorted(member for cluster in clusters for member in cluster),
                         sorted(component.component_id for component in test_problem().components))
        self.assertFalse(any("MCU" in label or "power" in label for cluster in clusters for label in cluster))


if __name__ == "__main__":
    unittest.main()
