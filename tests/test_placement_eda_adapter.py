"""Tests for hash-bound JLCEDA placement operation preparation."""
from __future__ import annotations

import unittest
from dataclasses import replace

from tests.test_placement_engine import SOURCE_SHA, test_problem
from tools.placement_engine import OptimizerConfig, Point, Pose, _candidate_digest, optimize_placement, transform_point
from tools.placement_eda_adapter import (
    _bind_native_pad_geometry,
    _native_pad_geometry,
    _outline_axis_transform_candidates,
    _pad_geometry_matches,
    _outline_sha256,
    _resolve_outline_axis_transform,
    prepare_jlceda_placement_batches,
)
from tools.placement_verifier import verify_candidate_geometry


def adapter_inputs(*, c1_side=None, c1_rotations=None, asymmetric_outline=False):
    problem = test_problem()
    if asymmetric_outline:
        problem = replace(problem, board_outline=(
            Point(0, 0), Point(24, 0), Point(24, 18), Point(3, 18), Point(0, 15),
        ))
    geometries = {
        key: replace(geometry, pads=tuple(replace(pad, plated=True) for pad in geometry.pads))
        for key, geometry in problem.geometries.items()
    }
    problem = replace(problem, geometries=geometries)
    problem = replace(problem, components=tuple(
        replace(
            component,
            device_library_status="observed",
            footprint_library_status="observed",
            side=c1_side if component.reference == "C1" and c1_side is not None else component.side,
            allowed_rotations=(c1_rotations if component.reference == "C1" and c1_rotations is not None
                               else component.allowed_rotations),
        )
        for component in problem.components
    ))
    optimizer_config = OptimizerConfig(
        candidate_count=1,
        iterations_per_candidate=160,
        random_seed=11,
        edge_clearance_mm=0.25,
    )
    candidate_result = optimize_placement(problem, optimizer_config)
    candidate = candidate_result["candidates"][0]
    native_target = {
        "copy_id": "native-copy-1",
        "project_uuid": "project-copy-1",
        "pcb_uuid": "pcb-copy-1",
        "source_pcb_uuid": "pcb-source-1",
        "source_sha256": "d" * 64,
        "saved_native_copy": True,
        "footprint_geometry_sources": [
            {"uuid": f"imported-{footprint_uuid}", "status": "observed", "library_uuid": "footprint-library",
             "source_sha256": "1" * 64}
            for footprint_uuid in sorted({component.footprint_id for component in problem.components})
        ],
        "components": [
            {"id": component.component_id, "designator": component.reference,
             "x": 500,
             "y": 600,
             "rotation": 0,
             "layer": 1,
             "device_uuid": component.device_id,
             "footprint_uuid": f"imported-{component.footprint_id}",
             "footprint_library_uuid": "footprint-library",
             "pads": [
                 {
                     "id": f"native-{pad.primitive_id}",
                     "number": pad.number,
                     "net": pad.net_id,
                     "x": 500 + pad.local_x_mm / 0.0254,
                     "y": 600 + pad.local_y_mm / 0.0254,
                     "layer": 1,
                     "pad_shape": [
                         {"rect": "RECT", "circle": "ROUND", "oval": "OVAL"}[pad.shape],
                         round(pad.width_mm / 0.0254, 4),
                         round(pad.height_mm / 0.0254, 4),
                     ],
                     "hole": (None if pad.hole_diameter_mm is None else
                              ["ROUND", round(pad.hole_diameter_mm / 0.0254, 4)]),
                     "metallization": pad.plated,
                 }
                 for pad in problem.geometries[component.geometry_id].pads
             ]}
            for component in problem.components
        ],
        "layers": [
            {"id": 1, "type": "TOP", "locked": False, "layerStatus": 1},
            {"id": 2, "type": "BOTTOM", "locked": False, "layerStatus": 1},
        ],
    }
    crosswalk = {
        "status": "observed",
        "project_uuid": native_target["project_uuid"],
        "pcb_uuid": native_target["pcb_uuid"],
        "receipt_sha256": "e" * 64,
        "native_netlist_sha256": "a" * 64,
        "connectivity_comparison_status": "pass",
        "connectivity_comparison_sha256": "b" * 64,
        "footprint_resolution_status": "observed",
        "components": [
            {"reference": component.reference,
             "source_device_id": component.device_id,
             "source_footprint_id": component.footprint_id,
             "native_device_uuid": component.device_id,
             "native_footprint_uuid": f"imported-{component.footprint_id}",
             "device_library_status": "observed",
             "evidence_sha256": "e" * 64,
             "status": "observed"}
            for component in problem.components
        ],
    }
    coordinate_frame = {
        "status": "observed",
        "source_id": "validated-source-board-to-target-pcb-frame",
        "source_sha256": "f" * 64,
        "source_board_id": problem.source_board_id,
        "source_project_sha256": problem.source_sha256,
        "target_pcb_uuid": native_target["pcb_uuid"],
        "scale_x_mil_per_mm": 39.3700787402,
        "scale_y_mil_per_mm": 39.3700787402,
        "offset_x_mil": 120,
        "offset_y_mil": 240,
        "rotation_sign": 1,
        "rotation_offset_degrees": 0,
        "top_layer_id": 1,
        "bottom_layer_id": 2,
        "axis_basis": [
            {"name": "datum-origin", "source_point_mm": [0, 0], "target_point_mil": [120, 240]},
            {"name": "datum-x", "source_point_mm": [1, 0], "target_point_mil": [120 + 1 / 0.0254, 240]},
            {"name": "datum-y", "source_point_mm": [0, 1], "target_point_mil": [120, 240 + 1 / 0.0254]},
        ],
    }
    source_outline = tuple((point.x_mm, point.y_mm) for point in problem.board_outline)
    target_outline = tuple(
        (120 + x * 39.3700787402, 240 + y * 39.3700787402)
        for x, y in (*source_outline, source_outline[0])
    )
    native_target["board_outline_geometry"] = target_outline
    coordinate_frame["source_outline_sha256"] = _outline_sha256(source_outline)
    coordinate_frame["target_outline_sha256"] = _outline_sha256(target_outline[:-1])
    geometry_check = verify_candidate_geometry(
        problem, candidate, edge_clearance_mm=optimizer_config.edge_clearance_mm
    )
    constraints = {
        "units": "mil",
        "source": "verified target PCB outline and manufacturing intake",
        "region": [0, 0, 2000, 2000],
        "min_trace_width": 4,
        "min_hole": 4,
        "min_annular_ring": 4,
    }
    return (
        problem,
        candidate,
        geometry_check,
        native_target,
        crosswalk,
        coordinate_frame,
        constraints,
        optimizer_config,
    )


