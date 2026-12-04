"""Tests for building optimizer inputs from verified KiCad evidence."""
from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tests.test_board_mechanics import mechanical_board
from tools.board_mechanics import extract_rp2040_reference_mechanical_geometry
from tools.placement_cli import read_problem, run
from tools.placement_inputs import (
    add_source_fixed_mechanical_holes,
    add_schematic_placement_note_relations,
    apply_single_sided_top_policy,
    bind_soft_relations_to_exact_pin_groups,
    build_kicad_placement_input,
    build_native_library_identity_crosswalk,
    derive_kicad_differential_pairs,
    read_kicad_design_rules,
)


SOURCE_SHA = "a" * 64
RECEIPT_SHA = "b" * 64
RULE_SHA = "c" * 64


def challenge_inputs():
    schematic = {
        "status": "observed",
        "source_id": "fixture.kicad_sch",
        "source_sha256": SOURCE_SHA,
        "components": [{
            "reference": "J1",
            "schematic_component_id": "symbol-j1",
            "footprint": "Test:Connector",
            "pins": [
                {"number": "1", "net_id": "net-data", "net_names": ["DATA"],
                 "no_connect": False, "status": "connected"},
                {"number": "2", "net_id": None, "net_names": [],
                 "no_connect": True, "status": "explicit_no_connect"},
            ],
        }],
    }
    footprints = [{
        "reference": "J1",
        "schematic_component_id": "symbol-j1",
        "lib_id": "Test:Connector",
        "geometry_id": "geometry-j1",
        "geometry_status": "observed",
        "geometry_sha256": SOURCE_SHA,
        "courtyard_local_mm": [[0, 0], [2, 0], [2, 2], [0, 2]],
        "courtyard_layer": "F.CrtYd",
        "courtyard_is_conservative": False,
        "pads": [
            {"primitive_id": "pad-j1-1", "number": "1", "type": "smd", "shape": "rect",
             "local_x_mm": 0.5, "local_y_mm": 0.5, "width_mm": 0.5, "height_mm": 0.5,
             "local_rotation_degrees": 0, "plated": True, "hole_diameter_mm": None},
            {"primitive_id": "pad-j1-2", "number": "2", "type": "smd", "shape": "rect",
             "local_x_mm": 1.5, "local_y_mm": 1.5, "width_mm": 0.5, "height_mm": 0.5,
             "local_rotation_degrees": 0, "plated": True, "hole_diameter_mm": None},
        ],
        "source_id": "fixture.kicad_pcb",
        "source_sha256": SOURCE_SHA,
    }]
    outline = {
        "status": "observed",
        "source_id": "fixture.kicad_pcb",
        "source_sha256": SOURCE_SHA,
        "outline_local_mm": [[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]],
    }
    comparison = {
        "status": "pass",
        "physical_only_components": [],
    }
    inventory = {
        "components": [{
            "reference": "J1",
            "source_footprint_uuid": "footprint-j1",
            "resolved": {"footprint_found": True},
        }],
    }
    payload = build_kicad_placement_input(
        schematic,
        footprints,
        outline,
        comparison,
        inventory,
        project_id="fixture-project",
        project_sha256=SOURCE_SHA,
        comparison_receipt_path="comparison.json",
        comparison_receipt_sha256=RECEIPT_SHA,
        rule_source_id="fixture.kicad_pro",
        rule_source_sha256=RULE_SHA,
        min_hole_gap_mm=0.25,
        min_hole_copper_clearance_mm=0.25,
        edge_clearance_mm=0.3,
        unknown_hard_constraints=("USB routing rules need calibration",),
        optimizer={
            "candidate_count": 1,
            "iterations_per_candidate": 1,
            "grid_step_mm": 1,
            "random_seed": 9,
        },
    )
    return payload


def challenge_inputs_footprint():
    return {
        "reference": "J1",
        "schematic_component_id": "symbol-j1",
        "lib_id": "Test:Connector",
        "geometry_id": "geometry-j1",
        "geometry_status": "observed",
        "courtyard_local_mm": [[0, 0], [2, 0], [2, 2], [0, 2]],
        "courtyard_is_conservative": False,
        "pads": [
            {"primitive_id": "pad-j1-1", "number": "1", "shape": "rect", "type": "smd",
             "local_x_mm": 0.5, "local_y_mm": 0.5, "width_mm": 0.5, "height_mm": 0.5,
             "local_rotation_degrees": 0, "plated": True, "hole_diameter_mm": None,
             "layers": ["F.Cu"], "net_name": "DATA"},
            {"primitive_id": "pad-j1-2", "number": "2", "shape": "rect", "type": "smd",
             "local_x_mm": 1.5, "local_y_mm": 1.5, "width_mm": 0.5, "height_mm": 0.5,
             "local_rotation_degrees": 0, "plated": True, "hole_diameter_mm": None,
             "layers": ["F.Cu"], "net_name": None},
        ],
        "source_id": "fixture.kicad_pcb",
        "source_sha256": SOURCE_SHA,
    }


def mechanical_placement_seed(board_sha256, outline):
    components = []
    geometries = []
    for index in range(1, 5):
        reference = f"MH{index}"
        component_id = f"component-{reference}"
        geometry_id = f"geometry-{reference}"
        pad_id = f"pad-{reference}"
        components.append({
            "component_id": component_id,
            "reference": reference,
            "geometry_id": geometry_id,
            "locked": False,
            "allowed_rotations": [0, 90, 180, 270],
            "side": "fixed",
            "fixed_pose": None,
            "physical_only": True,
        })
        geometries.append({
            "geometry_id": geometry_id,
            "pads": [{
                "primitive_id": pad_id,
                "number": None,
                "local_x_mm": 0.0,
                "local_y_mm": 0.0,
                "plated": False,
                "hole_diameter_mm": 2.75,
            }],
        })
    return {
        "schema_version": "pcb-placement-problem/1.4.0",
        "problem_id": "base-problem",
        "source": {"project_id": "rp2040-minimal-open-source", "board_id": board_sha256},
        "outline_evidence": {"sha256": board_sha256},
        "board_outline_mm": outline,
        "components": components,
        "geometries": geometries,
        "constraints": {"fixed_mechanical_holes": []},
    }