def prepare_adapter(arguments, **kwargs):
    return prepare_jlceda_placement_batches(
        *arguments[:6],
        constraints=arguments[6],
        optimizer_config=arguments[7],
        **kwargs,
    )


class PlacementEdaAdapterTests(unittest.TestCase):
    def test_repeated_identical_pads_are_bound_by_observed_local_centers(self):
        source = [
            {
                "source_pad_id": "source-left",
                "number": "7",
                "local_x_mm": -0.5,
                "local_y_mm": 0.5,
                "geometry": {"shape":"RECT","size_mil":[10,20],
                             "hole_diameter_mil":None,"metallization":True},
            },
            {
                "source_pad_id": "source-right",
                "number": "7",
                "local_x_mm": 0.5,
                "local_y_mm": 0.5,
                "geometry": {"shape":"RECT","size_mil":[10,20],
                             "hole_diameter_mil":None,"metallization":True},
            },
        ]
        center = (100.0, 200.0)
        native = [
            {"id":"native-right","number":"7","x":center[0] + 0.5 / 0.0254,
             "y":center[1] - 0.5 / 0.0254,"pad_shape":["RECT",10,20,0],
             "hole":None,"metallization":True},
            {"id":"native-left","number":"7","x":center[0] - 0.5 / 0.0254,
             "y":center[1] - 0.5 / 0.0254,"pad_shape":["RECT",10,20,0],
             "hole":None,"metallization":True},
        ]

        _bind_native_pad_geometry(
            source, native, component_reference="U3",
            component_x=center[0], component_y=center[1], component_rotation=0,
            component_layer=1,
            scale_x=39.37007874015748, scale_y=-39.37007874015748,
        )

        self.assertEqual([pad["native_pad_id"] for pad in source],
                         ["native-left", "native-right"])
        native[1]["x"] = native[0]["x"]
        source[0].pop("native_pad_id")
        source[1].pop("native_pad_id")
        with self.assertRaisesRegex(ValueError, "local center do not uniquely match"):
            _bind_native_pad_geometry(
                source, native, component_reference="U3",
                component_x=center[0], component_y=center[1], component_rotation=0,
                component_layer=1,
                scale_x=39.37007874015748, scale_y=-39.37007874015748,
            )
        with self.assertRaisesRegex(ValueError, "zero-angle top-side target component"):
            _bind_native_pad_geometry(
                source, native, component_reference="U3",
                component_x=center[0], component_y=center[1], component_rotation=0,
                component_layer=2, scale_x=39.37007874015748,
                scale_y=-39.37007874015748,
            )

    def test_real_pro_signal_layer_inventory_uses_only_outer_copper_for_components(self):
        args = list(adapter_inputs(c1_side="bottom"))
        layers = [{"id": layer, "type": "SIGNAL", "layerStatus": 1, "locked": False}
                  for layer in (1, 2, 15, 16)]
        args[3] = {**args[3], "layers": layers}
        operations = prepare_adapter(args)["batches"][0]["operations"]
        self.assertEqual({op["layer"] for op in operations}, {1, 2})
        for invalid in ({"id": 16}, {"type": "PLANE"}, {"layerStatus": None},
                        {"layerStatus": 0}, {"locked": True}):
            with self.subTest(invalid=invalid):
                args[3]["layers"] = [layers[0], {**layers[1], **invalid}, layers[2]]
                with self.assertRaisesRegex(ValueError, "bottom component layer"):
                    prepare_adapter(args)

    def test_native_footprint_geometry_must_be_bound_to_the_instance_library(self):
        args = list(adapter_inputs())
        args[3]["footprint_geometry_sources"][0]["library_uuid"] = "other-library"
        with self.assertRaisesRegex(ValueError, "different native library"):
            prepare_adapter(args)

    def test_outline_in_wrong_units_cannot_select_a_different_physical_scale(self):
        args = list(adapter_inputs())
        args[5]["scale_x_mil_per_mm"] = 10
        with self.assertRaisesRegex(ValueError, "mm-to-mil"):
            prepare_adapter(args)

    def test_native_oval_drill_matches_source_hole_using_major_axis(self):
        expected={"shape":"OVAL","size_mil":[41.3,57.1],"hole_diameter_mil":41.3386,"metallization":True}
        observed={"pad_shape":["OVAL",41.3,57.1],"hole":["OVAL",41.3386,25.5906],"metallization":True}

        self.assertTrue(_pad_geometry_matches(expected,observed))
        self.assertFalse(_pad_geometry_matches(expected,
            {**observed,"hole":["OVAL",25.5906,25.5906]}))

    def test_native_rectangular_and_circular_pad_encodings_remain_source_bound(self):
        smd={"shape":"RECT","size_mil":[10,20],"hole_diameter_mil":None,"metallization":False}
        native_smd={"pad_shape":["RECT",20,10,0],"hole":None,"metallization":True}
        self.assertTrue(_pad_geometry_matches(smd,native_smd))
        self.assertFalse(_pad_geometry_matches(smd,{**native_smd,"pad_shape":["RECT",20,10,1]}))
        self.assertFalse(_pad_geometry_matches(smd,{**native_smd,"pad_shape":["CUSTOM",20,10,0]}))
        self.assertFalse(_pad_geometry_matches(smd,{key:value for key,value in native_smd.items() if key!="hole"}))
        self.assertFalse(_pad_geometry_matches(smd,{key:value for key,value in native_smd.items() if key!="metallization"}))
        self.assertFalse(_pad_geometry_matches({**smd,"metallization":None},native_smd))
        source_pth={"shape":"ROUND","size_mil":[20,20],"hole_diameter_mil":12,"metallization":True}
        native_pth={"pad_shape":["ELLIPSE",20,20],"hole":["ROUND",12],"metallization":True}
        self.assertTrue(_pad_geometry_matches(source_pth,native_pth))
        self.assertFalse(_pad_geometry_matches(source_pth,{**native_pth,"pad_shape":["ELLIPSE",20.01,20]}))
        self.assertFalse(_pad_geometry_matches(source_pth,{**native_pth,"metallization":False}))

    def test_requires_hash_bound_native_footprint_source_for_every_target_footprint(self):
        arguments=list(adapter_inputs())
        target={**arguments[3],"footprint_geometry_sources":[]}
        arguments[3]=target

        with self.assertRaisesRegex(ValueError,"target Footprint"):
            prepare_adapter(arguments)

    def test_builds_hash_bound_layered_operations_without_writing(self):
        arguments = adapter_inputs(c1_side="bottom")
        result = prepare_adapter(arguments)

        self.assertEqual(result["status"], "preview_batches_prepared")
        self.assertFalse(result["writes_performed"])
        self.assertEqual(result["component_count"], 4)
        self.assertEqual(result["batch_count"], 1)
        operations = result["batches"][0]["operations"]
        by_id = {item["component_id"]: item for item in operations}
        self.assertEqual(by_id["c-c1"]["layer"], 2)
        pose = arguments[1]["poses"]["c-c1"]
        self.assertAlmostEqual(by_id["c-c1"]["x"], 120 + pose["x_mm"] / 0.0254, places=3)
        self.assertEqual(by_id["c-c1"]["rotation"], pose["rotation"])

    def test_operations_bind_every_physical_pad_to_source_pose_and_coordinate_frame(self):
        arguments = adapter_inputs(c1_side="bottom", c1_rotations=(90,))
        problem, candidate, _geometry, _target, _crosswalk, frame, _constraints, _config = arguments
        result = prepare_adapter(arguments)
        operation = next(
            item for item in result["batches"][0]["operations"]
            if item["component_id"] == "c-c1"
        )
        component = next(item for item in problem.components if item.component_id == "c-c1")
        pose = Pose(**{
            "x_mm": candidate["poses"]["c-c1"]["x_mm"],
            "y_mm": candidate["poses"]["c-c1"]["y_mm"],
            "rotation": candidate["poses"]["c-c1"]["rotation"],
            "side": candidate["poses"]["c-c1"]["side"],
        })
        pads = problem.geometries[component.geometry_id].pads
        expected = []
        for pad in pads:
            point = transform_point(Point(pad.local_x_mm, pad.local_y_mm), pose)
            expected.append({
                "source_pad_id": pad.primitive_id,
                "native_pad_id": f"native-{pad.primitive_id}",
                "number": pad.number,
                "x": round(frame["offset_x_mil"] + point.x_mm * frame["scale_x_mil_per_mm"], 4),
                "y": round(frame["offset_y_mil"] + point.y_mm * frame["scale_y_mil_per_mm"], 4),
                "geometry": _native_pad_geometry(
                    pad, scale_x=frame["scale_x_mil_per_mm"],
                    scale_y=frame["scale_y_mil_per_mm"],
                ),
            })
        self.assertEqual(operation["expected_pad_positions"], expected)

    def test_rejects_native_five_mm_pad_with_four_mm_drill(self):
        arguments = list(adapter_inputs())
        target = {**arguments[3]}
        components = [dict(component) for component in target["components"]]
        component = next(row for row in components if row["designator"] == "C1")
        pads = [dict(pad) for pad in component["pads"]]
        pads[0].update({"pad_shape": ["RECT", 5 / 0.0254, 5 / 0.0254],
                        "hole": ["ROUND", 4 / 0.0254]})
        component["pads"] = pads
        target["components"] = components
        arguments[3] = target

        with self.assertRaisesRegex(ValueError, "shape/size/hole/metallization"):
            prepare_adapter(arguments)

    def test_splits_operations_within_fixed_action_limit(self):
        arguments = adapter_inputs()
        result = prepare_adapter(arguments, max_operations=2)

        self.assertEqual([batch["operation_count"] for batch in result["batches"]], [2, 2])
        self.assertEqual([batch["operation_offset"] for batch in result["batches"]], [0, 2])
        self.assertTrue(all(len(batch["operations_sha256"]) == 64 for batch in result["batches"]))

    def test_full_candidate_can_be_prepared_as_one_bounded_atomic_batch(self):
        arguments = adapter_inputs(c1_side="bottom")
        result = prepare_adapter(arguments, max_operations=64)

        self.assertEqual(result["component_count"], 4)
        self.assertEqual(result["batch_count"], 1)
        self.assertEqual(result["batches"][0]["operation_count"], 4)

    def test_atomic_candidate_batch_limit_is_hard_bounded(self):
        arguments = adapter_inputs()

        with self.assertRaisesRegex(ValueError, "1..64"):
            prepare_adapter(arguments, max_operations=65)

    def test_rejects_exploratory_candidate_before_preparing_eda_writes(self):
        arguments = list(adapter_inputs())
        arguments[1] = {**arguments[1], "feasible": False, "hard_violation_count": 3}

        with self.assertRaisesRegex(ValueError, "passes all hard constraints"):
            prepare_adapter(arguments)

    def test_rejects_unobserved_coordinate_frame(self):
        arguments = list(adapter_inputs())
        arguments[5] = {**arguments[5], "status": "derived"}

        with self.assertRaisesRegex(ValueError, "must be observed"):
            prepare_adapter(arguments)

    def test_rejects_target_board_outline_that_differs_from_measured_frame(self):
        arguments = list(adapter_inputs())
        target = dict(arguments[3])
        outline = list(target["board_outline_geometry"])
        outline[1] = (outline[1][0] + 1, outline[1][1])
        target["board_outline_geometry"] = tuple(outline)
        arguments[3] = target

        with self.assertRaisesRegex(ValueError, "not bound to the live target board outline"):
            prepare_adapter(arguments)

    def test_rejects_frame_that_fails_to_project_the_complete_source_outline(self):
        arguments = list(adapter_inputs())
        arguments[5] = {**arguments[5], "offset_x_mil": arguments[5]["offset_x_mil"] + 2}

        with self.assertRaisesRegex(ValueError, "does not match the source outline"):
            prepare_adapter(arguments)

    def test_rejects_coordinate_frame_without_independent_named_orientation_basis(self):
        arguments = list(adapter_inputs())
        arguments[5] = {key: value for key, value in arguments[5].items() if key != "axis_basis"}
        with self.assertRaisesRegex(ValueError, "direction remains ambiguous"):
            prepare_adapter(arguments)

    def test_symmetric_closed_outline_does_not_choose_global_axis_direction(self):
        source = ((0, 0), (20, 0), (20, 12), (0, 12))
        target = tuple((500 - x * 39.3700787402, 900 + y * 39.3700787402)
                       for x, y in (*source, source[0]))

        candidates = _outline_axis_transform_candidates(source, target)

        self.assertEqual({(row["sign_x"], row["sign_y"]) for row in candidates},
                         {(1, 1), (1, -1), (-1, 1), (-1, -1)})
        self.assertLess(max(row["outline_max_residual_mil"] for row in candidates), 1e-9)
        with self.assertRaisesRegex(ValueError, "direction remains ambiguous"):
            _resolve_outline_axis_transform(source, target)

    def test_named_non_collinear_datums_resolve_only_the_matching_axis_transform(self):
        source = ((0, 0), (20, 0), (20, 12), (0, 12))
        scale = 39.3700787402
        target = tuple((500 - x * scale, 900 + y * scale)
                       for x, y in (*source, source[0]))
        datums = [
            {"name": name, "source_point_mm": point,
             "target_point_mil": (500 - point[0] * scale, 900 + point[1] * scale)}
            for name, point in (("mount-A", (2, 3)), ("mount-B", (18, 3)), ("mount-C", (2, 10)))
        ]

        resolved = _resolve_outline_axis_transform(source, target, named_datums=datums)

        self.assertEqual((resolved["sign_x"], resolved["sign_y"]), (-1, 1))
        self.assertLess(resolved["outline_max_residual_mil"], 1e-9)

    def test_named_datums_must_be_geometrically_independent_and_concrete(self):
        source = ((0, 0), (20, 0), (20, 12), (0, 12))
        scale = 39.3700787402
        target = tuple((500 - x * scale, 900 + y * scale)
                       for x, y in (*source, source[0]))
        collinear = [
            {"name": f"mount-{index}", "source_point_mm": (index, 2),
             "target_point_mil": (500 - index * scale, 900 + 2 * scale)}
            for index in (2, 8, 16)
        ]
        with self.assertRaisesRegex(ValueError, "non-collinear"):
            _resolve_outline_axis_transform(source, target, named_datums=collinear)
        with self.assertRaisesRegex(ValueError, "At least three"):
            _resolve_outline_axis_transform(source, target, named_datums=collinear[:2])
        unsupported_claim = [{**datum, "verified": True} for datum in collinear]
        with self.assertRaisesRegex(ValueError, "only a name and source/target coordinates"):
            _resolve_outline_axis_transform(source, target, named_datums=unsupported_claim)
        with self.assertRaisesRegex(ValueError, "explicitly closed"):
            _outline_axis_transform_candidates(source, target[:-1])

    def test_rejects_unresolved_device_library_identity(self):
        arguments = list(adapter_inputs())
        problem = arguments[0]
        component = problem.components[0]
        arguments[0] = replace(
            problem,
            components=(
                replace(component, device_library_status="unresolved"),
                *problem.components[1:],
            ),
        )

        with self.assertRaisesRegex(ValueError, "Device/Footprint library mapping is not fully observed"):
            prepare_adapter(arguments)

    def test_rejects_crosswalk_without_passing_native_connectivity_receipts(self):
        arguments = list(adapter_inputs())
        arguments[4] = {**arguments[4], "connectivity_comparison_status": "partial"}

        with self.assertRaisesRegex(ValueError, "passing native-connectivity"):
            prepare_adapter(arguments)

    def test_applies_observed_rotation_handedness_and_offset(self):
        arguments = list(adapter_inputs(c1_side="bottom", c1_rotations=(90,)))
        arguments[5] = {
            **arguments[5],
            "rotation_sign": -1,
            "rotation_offset_degrees": 90,
        }

        result = prepare_adapter(arguments)

        bottom_component = next(
            operation for operation in result["batches"][0]["operations"]
            if operation["component_id"] == "c-c1"
        )
        self.assertEqual(bottom_component["rotation"], 0)

    def test_rejects_changed_poses_with_a_reused_geometry_receipt(self):
        arguments = list(adapter_inputs())
        candidate = arguments[1]
        changed_poses = {key: dict(value) for key, value in candidate["poses"].items()}
        changed_poses["c-u1"] = {"x_mm": 5, "y_mm": 5, "rotation": 0, "side": "top"}
        arguments[1] = {**candidate, "poses": changed_poses}

        with self.assertRaisesRegex(ValueError, "Candidate identity digest"):
            prepare_adapter(arguments)

    def test_rejects_a_feasible_pose_forgery_with_recomputed_hashes(self):
        arguments = list(adapter_inputs())
        problem, candidate, _geometry, _target, _crosswalk, _frame, _constraints, config = arguments
        changed_poses = {key: dict(value) for key, value in candidate["poses"].items()}
        changed_poses["c-c1"]["x_mm"] += 0.001
        forged = {**candidate, "poses": changed_poses}
        pose_objects = {
            component_id: Pose(row["x_mm"], row["y_mm"], row["rotation"], row["side"])
            for component_id, row in changed_poses.items()
        }
        forged["candidate_id"] = _candidate_digest(problem, pose_objects, config, 0)[:20]
        arguments[1] = forged
        arguments[2] = verify_candidate_geometry(
            problem, forged, edge_clearance_mm=config.edge_clearance_mm
        )

        self.assertEqual(arguments[2]["status"], "geometric_checks_pass")
        self.assertEqual(arguments[2]["independent_geometry_violation_count"], 0)
        with self.assertRaisesRegex(ValueError, "deterministic optimizer replay"):
            prepare_adapter(arguments)

    def test_rejects_infeasible_candidate_with_a_forged_identity_and_geometry_receipt(self):
        arguments = list(adapter_inputs())
        candidate = arguments[1]
        colliding = {
            **candidate,
            "poses": {
                component.component_id: {"x_mm": 5.0, "y_mm": 5.0, "rotation": 0, "side": "top"}
                for component in test_problem().components
            },
            "feasible": True,
            "hard_violation_count": 0,
        }
        colliding_pose_objects = {
            component_id: Pose(row["x_mm"], row["y_mm"], row["rotation"], row["side"])
            for component_id, row in colliding["poses"].items()
        }
        colliding["candidate_id"] = _candidate_digest(
            arguments[0], colliding_pose_objects, arguments[7], 0
        )[:20]
        arguments[1] = colliding
        arguments[2] = verify_candidate_geometry(
            arguments[0], colliding, edge_clearance_mm=arguments[7].edge_clearance_mm
        )

        with self.assertRaisesRegex(ValueError, "Recomputed hard constraints"):
            prepare_adapter(arguments)

    def test_rejects_a_geometry_receipt_with_a_different_pose_hash(self):
        arguments = list(adapter_inputs())
        arguments[2] = {**arguments[2], "pose_sha256": "0" * 64}

        with self.assertRaisesRegex(ValueError, "receipt is stale"):
            prepare_adapter(arguments)

    def test_rejects_candidate_iteration_metadata_that_is_missing_or_coerced(self):
        for value in (None, True, -1):
            with self.subTest(value=value):
                arguments = list(adapter_inputs())
                arguments[1] = {**arguments[1], "iteration": value}

                with self.assertRaisesRegex(ValueError, "completed iteration count"):
                    prepare_adapter(arguments)

        arguments = list(adapter_inputs())
        arguments[1] = {**arguments[1], "iteration": arguments[7].iterations_per_candidate + 1}
        with self.assertRaisesRegex(ValueError, "bounded integer completed iteration count"):
            prepare_adapter(arguments)


if __name__ == "__main__":
    unittest.main()