class PlacementInputTests(unittest.TestCase):
    def test_fixed_mechanical_hole_overlay_binds_and_locks_source_component_poses(self):
        with TemporaryDirectory() as directory:
            source_path = Path(directory) / "source.kicad_pcb"
            source_path.write_text(mechanical_board(), encoding="utf-8")
            mechanical_geometry = extract_rp2040_reference_mechanical_geometry(source_path)
            board_sha = mechanical_geometry["source"]["sha256"]
            problem = mechanical_placement_seed(
                board_sha, mechanical_geometry["board_outline"]["sampled_polygon_mm"]
            )

            result = add_source_fixed_mechanical_holes(problem, source_path)

            changed_source = mechanical_board(
                extra_primitives='(gr_text "source-hash-recheck" (at 2 2) '
                '(layer "F.SilkS") (effects (font (size 1 1) (thickness 0.15))))'
            )
            changed_path = Path(directory) / "changed.kicad_pcb"
            changed_path.write_text(changed_source, encoding="utf-8")
            changed_mechanics = extract_rp2040_reference_mechanical_geometry(changed_path)
            changed_problem = json.loads(json.dumps(problem))
            changed_problem["source"]["board_id"] = changed_mechanics["source"]["sha256"]
            changed_problem["outline_evidence"]["sha256"] = changed_mechanics["source"]["sha256"]
            changed = add_source_fixed_mechanical_holes(changed_problem, changed_path)

        self.assertEqual(result["schema_version"], "pcb-placement-problem/1.6.0")
        self.assertNotEqual(result["problem_id"], problem["problem_id"])
        self.assertEqual(len(result["constraints"]["fixed_mechanical_holes"]), 4)
        self.assertFalse(problem["components"][0]["locked"])
        for index, (component, hole) in enumerate(zip(
                result["components"], result["constraints"]["fixed_mechanical_holes"]), start=1):
            self.assertEqual(component["reference"], f"MH{index}")
            self.assertTrue(component["locked"])
            self.assertEqual(component["side"], "top")
            self.assertEqual(component["fixed_pose"], {
                "x_mm": hole["center_mm"][0],
                "y_mm": hole["center_mm"][1],
                "rotation": 0,
                "side": "top",
            })
            self.assertEqual(hole["component_id"], component["component_id"])
            self.assertEqual(hole["pad_primitive_id"], f"pad-MH{index}")
            self.assertEqual(hole["source_rotation_degrees"], 0)
            self.assertEqual(hole["source_layer"], "F.Cu")
        self.assertEqual(
            result["constraints"]["fixed_mechanical_holes"][0]["drill_diameter_mm"],
            2.75,
        )
        self.assertEqual(
            result["constraints"]["fixed_mechanical_holes"][0]["surface_copper_keepout_diameter_mm"],
            6.0,
        )
        self.assertEqual(
            result["constraints"]["fixed_mechanical_holes"][0]["surface_copper_keepout_layers"],
            ["F.Cu", "B.Cu"],
        )
        self.assertIn(
            "The source two-layer design does not establish mounting-hole copper keepouts on internal layers of the four-layer target.",
            result["constraints"]["unknown_hard_constraints"],
        )
        self.assertNotIn("mask_pad_diameter_mm", result["constraints"]["fixed_mechanical_holes"][0])
        self.assertEqual(
            result["constraints"]["fixed_mechanical_holes"][0]["evidence"]["sha256"],
            board_sha,
        )

        top_policy = apply_single_sided_top_policy(result)
        original_poses = {
            component["reference"]: component["fixed_pose"]
            for component in result["components"]
            if component["reference"].startswith("MH")
        }
        for component in top_policy["components"]:
            if component["reference"].startswith("MH"):
                self.assertTrue(component["locked"])
                self.assertEqual(component["fixed_pose"], original_poses[component["reference"]])

        self.assertNotEqual(result["problem_id"], changed["problem_id"])

    def test_fixed_mechanical_hole_overlay_rejects_offset_or_duplicate_component_pads(self):
        with TemporaryDirectory() as directory:
            source_path = Path(directory) / "source.kicad_pcb"
            source_path.write_text(mechanical_board(), encoding="utf-8")
            mechanical_geometry = extract_rp2040_reference_mechanical_geometry(source_path)
            board_sha = mechanical_geometry["source"]["sha256"]
            outline = mechanical_geometry["board_outline"]["sampled_polygon_mm"]

            offset = mechanical_placement_seed(board_sha, outline)
            offset["geometries"][0]["pads"][0]["local_x_mm"] = 0.01
            with self.assertRaisesRegex(ValueError, "centered at the footprint origin"):
                add_source_fixed_mechanical_holes(offset, source_path)

            duplicate = mechanical_placement_seed(board_sha, outline)
            duplicate["components"][1]["component_id"] = duplicate["components"][0]["component_id"]
            with self.assertRaisesRegex(ValueError, "repeats component_id"):
                add_source_fixed_mechanical_holes(duplicate, source_path)

    def test_fixed_mechanical_hole_overlay_rejects_source_or_outline_mismatch(self):
        with TemporaryDirectory() as directory:
            source_path = Path(directory) / "source.kicad_pcb"
            source_path.write_text(mechanical_board(), encoding="utf-8")
            mechanical_geometry = extract_rp2040_reference_mechanical_geometry(source_path)
            board_sha = mechanical_geometry["source"]["sha256"]
            outline = mechanical_geometry["board_outline"]["sampled_polygon_mm"]
            problem = {
                "schema_version": "pcb-placement-problem/1.4.0",
                "problem_id": "base-problem",
                "source": {"board_id": "d" * 64},
                "outline_evidence": {"sha256": "d" * 64},
                "board_outline_mm": outline,
                "constraints": {},
            }
            with self.assertRaisesRegex(ValueError, "exact source Board and outline hashes"):
                add_source_fixed_mechanical_holes(problem, source_path)

            problem["source"]["board_id"] = board_sha
            problem["outline_evidence"]["sha256"] = board_sha
            problem["board_outline_mm"] = [[0, 0], [39, 0], [40, 40], [0, 40], [0, 0]]
            with self.assertRaisesRegex(ValueError, "exactly match the placement board outline"):
                add_source_fixed_mechanical_holes(problem, source_path)

    def test_builder_automatically_anchors_usb_resistor_notes_to_exact_mcu_pads(self):
        net_ids = {
            "USB_D+": "net-usb-dp-external",
            "USB_DM_INTERNAL": "net-usb-dp-chip",
            "USB_D-": "net-usb-dm-external",
            "USB_DP_INTERNAL": "net-usb-dm-chip",
        }
        schematic = {
            "status": "observed", "source_id": "fixture.kicad_sch", "source_sha256": SOURCE_SHA,
            "components": [
                {"reference": "U1", "value": "RP2040", "schematic_component_id": "sym-u1",
                 "footprint": "Test:U1", "on_board": True, "pins": [
                     {"number": "46", "pin_name": "USB_DM", "electrical_type": "bidirectional",
                      "net_id": net_ids["USB_DP_INTERNAL"], "net_names": [], "no_connect": False, "status": "connected"},
                     {"number": "47", "pin_name": "USB_DP", "electrical_type": "bidirectional",
                      "net_id": net_ids["USB_DM_INTERNAL"], "net_names": [], "no_connect": False, "status": "connected"},
                 ]},
                {"reference": "R3", "value": "27", "library_symbol_id": "Device:Resistor", "schematic_component_id": "sym-r3",
                 "footprint": "Test:R", "on_board": True, "pins": [
                     {"number": "1", "pin_name": "1", "electrical_type": "passive",
                      "net_id": net_ids["USB_D+"], "net_names": ["USB_D+"], "no_connect": False, "status": "connected"},
                     {"number": "2", "pin_name": "2", "electrical_type": "passive",
                      "net_id": net_ids["USB_DM_INTERNAL"], "net_names": [], "no_connect": False, "status": "connected"},
                 ]},
                {"reference": "R4", "value": "27", "library_symbol_id": "Device:Resistor", "schematic_component_id": "sym-r4",
                 "footprint": "Test:R", "on_board": True, "pins": [
                     {"number": "1", "pin_name": "1", "electrical_type": "passive",
                      "net_id": net_ids["USB_D-"], "net_names": ["USB_D-"], "no_connect": False, "status": "connected"},
                     {"number": "2", "pin_name": "2", "electrical_type": "passive",
                      "net_id": net_ids["USB_DP_INTERNAL"], "net_names": [], "no_connect": False, "status": "connected"},
                 ]},
                {"reference": "J1", "value": "10103594-0001LF", "schematic_component_id": "sym-j1",
                 "footprint": "Test:USB", "on_board": True, "pins": [
                     {"number": "2", "pin_name": "D-", "electrical_type": "bidirectional",
                      "net_id": net_ids["USB_D-"], "net_names": ["USB_D-"], "no_connect": False, "status": "connected"},
                     {"number": "3", "pin_name": "D+", "electrical_type": "bidirectional",
                      "net_id": net_ids["USB_D+"], "net_names": ["USB_D+"], "no_connect": False, "status": "connected"},
                 ]},
            ],
            "placement_notes": [{
                "note_id": "usb-series-note", "text": "Make sure R3 and R4 are close to RP2040",
                "source_id": "fixture.kicad_sch", "source_sha256": SOURCE_SHA,
            }],
        }
        role_rows = [
            {"reference": "U1", "roles": [{"name": "controller_candidate", "status": "derived"}]},
            {"reference": "R3", "roles": []},
            {"reference": "R4", "roles": []},
            {"reference": "J1", "roles": [{"name": "external_interface_candidate", "status": "derived"}]},
        ]
        functional = {
            "status": "derived", "source_id": "fixture.kicad_sch", "source_sha256": SOURCE_SHA,
            "component_roles": role_rows,
            "candidate_blocks": {"controller": ["U1"]},
            "network_topology": {"component_count": 4, "connected_net_count": 4},
            "limitations": [],
        }
        pad_specs = {
            "U1": [("46", "net-usb-dm-chip"), ("47", "net-usb-dp-chip")],
            "R3": [("1", "net-usb-dp-external"), ("2", "net-usb-dp-chip")],
            "R4": [("1", "net-usb-dm-external"), ("2", "net-usb-dm-chip")],
            "J1": [("2", "net-usb-dm-external"), ("3", "net-usb-dp-external")],
        }
        footprints = []
        inventory_rows = []
        for reference, component in ((item["reference"], item) for item in schematic["components"]):
            footprint_id = f"fp-{reference}"
            footprints.append({
                "reference": reference, "schematic_component_id": component["schematic_component_id"],
                "lib_id": component["footprint"], "geometry_id": f"geom-{reference}",
                "geometry_status": "observed", "courtyard_local_mm": [[-1,-1],[1,-1],[1,1],[-1,1]],
                "courtyard_is_conservative": False,
                "pads": [{
                    "primitive_id": f"pad-{reference}-{number}", "number": number,
                    "type": "smd", "shape": "rect", "local_x_mm": index * 0.4,
                    "local_y_mm": 0.0, "width_mm": 0.3, "height_mm": 0.3,
                    "local_rotation_degrees": 0.0, "plated": False,
                    "hole_diameter_mm": None, "layers": ["F.Cu"],
                    "net_name": next((name for name, net_id in net_ids.items() if net_id == declared_net), None),
                } for index, (number, declared_net) in enumerate(pad_specs[reference])],
                "source_id": "fixture.kicad_pcb", "source_sha256": SOURCE_SHA,
            })
            inventory_rows.append({
                "reference": reference, "source_footprint_uuid": footprint_id,
                "resolved": {"footprint_found": True},
            })
        comparison = {"status": "pass", "physical_only_components": []}
        outline = {
            "status": "observed", "source_id": "fixture.kicad_pcb", "source_sha256": SOURCE_SHA,
            "outline_local_mm": [[0,0],[60,0],[60,40],[0,40]],
        }

        payload = build_kicad_placement_input(
            schematic, footprints, outline, comparison, {"components": inventory_rows},
            project_id="fixture-project", project_sha256=SOURCE_SHA,
            comparison_receipt_path="comparison.json", comparison_receipt_sha256=RECEIPT_SHA,
            rule_source_id="fixture.kicad_pro", rule_source_sha256=RULE_SHA,
            min_hole_gap_mm=None, min_hole_copper_clearance_mm=None,
            edge_clearance_mm=0.0, unknown_hard_constraints=("USB routing target stackup remains unknown",),
            functional_analysis=functional,
        )

        resistor_notes = [
            relation for relation in payload["constraints"]["relations"]
            if relation.get("source_note", {}).get("note_id") == "usb-series-note"
        ]
        self.assertEqual(len(resistor_notes), 2)
        self.assertTrue(all(relation["maximum_distance_mm"] == 0.0 for relation in resistor_notes))
        self.assertEqual({tuple(relation["supporting_net_ids"]) for relation in resistor_notes}, {
            ("net-usb-dp-chip",), ("net-usb-dm-chip",),
        })
        pad_number_groups = {
            tuple(tuple(pad[1] for pad in group) for group in relation["pad_groups"])
            for relation in resistor_notes
        }
        self.assertEqual(pad_number_groups, {
            (("pad-R3-2",), ("pad-U1-47",)),
            (("pad-R4-2",), ("pad-U1-46",)),
        })
    def test_note_bound_usb_resistor_relation_refines_to_exact_physical_pads(self):
        relation = {
            "relation_id": "placement-note:usb:R3:U3",
            "kind": "near",
            "components": ["c-r3", "c-u3"],
            "maximum_distance_mm": 7.65,
            "hard": False,
            "status": "observed",
            "evidence": {"status": "observed", "source_id": "fixture.kicad_sch",
                         "locator": "KiCad placement text usb", "sha256": SOURCE_SHA},
            "rationale": ["Source schematic requests proximity."],
            "shared_net_ids": [],
            "source_note": {"note_id": "usb", "text": "Make sure R3 is close to RP2040"},
        }
        payload = {
            "schema_version": "pcb-placement-problem/1.2.0",
            "problem_id": "fixture-problem",
            "functional_analysis": {"source_schematic_sha256": SOURCE_SHA},
            "components": [
                {"component_id": "c-r3", "reference": "R3", "geometry_id": "g-r3"},
                {"component_id": "c-u3", "reference": "U3", "geometry_id": "g-u3"},
            ],
            "geometries": [
                {"geometry_id": "g-r3", "pads": [
                    {"primitive_id": "r3-1", "number": "1"},
                    {"primitive_id": "r3-2", "number": "2"},
                ]},
                {"geometry_id": "g-u3", "pads": [
                    {"primitive_id": "u3-47", "number": "47"},
                    {"primitive_id": "u3-57a", "number": "57"},
                    {"primitive_id": "u3-57b", "number": "57"},
                ]},
            ],
            "nets": [{"net_id": "usb-dp-chip", "endpoints": [
                ["c-r3", "r3-2"], ["c-u3", "u3-47"],
            ]}],
            "constraints": {"relations": [relation]},
        }
        refinement = {
            "relation_id": relation["relation_id"],
            "kind": "near",
            "components": ["R3", "U3"],
            "maximum_distance_mm": 0.0,
            "hard": False,
            "evidence": relation["evidence"],
            "source_note": relation["source_note"],
            "pin_groups": [[("R3", "2")], [("U3", "47")]],
            "shared_net_ids": ["usb-dp-chip"],
        }

        result = bind_soft_relations_to_exact_pin_groups(payload, [refinement])

        bound = result["constraints"]["relations"][0]
        self.assertEqual(bound["maximum_distance_mm"], 0.0)
        self.assertFalse(bound["hard"])
        self.assertEqual(bound["pad_groups"], [[
            ["c-r3", "r3-2"],
        ], [
            ["c-u3", "u3-47"],
        ]])
        self.assertEqual(payload["constraints"]["relations"], [relation])
        self.assertNotEqual(result["problem_id"], payload["problem_id"])

    def test_exact_pad_note_refinement_accepts_positive_relation_specific_weight(self):
        relation = {
            "relation_id": "placement-note:usb:R3:U3", "kind": "near",
            "components": ["c-r3", "c-u3"], "maximum_distance_mm": 7.65, "hard": False,
            "status": "observed", "evidence": {"status": "observed", "source_id": "fixture.kicad_sch",
            "locator": "KiCad placement text usb", "sha256": SOURCE_SHA},
            "rationale": [], "shared_net_ids": [],
            "source_note": {"note_id": "usb", "text": "Make sure R3 is close to RP2040"},
        }
        problem = {
            "schema_version": "pcb-placement-problem/1.3.0", "problem_id": "fixture-problem",
            "functional_analysis": {"source_schematic_sha256": SOURCE_SHA},
            "components": [
                {"component_id": "c-r3", "reference": "R3", "geometry_id": "g-r3"},
                {"component_id": "c-u3", "reference": "U3", "geometry_id": "g-u3"},
            ],
            "geometries": [
                {"geometry_id": "g-r3", "pads": [{"primitive_id": "r3-2", "number": "2"}]},
                {"geometry_id": "g-u3", "pads": [{"primitive_id": "u3-47", "number": "47"}]},
            ],
            "nets": [{"net_id": "usb-dp-chip", "endpoints": [["c-r3", "r3-2"], ["c-u3", "u3-47"]]}],
            "constraints": {"relations": [relation]},
        }
        refinement = {
            "relation_id": relation["relation_id"], "kind": "near", "components": ["R3", "U3"],
            "maximum_distance_mm": 0.0, "hard": False, "evidence": relation["evidence"],
            "source_note": relation["source_note"], "pin_groups": [[("R3", "2")], [("U3", "47")]],
            "shared_net_ids": ["usb-dp-chip"], "supporting_net_ids": ["usb-dp-chip"],
            "objective_weight": 3.0,
        }

        result = bind_soft_relations_to_exact_pin_groups(problem, [refinement])

        self.assertEqual(result["schema_version"], "pcb-placement-problem/1.6.0")
        self.assertEqual(result["constraints"]["relations"][0]["objective_weight"], 3.0)

    def test_note_bound_usb_resistor_relation_rejects_wrong_supporting_net(self):
        relation = {
            "relation_id": "placement-note:usb:R3:U3", "kind": "near",
            "components": ["c-r3", "c-u3"], "maximum_distance_mm": 7.65, "hard": False,
            "status": "observed", "evidence": {"status": "observed", "source_id": "fixture.kicad_sch",
            "locator": "KiCad placement text usb", "sha256": SOURCE_SHA},
            "rationale": [], "shared_net_ids": [],
            "source_note": {"note_id": "usb", "text": "Make sure R3 is close to RP2040"},
        }
        payload = {
            "schema_version": "pcb-placement-problem/1.2.0", "problem_id": "fixture-problem",
            "functional_analysis": {"source_schematic_sha256": SOURCE_SHA},
            "components": [
                {"component_id": "c-r3", "reference": "R3", "geometry_id": "g-r3"},
                {"component_id": "c-u3", "reference": "U3", "geometry_id": "g-u3"},
            ],
            "geometries": [
                {"geometry_id": "g-r3", "pads": [{"primitive_id": "r3-2", "number": "2"}]},
                {"geometry_id": "g-u3", "pads": [{"primitive_id": "u3-47", "number": "47"}]},
            ],
            "nets": [{"net_id": "usb-dp-chip", "endpoints": [["c-r3", "r3-2"], ["c-u3", "u3-47"]]}],
            "constraints": {"relations": [relation]},
        }
        refinement = {
            **relation, "components": ["R3", "U3"],
            "pin_groups": [[("R3", "2")], [("U3", "47")]],
            "shared_net_ids": ["unknown-net"],
        }

        with self.assertRaisesRegex(ValueError, "one Net"):
            bind_soft_relations_to_exact_pin_groups(payload, [refinement])

    def test_schematic_note_overlay_changes_only_relations_and_problem_identity(self):
        payload = challenge_inputs()
        relation = {
            "relation_id": "placement-note:note-1:J1:C1",
            "kind": "near",
            "components": ["symbol-j1", "symbol-c1"],
            "maximum_distance_mm": 6.0,
            "hard": False,
            "status": "observed",
            "evidence": {"status": "observed", "source_id": "fixture.kicad_sch",
                         "locator": "source note note-1", "sha256": SOURCE_SHA},
            "rationale": ["Source schematic requests proximity."],
            "supporting_net_ids": ["net-data"],
            "source_note": {"note_id": "note-1", "text": "Make sure J1 is close to C1"},
            "pad_groups": [[[
                "symbol-j1", "pad-j1-1"
            ]]],
        }
        capacitor = dict(payload["components"][0])
        capacitor.update({"component_id": "symbol-c1", "reference": "C1"})
        payload["components"].append(capacitor)

        result = add_schematic_placement_note_relations(payload, [relation])

        self.assertEqual(result["components"], payload["components"])
        self.assertEqual(result["geometries"], payload["geometries"])
        self.assertEqual(result["nets"], payload["nets"])
        self.assertEqual(result["hard_rules"], payload["hard_rules"])
        self.assertEqual(result["constraints"]["relations"][-1], relation)
        self.assertNotEqual(result["problem_id"], payload["problem_id"])
        self.assertEqual(payload["constraints"]["relations"], [])

    def test_schematic_note_overlay_rejects_hard_or_wrong_source_relations(self):
        payload = challenge_inputs()
        relation = {
            "relation_id": "placement-note:note-1:J1:C1",
            "kind": "near",
            "components": ["symbol-j1", "symbol-c1"],
            "maximum_distance_mm": 6.0,
            "hard": False,
            "status": "observed",
            "evidence": {"status": "observed", "source_id": "fixture.kicad_sch",
                         "locator": "source note note-1", "sha256": SOURCE_SHA},
            "rationale": ["Source schematic requests proximity."],
            "supporting_net_ids": [],
            "source_note": {"note_id": "note-1", "text": "Make sure J1 is close to C1"},
        }
        capacitor = dict(payload["components"][0])
        capacitor.update({"component_id": "symbol-c1", "reference": "C1"})
        payload["components"].append(capacitor)
        relation["hard"] = True

        with self.assertRaisesRegex(ValueError, "must remain soft"):
            add_schematic_placement_note_relations(payload, [relation])

        relation["hard"] = False
        relation["evidence"]["sha256"] = "f" * 64
        with self.assertRaisesRegex(ValueError, "not bound to the input schematic"):
            add_schematic_placement_note_relations(payload, [relation])

    def test_single_sided_top_policy_is_explicit_and_preserves_other_unknowns(self):
        payload = challenge_inputs()
        payload["constraints"]["unknown_hard_constraints"] = [
            "Backside assembly capability, exact connector access needs confirmation.",
            "USB routing rules need calibration.",
        ]

        result = apply_single_sided_top_policy(payload)

        self.assertEqual(result["components"][0]["side"], "top")
        self.assertEqual(result["placement_policy"]["status"], "selected_policy")
        self.assertEqual(
            result["placement_policy"]["assembly_side"],
            "top_only",
        )
        self.assertEqual(
            result["constraints"]["unknown_hard_constraints"],
            ["exact connector access needs confirmation.", "USB routing rules need calibration."],
        )
        self.assertFalse(result["hard_rules"]["verified"])
        self.assertEqual(payload["components"][0]["side"], "fixed")
        self.assertEqual(
            payload["constraints"]["unknown_hard_constraints"][0],
            "Backside assembly capability, exact connector access needs confirmation.",
        )

    def test_single_sided_top_policy_rejects_locked_bottom_pose(self):
        payload = challenge_inputs()
        payload["components"][0]["locked"] = True
        payload["components"][0]["fixed_pose"] = {
            "x_mm": 2.0,
            "y_mm": 2.0,
            "rotation": 0,
            "side": "bottom",
        }

        with self.assertRaisesRegex(ValueError, "conflicts with the top-side-only policy"):
            apply_single_sided_top_policy(payload)

    def test_kicad_rules_preserve_netclass_patterns_for_pair_resolution(self):
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as temp:
            path = Path(temp) / "fixture.kicad_pro"
            path.write_text(json.dumps({
                "board": {"design_settings": {"rules": {
                    "min_copper_edge_clearance": 0.3,"min_through_hole_diameter":0.25}}},
                "net_settings": {
                    "classes": [{
                        "name": "USB_DIFF_90",
                        "clearance": 0.15,
                        "diff_pair_width": 0.8,
                        "diff_pair_gap": 0.15,
                        "track_width": 0.15,
                    }],
                    "netclass_patterns": [
                        {"netclass": "USB_DIFF_90", "pattern": "/USB_D+"},
                        {"netclass": "USB_DIFF_90", "pattern": "/USB_D-"},
                    ],
                },
            }), encoding="utf-8")

            rules = read_kicad_design_rules(path)

        self.assertEqual(rules["netclass_patterns"], [
            {"netclass": "USB_DIFF_90", "pattern": "/USB_D+"},
            {"netclass": "USB_DIFF_90", "pattern": "/USB_D-"},
        ])
        self.assertEqual(rules["net_classes"][0]["diff_pair_width_mm"], 0.8)
        self.assertEqual(rules["net_classes"][0]["diff_pair_gap_mm"], 0.15)
        self.assertEqual(rules["minimum_copper_edge_clearance_mm"], 0.3)
        self.assertEqual(rules["minimum_through_hole_diameter_mm"], 0.25)

    def test_derives_differential_pair_from_exact_connected_nets_and_class_rules(self):
        schematic = {
            "source_id": "fixture.kicad_sch",
            "source_sha256": SOURCE_SHA,
            "components": [
                {"reference": "J1", "pins": [
                    {"net_id": "net-positive", "net_names": ["USB_D+"]},
                    {"net_id": "net-negative", "net_names": ["USB_D-"]},
                ]},
                {"reference": "U1", "pins": [
                    {"net_id": "net-positive", "net_names": ["USB_D+"]},
                    {"net_id": "net-negative", "net_names": ["USB_D-"]},
                ]},
            ],
        }
        design_rules = {
            "source_id": "fixture.kicad_pro",
            "source_sha256": RULE_SHA,
            "minimum_copper_edge_clearance_mm": 0.3,
            "minimum_through_hole_diameter_mm": 0.25,
            "minimum_hole_gap_mm": 0.25,
            "minimum_hole_clearance_mm": 0.25,
            "net_classes": [{
                "name": "USB_DIFF_90",
                "clearance_mm": 0.15,
                "diff_pair_width_mm": 0.8,
                "diff_pair_gap_mm": 0.15,
            }, {
                "name": "Default",
                "clearance_mm": 0.3,
                "diff_pair_width_mm": 0.2,
                "diff_pair_gap_mm": 0.25,
            }],
            "netclass_patterns": [
                {"netclass": "USB_DIFF_90", "pattern": "/USB_D+"},
                {"netclass": "USB_DIFF_90", "pattern": "/USB_D-"},
            ],
        }

        pairs = derive_kicad_differential_pairs(schematic, design_rules)

        self.assertEqual(len(pairs), 1)
        pair = pairs[0]
        self.assertEqual(pair["positive_net_id"], "net-positive")
        self.assertEqual(pair["negative_net_id"], "net-negative")
        self.assertEqual(pair["trace_width_mm"], 0.8)
        self.assertEqual(pair["trace_gap_mm"], 0.15)
        self.assertEqual(pair["status"], "derived")
        self.assertEqual(pair["pairing_evidence"]["status"], "derived")
        self.assertEqual(pair["rule_evidence"]["status"], "observed")

    def test_builder_carries_source_bound_differential_pair_rules_into_ir(self):
        net_ids = {"USB_D+": "net-usb-positive", "USB_D-": "net-usb-negative"}
        schematic = {
            "status": "observed",
            "source_id": "fixture.kicad_sch",
            "source_sha256": SOURCE_SHA,
            "components": [
                {
                    "reference": reference,
                    "schematic_component_id": f"symbol-{reference.casefold()}",
                    "footprint": footprint_id,
                    "library_symbol_id": symbol_id,
                    "pins": [
                        {"number": "1", "pin_name": "D+", "net_id": net_ids["USB_D+"],
                         "net_names": ["USB_D+"], "no_connect": False, "status": "connected"},
                        {"number": "2", "pin_name": "D-", "net_id": net_ids["USB_D-"],
                         "net_names": ["USB_D-"], "no_connect": False, "status": "connected"},
                    ],
                }
                for reference, footprint_id, symbol_id in (
                    ("J1", "Test:Connector", "Connector:USB"),
                    ("U1", "Test:MCU", "MCU:Controller"),
                )
            ],
        }
        footprints = []
        inventory_rows = []
        for reference, footprint_id, symbol_id in (
            ("J1", "Test:Connector", "Connector:USB"),
            ("U1", "Test:MCU", "MCU:Controller"),
        ):
            footprints.append({
                "reference": reference,
                "schematic_component_id": f"symbol-{reference.casefold()}",
                "lib_id": footprint_id,
                "geometry_id": f"geometry-{reference.casefold()}",
                "geometry_status": "observed",
                "geometry_sha256": SOURCE_SHA,
                "courtyard_local_mm": [[-1, -1], [1, -1], [1, 1], [-1, 1]],
                "courtyard_layer": "F.CrtYd",
                "courtyard_is_conservative": False,
                "pads": [
                    {"primitive_id": f"{reference}-pad-1", "number": "1", "type": "smd",
                     "shape": "rect", "local_x_mm": -0.5, "local_y_mm": 0,
                     "width_mm": 0.3, "height_mm": 0.3, "local_rotation_degrees": 0,
                     "plated": True, "hole_diameter_mm": None, "layers": ["F.Cu"]},
                    {"primitive_id": f"{reference}-pad-2", "number": "2", "type": "smd",
                     "shape": "rect", "local_x_mm": 0.5, "local_y_mm": 0,
                     "width_mm": 0.3, "height_mm": 0.3, "local_rotation_degrees": 0,
                     "plated": True, "hole_diameter_mm": None, "layers": ["F.Cu"]},
                ],
                "source_id": "fixture.kicad_pcb",
                "source_sha256": SOURCE_SHA,
            })
            inventory_rows.append({
                "reference": reference,
                "source_footprint_uuid": f"footprint-{reference.casefold()}",
                "resolved": {"footprint_found": True},
            })
        outline = {
            "status": "observed",
            "source_id": "fixture.kicad_pcb",
            "source_sha256": SOURCE_SHA,
            "outline_local_mm": [[0, 0], [20, 0], [20, 10], [0, 10], [0, 0]],
        }
        comparison = {"status": "pass", "physical_only_components": []}
        design_rules = {
            "source_id": "fixture.kicad_pro",
            "source_sha256": RULE_SHA,
            "minimum_copper_edge_clearance_mm": 0.3,
            "minimum_through_hole_diameter_mm": 0.25,
            "net_classes": [{
                "name": "USB_DIFF_90",
                "clearance_mm": 0.15,
                "diff_pair_width_mm": 0.8,
                "diff_pair_gap_mm": 0.15,
            }, {
                "name": "Default",
                "clearance_mm": 0.3,
                "diff_pair_width_mm": 0.2,
                "diff_pair_gap_mm": 0.25,
            }],
            "netclass_patterns": [
                {"netclass": "USB_DIFF_90", "pattern": "/USB_D+"},
                {"netclass": "USB_DIFF_90", "pattern": "/USB_D-"},
            ],
        }

        payload = build_kicad_placement_input(
            schematic,
            footprints,
            outline,
            comparison,
            {"components": inventory_rows},
            project_id="fixture-project",
            project_sha256=SOURCE_SHA,
            comparison_receipt_path="comparison.json",
            comparison_receipt_sha256=RECEIPT_SHA,
            rule_source_id="fixture.kicad_pro",
            rule_source_sha256=RULE_SHA,
            min_hole_gap_mm=0.25,
            min_hole_copper_clearance_mm=0.25,
            edge_clearance_mm=0.3,
            unknown_hard_constraints=("USB impedance and routed-pair feasibility remain unknown",),
            kicad_design_rules=design_rules,
        )

        with self.assertRaisesRegex(ValueError, "must match the exact hash-bound KiCad project rule"):
            build_kicad_placement_input(
                schematic,
                footprints,
                outline,
                comparison,
                {"components": inventory_rows},
                project_id="fixture-project",
                project_sha256=SOURCE_SHA,
                comparison_receipt_path="comparison.json",
                comparison_receipt_sha256=RECEIPT_SHA,
                rule_source_id="fixture.kicad_pro",
                rule_source_sha256=RULE_SHA,
                min_hole_gap_mm=0.25,
                min_hole_copper_clearance_mm=0.25,
                edge_clearance_mm=0.3,
                unknown_hard_constraints=("USB impedance and routed-pair feasibility remain unknown",),
                kicad_design_rules={
                    **design_rules,
                    "minimum_hole_clearance_mm": 0.2,
                },
            )

        self.assertEqual(len(payload["constraints"]["differential_pairs"]), 1)
        pair = payload["constraints"]["differential_pairs"][0]
        self.assertEqual(pair["positive_net_id"], net_ids["USB_D+"])
        self.assertEqual(pair["negative_net_id"], net_ids["USB_D-"])
        self.assertEqual(pair["trace_width_mm"], 0.8)
        self.assertEqual(pair["trace_gap_mm"], 0.15)
        self.assertEqual(payload["constraints"]["minimum_different_net_pad_clearance_mm"], 0.15)
        self.assertEqual(payload["constraints"]["minimum_copper_edge_clearance_mm"], 0.3)
        self.assertEqual(payload["constraints"]["minimum_through_hole_diameter_mm"], 0.25)
        self.assertTrue(any(
            "Class-specific copper clearance" in item
            for item in payload["constraints"]["unknown_hard_constraints"]
        ))
        self.assertEqual(payload["hard_rules"]["verified"], False)
        with TemporaryDirectory() as temp:
            path = Path(temp) / "problem.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            problem, _ = read_problem(path)
        self.assertEqual(len(problem.differential_pairs), 1)
        self.assertEqual(problem.minimum_copper_edge_clearance_mm, 0.3)

    def test_ambiguous_differential_pattern_does_not_create_pair(self):
        schematic = {
            "source_id": "fixture.kicad_sch",
            "source_sha256": SOURCE_SHA,
            "components": [{"reference": "J1", "pins": [
                {"net_id": "net-positive-a", "net_names": ["USB_D+"]},
                {"net_id": "net-positive-b", "net_names": ["USB_D+"]},
                {"net_id": "net-negative", "net_names": ["USB_D-"]},
            ]}],
        }
        design_rules = {
            "source_id": "fixture.kicad_pro",
            "source_sha256": RULE_SHA,
            "net_classes": [{"name": "USB_DIFF_90", "diff_pair_width_mm": 0.8, "diff_pair_gap_mm": 0.15}],
            "netclass_patterns": [
                {"netclass": "USB_DIFF_90", "pattern": "/USB_D+"},
                {"netclass": "USB_DIFF_90", "pattern": "/USB_D-"},
            ],
        }

        self.assertEqual(derive_kicad_differential_pairs(schematic, design_rules), [])

    def test_explicit_pcb_edge_datum_builds_hash_bound_outline_anchor(self):
        schematic = {
            "status": "observed",
            "source_id": "fixture.kicad_sch",
            "source_sha256": SOURCE_SHA,
            "components": [{
                "reference": "J1",
                "value": "10103594-0001LF",
                "schematic_component_id": "symbol-j1",
                "footprint": "Test:Connector",
                "pins": [{
                    "number": "1", "net_id": "net-gnd", "net_names": ["GND"],
                    "no_connect": False, "status": "connected",
                }],
            }],
        }
        footprints = [{
            "reference": "J1",
            "schematic_component_id": "symbol-j1",
            "lib_id": "Test:Connector",
            "geometry_id": "geometry-j1",
            "geometry_status": "observed",
            "geometry_sha256": SOURCE_SHA,
            "courtyard_local_mm": [[-4, -3], [4, -3], [4, 3], [-4, 3]],
            "courtyard_is_conservative": False,
            "pads": [{
                "primitive_id": "pad-j1-1", "number": "1", "type": "smd", "shape": "rect",
                "local_x_mm": 0, "local_y_mm": 0.5, "width_mm": 0.5, "height_mm": 0.5,
                "local_rotation_degrees": 0, "plated": False, "hole_diameter_mm": None,
            }, {
                "primitive_id": "pad-j1-2", "number": "2", "type": "smd", "shape": "rect",
                "local_x_mm": 0.5, "local_y_mm": 1.0, "width_mm": 0.5, "height_mm": 0.5,
                "local_rotation_degrees": 0, "plated": False, "hole_diameter_mm": None,
            }],
            "board_edge_datums": [{
                "name": "PCB Edge", "status": "observed",
                "local_segment_mm": [[-3.5, 1.7], [3.5, 1.7]],
                "evidence": {
                    "status": "observed", "source_id": "fixture.kicad_pcb",
                    "locator": "J1 Cmts.User PCB Edge line", "sha256": SOURCE_SHA,
                },
            }],
            "source_id": "fixture.kicad_pcb",
            "source_sha256": SOURCE_SHA,
        }]
        outline = {
            "status": "observed", "source_id": "fixture.kicad_pcb",
            "source_sha256": SOURCE_SHA,
            "outline_local_mm": [[0, 0], [20, 0], [20, 10], [0, 10]],
        }
        payload = build_kicad_placement_input(
            schematic, footprints, outline, {"status": "pass"},
            {"components": [{
                "reference": "J1", "source_footprint_uuid": "fp-j1",
                "resolved": {"footprint_found": True},
            }]},
            project_id="fixture-project", project_sha256=SOURCE_SHA,
            comparison_receipt_path="comparison.json",
            comparison_receipt_sha256=RECEIPT_SHA,
            rule_source_id="fixture.kicad_pro", rule_source_sha256=RULE_SHA,
            min_hole_gap_mm=None, min_hole_copper_clearance_mm=None,
            edge_clearance_mm=0.1, unknown_hard_constraints=(),
            functional_analysis={
                "status": "derived", "source_sha256": SOURCE_SHA,
                "component_roles": [{"reference": "J1", "roles": []}],
            },
            mechanical_edge_datum_sources={"J1": {
                "manufacturer_part_number": "10103594-0001LF",
                "part_number_evidence": {
                    "status": "observed", "source_id": "case-rp2040-bom",
                    "locator": "BOM row for reference J1, Manufacturer-PN",
                    "sha256": "7388ee7e75a497553225aed9d118cdc4a150b8b552f87e86315d116795273287",
                },
                "tolerance_mm": 0.05,
                "evidence": {
                    "status": "observed",
                    "source_id": "case-amphenol-10103594-mechanical-drawing",
                    "locator": "Recommended PCB pattern tolerance and PCB END datum",
                    "sha256": "e119d95457dcdcda632b90b3be38ee6ec44b97191be37b54b5b56745e4d5611e",
                },
            }},
        )
        anchor, = payload["constraints"]["edge_anchors"]

        self.assertEqual(payload["schema_version"], "pcb-placement-problem/1.6.0")
        self.assertEqual(anchor["edge"], "outline")
        self.assertTrue(anchor["hard"])
        self.assertEqual(anchor["status"], "derived")
        self.assertEqual(anchor["local_segment_mm"], [[-3.5, 1.7], [3.5, 1.7]])
        self.assertEqual(anchor["local_inward_normal"], [0.0, -1.0])
        self.assertEqual(anchor["supporting_evidence"][0]["source_id"],
                         "case-rp2040-bom")
        self.assertEqual(anchor["supporting_evidence"][1]["source_id"],
                         "case-amphenol-10103594-mechanical-drawing")
        self.assertEqual(anchor["manufacturer_part_number"], "10103594-0001LF")
        self.assertEqual(anchor["schematic_value"], "10103594-0001LF")
        with TemporaryDirectory() as directory:
            path = Path(directory) / "edge-datum-problem.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            problem, _config = read_problem(path)
        self.assertEqual(problem.edge_anchors[0].local_segment[0].x_mm, -3.5)
        self.assertEqual(problem.edge_anchors[0].local_inward_normal.y_mm, -1.0)

    def test_verified_kicad_model_builds_exploratory_cli_input(self):
        payload = challenge_inputs()
        self.assertEqual(payload["schema_version"], "pcb-placement-problem/1.6.0")
        self.assertEqual(payload["nets"][0]["endpoints"], [["symbol-j1", "pad-j1-1"]])
        self.assertEqual(payload["components"][0]["device_id"], None)

        with TemporaryDirectory() as directory:
            path = Path(directory) / "problem.json"
            path.write_text(json.dumps(payload), encoding="utf-8")

            problem, config = read_problem(path)
            result = run(path)

        self.assertEqual(len(problem.components), 1)
        self.assertTrue(config.exploratory_only)
        self.assertEqual(result["status"], "exploratory_candidates_generated")
        self.assertEqual(result["feasible_candidate_count"], 0)
        self.assertFalse(result["candidates"][0]["feasible"])

    def test_derived_soft_relations_are_bound_to_exact_component_ids(self):
        payload = challenge_inputs()
        payload["components"] = [
            {
                **payload["components"][0],
                "component_id": "symbol-u1",
                "reference": "U1",
                "footprint_id": "fp-u1",
                "geometry_id": "g-u1",
                "device_id": None,
            },
            {
                **payload["components"][0],
                "component_id": "symbol-c1",
                "reference": "C1",
                "footprint_id": "fp-c1",
                "geometry_id": "g-c1",
                "device_id": None,
            },
        ]
        payload["geometries"] = [
            {
                **payload["geometries"][0], "geometry_id": "g-u1", "footprint_id": "fp-u1",
                "pads": [{**pad, "net_id": None} for pad in payload["geometries"][0]["pads"]],
            },
            {
                **payload["geometries"][0], "geometry_id": "g-c1", "footprint_id": "fp-c1",
                "pads": [{**pad, "net_id": None} for pad in payload["geometries"][0]["pads"]],
            },
        ]
        payload["nets"] = []
        payload["functional_analysis"] = {
            "status": "derived",
            "source_sha256": SOURCE_SHA,
            "component_roles": [
                {"reference": "U1", "roles": [{"name": "controller_candidate", "status": "derived",
                    "members": ["U1"], "explanation": "high-pin-count central graph node"}]},
                {"reference": "C1", "roles": [{"name": "rail_support_capacitor_candidate", "status": "derived",
                    "members": ["C1", "U1"], "explanation": "supply/ground endpoint overlap"}]},
            ],
            "candidate_blocks": {"controller": ["U1"]},
        }
        payload["constraints"]["relations"] = [{
            "relation_id": "soft-near:C1:U1",
            "kind": "near",
            "components": ["symbol-c1", "symbol-u1"],
            "maximum_distance_mm": 6.0,
            "hard": False,
            "status": "derived",
            "evidence": {
                "status": "derived", "source_id": "fixture.kicad_sch",
                "locator": "shared schematic supply/return nets", "sha256": SOURCE_SHA,
            },
        }]

        with TemporaryDirectory() as directory:
            path = Path(directory) / "problem.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            problem, _ = read_problem(path)

        self.assertEqual(problem.relations[0].components, ("symbol-c1", "symbol-u1"))
        self.assertFalse(problem.relations[0].hard)
        self.assertEqual(problem.relations[0].status, "derived")

    def test_builder_derives_capacitor_to_controller_relation_from_shared_nets(self):
        from tools.placement_inputs import build_kicad_placement_input

        controller_pins = [
            {"number": "1", "pin_name": "IOVDD", "electrical_type": "power_in",
             "net_id": "net-vcc", "net_names": ["+3V3"], "no_connect": False},
            {"number": "2", "pin_name": "GND", "electrical_type": "power_in",
             "net_id": "net-gnd", "net_names": ["GND"], "no_connect": False},
        ] + [
            {"number": str(index), "pin_name": f"GPIO{index}", "electrical_type": "bidirectional",
             "net_id": None, "net_names": [], "no_connect": True}
            for index in range(3, 21)
        ]
        schematic = {
            "status": "observed", "source_id": "source.kicad_sch", "source_sha256": SOURCE_SHA,
            "components": [
                {"reference": "U1", "schematic_component_id": "symbol-u1",
                 "library_symbol_id": "MCU:Microcontrollers", "footprint": "MCU:QFN",
                 "pins": controller_pins},
                {"reference": "C1", "schematic_component_id": "symbol-c1",
                 "library_symbol_id": "Passive:Capacitors", "footprint": "Passive:C0603",
                 "pins": [
                     {"number": "1", "pin_name": "1", "electrical_type": "passive",
                      "net_id": "net-vcc", "net_names": ["+3V3"], "no_connect": False},
                     {"number": "2", "pin_name": "2", "electrical_type": "passive",
                      "net_id": "net-gnd", "net_names": ["GND"], "no_connect": False},
                 ]},
            ],
        }

        def footprint(reference, symbol_id, name, geometry_id, pad_rows):
            pads = []
            for number, net_id, x, y in pad_rows:
                pads.append({
                    "primitive_id": f"{reference}-pad-{number}", "number": number,
                    "type": "smd", "shape": "rect", "local_x_mm": x, "local_y_mm": y,
                    "width_mm": 0.5, "height_mm": 0.5, "local_rotation_degrees": 0,
                    "plated": True, "hole_diameter_mm": None,
                    "net_name": {"net-vcc": "+3V3", "net-gnd": "GND"}.get(net_id),
                    "layers": ["F.Cu"],
                })
            return {
                "reference": reference, "lib_id": name, "schematic_component_id": symbol_id,
                "geometry_id": geometry_id, "geometry_status": "observed",
                "courtyard_is_conservative": False,
                "courtyard_local_mm": [[-1, -1], [1, -1], [1, 1], [-1, 1]],
                "pads": pads, "source_id": "source.kicad_pcb", "source_sha256": SOURCE_SHA,
            }

        footprints = [
            footprint("U1", "symbol-u1", "MCU:QFN", "g-u1",
                      [(str(index), "net-vcc" if index == "1" else "net-gnd" if index == "2" else None,
                        0.2 * index, 0) for index in range(1, 21)]),
            footprint("C1", "symbol-c1", "Passive:C0603", "g-c1",
                      [("1", "net-vcc", -0.4, 0), ("2", "net-gnd", 0.4, 0)]),
        ]
        comparison = {"status": "pass", "physical_only_components": []}
        inventory = {"components": [
            {"reference": "U1", "source_footprint_uuid": "a" * 32,
             "resolved": {"footprint_found": True}},
            {"reference": "C1", "source_footprint_uuid": "b" * 32,
             "resolved": {"footprint_found": True}},
        ]}
        payload = build_kicad_placement_input(
            schematic, footprints,
            {"status": "observed", "source_id": "source.kicad_pcb",
             "source_sha256": SOURCE_SHA,
             "outline_local_mm": [[0, 0], [30, 0], [30, 20], [0, 20], [0, 0]]},
            comparison, inventory,
            project_id="source-project", project_sha256=SOURCE_SHA,
            comparison_receipt_path="source-comparison.json",
            comparison_receipt_sha256=RECEIPT_SHA,
            rule_source_id="source.kicad_pro", rule_source_sha256=RULE_SHA,
            min_hole_gap_mm=0.25, min_hole_copper_clearance_mm=0.25,
            edge_clearance_mm=0.3, unknown_hard_constraints=("USB pair rules unresolved",),
        )

        self.assertEqual(len(payload["constraints"]["relations"]), 1)
        relation = payload["constraints"]["relations"][0]
        self.assertEqual(set(relation["components"]), {"symbol-u1", "symbol-c1"})
        self.assertFalse(relation["hard"])
        self.assertEqual(relation["status"], "derived")
        self.assertEqual(relation["supporting_net_ids"], ["net-vcc"])
        self.assertEqual(relation["pad_groups"], [[[
            "symbol-c1", "C1-pad-1"
        ]], [[
            "symbol-u1", "U1-pad-1"
        ]]])
        self.assertIn("shared schematic supply net", relation["evidence"]["locator"])
        self.assertIsNone(payload["constraints"]["minimum_copper_edge_clearance_mm"])
        self.assertTrue(any(
            "Copper-to-board-edge clearance" in item
            for item in payload["constraints"]["unknown_hard_constraints"]
        ))

    def test_input_builder_rejects_failed_schematic_comparison(self):
        payload = challenge_inputs()
        with self.assertRaisesRegex(ValueError, "comparison must pass"):
            build_kicad_placement_input(
                {"status": "observed", "components": []},
                [],
                {"status": "observed"},
                {"status": "fail"},
                {"components": []},
                project_id="fixture-project",
                project_sha256=SOURCE_SHA,
                comparison_receipt_path="comparison.json",
                comparison_receipt_sha256=RECEIPT_SHA,
                rule_source_id="fixture.kicad_pro",
                rule_source_sha256=RULE_SHA,
                min_hole_gap_mm=None,
                min_hole_copper_clearance_mm=None,
                edge_clearance_mm=0,
                unknown_hard_constraints=(),
            )

    def test_native_device_and_footprint_crosswalk_binds_exact_identities(self):
        schematic = {
            "status": "observed",
            "source_id": "fixture.kicad_sch",
            "source_sha256": SOURCE_SHA,
            "components": [{
                "reference": "J1",
                "schematic_component_id": "symbol-j1",
                "footprint": "Test:Connector",
                "pins": [
                    {"number": "1", "net_id": "net-data", "net_names": ["USB_D+"],
                     "no_connect": False, "status": "connected"},
                    {"number": "2", "net_id": None, "net_names": [],
                     "no_connect": True, "status": "explicit_no_connect"},
                ],
            }],
        }
        footprints = [challenge_inputs_footprint()]
        crosswalk = {
            "status": "observed",
            "receipt_sha256": RECEIPT_SHA,
            "source_id": "native-schematic.netlist",
            "connectivity_comparison_status": "pass",
            "footprint_resolution_status": "observed",
            "components": [{
                "reference": "J1",
                "device_uuid": "device-j1",
                "footprint_uuid": "footprint-j1",
                "footprint_name": "Test:Connector",
                "device_library_status": "unresolved",
            }],
        }
        comparison = {"status": "pass", "physical_only_components": []}
        inventory = {"components": [{
            "reference": "J1", "source_footprint_uuid": "footprint-j1",
            "resolved": {"footprint_found": True},
        }]}
        payload = build_kicad_placement_input(
            schematic, footprints, {
                "status": "observed", "source_id": "fixture.kicad_pcb",
                "source_sha256": SOURCE_SHA,
                "outline_local_mm": [[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]],
            }, comparison, inventory, crosswalk,
            project_id="fixture-project", project_sha256=SOURCE_SHA,
            comparison_receipt_path="comparison.json", comparison_receipt_sha256=RECEIPT_SHA,
            rule_source_id="fixture.kicad_pro", rule_source_sha256=RULE_SHA,
            min_hole_gap_mm=0.25, min_hole_copper_clearance_mm=0.25,
            edge_clearance_mm=0.3, unknown_hard_constraints=("USB route constraints unknown",),
        )

        self.assertEqual(payload["components"][0]["device_id"], "device-j1")
        self.assertEqual(payload["components"][0]["device_library_status"], "unresolved")
        self.assertEqual(payload["components"][0]["footprint_id"], "footprint-j1")
        self.assertEqual(payload["components"][0]["library_binding_evidence"]["status"], "observed")
        self.assertEqual(payload["nets"][0]["criticality_status"], "derived")
        self.assertGreater(payload["nets"][0]["criticality"], 0)

    def test_native_identity_crosswalk_preserves_unresolved_device_library_status(self):
        crosswalk = build_native_library_identity_crosswalk(
            {"components": {
                "symbol-j1": {"props": {
                    "Designator": "J1", "Convert to PCB": "yes",
                    "Device": "device-j1", "Footprint": "footprint-j1",
                    "FootprintName": "Test:Connector",
                }},
            }},
            {"status": "pass", "comparison_sha256": "a" * 64},
            {"status": "observed", "resolved_pairs": [{
                "device_uuid": "device-j1", "footprint_uuid": "footprint-j1",
                "device_found": False, "footprint_found": True,
                "footprint_name": "Test:Connector",
            }]},
            source_id="native-sch.netlist",
            native_netlist_sha256=SOURCE_SHA,
            library_probe_sha256=RECEIPT_SHA,
        )

        self.assertEqual(crosswalk["component_count"], 1)
        self.assertEqual(crosswalk["device_library_resolved_count"], 0)
        self.assertEqual(crosswalk["footprint_library_resolved_count"], 1)
        self.assertEqual(crosswalk["components"][0]["device_library_status"], "unresolved")

    def test_native_identity_crosswalk_blocks_on_net_partition_differences(self):
        with self.assertRaisesRegex(ValueError, "connectivity comparison must pass"):
            build_native_library_identity_crosswalk(
                {"components": {}},
                {"status": "fail"},
                {"status": "observed", "resolved_pairs": []},
                source_id="native-sch.netlist",
                native_netlist_sha256=SOURCE_SHA,
                library_probe_sha256=RECEIPT_SHA,
            )


if __name__ == "__main__":
    unittest.main()
