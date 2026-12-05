"""Focused tests for authenticated RP2040 placement challenge provenance."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import tempfile
import unittest

from tools.board_mechanics import extract_rp2040_reference_mechanical_geometry
from tools.placement_inputs import add_source_fixed_mechanical_holes
from tools.placement_cli import read_problem
from tools.placement_engine import optimize_placement
from tools.placement_provenance import (
    COMPAT_ZIP_MEMBERS,
    COMPAT_ARCHIVE_PATH,
    CONNECTIVITY_RECEIPT_PATH,
    PlacementProvenanceError,
    SOURCE_PACKAGE_DIRECTORY,
    verify_rp2040_challenge_provenance,
)


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
INPUT_PATH = REPOSITORY_ROOT / "local" / "board-challenges" / "analysis" / (
    "rp2040-pad-angle-normalized-test-fixture-v1-20261204.input.json"
)
SOURCE_PACKAGE_FILES = (
    "LICENSE.txt",
    "RPI-RP2040-MINIMAL_R3-S1.kicad_pcb",
    "RPI-RP2040-MINIMAL_R3-S1.kicad_pro",
    "RPI-RP2040-MINIMAL_R3-S1.kicad_sch",
    "RPI-RP2040-MINIMAL_R3-S1.pdf",
    "RPI-RP2040-MINIMAL_R3-S1_BOM.xlsx",
)
SNAPSHOT_FILES = (
    "rp2040-minimal.zip",
    "rp2040-RPI-RP2040-MINIMAL_R3-S1.kicad_pcb",
    "rp2040-RPI-RP2040-MINIMAL_R3-S1.kicad_sch",
    "rp2040-RPI-RP2040-MINIMAL_R3-S1.kicad_pro",
    "rp2040-RPI-RP2040-MINIMAL_R3-S1_BOM.xlsx",
    "rp2040-LICENSE.txt",
    "rp2040-pro-compatible-kicad-archive-receipt.json",
    "amphenol-10103594-0001lf-datasheet-2026-11-28.pdf",
)


class PlacementProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="pcb-placement-provenance-test-")
        self.root = Path(self.temporary.name)
        self._copy_fixture()
        self.problem = self._problem_with_surface_keepouts()

    def tearDown(self):
        self.temporary.cleanup()

    def test_verifies_registered_sources_netlist_and_outer_surface_keepouts(self):
        result = verify_rp2040_challenge_provenance(self.problem, root=self.root)

        self.assertEqual(result["status"], "source_provenance_verified")
        self.assertEqual(result["input_schema_version"], "pcb-placement-problem/1.6.0")
        self.assertEqual(result["source_declaration_comparison"]["status"], "pass")
        self.assertEqual(result["source_declaration_comparison"]["schematic_components"], 37)
        self.assertEqual(result["source_declaration_comparison"]["physical_pad_instances"], 219)
        self.assertEqual(result["source_derived_facts"]["outline"], "matched")

        self.assertEqual(result["source_derived_facts"]["fixed_holes"], "matched")
        self.assertEqual(
            result["source_derived_facts"]["fixed_hole_component_pad_crosswalk"], "matched"
        )
        self.assertEqual(result["source_derived_facts"]["fixed_hole_component_poses"], "locked_to_source")
        self.assertEqual(result["source_derived_facts"]["mounting_hole_surface_keepouts"]["diameter_mm"], 6.0)
        self.assertEqual(result["source_derived_facts"]["mounting_hole_surface_keepouts"]["layers"], ["F.Cu", "B.Cu"])
        self.assertFalse(result["source_derived_facts"]["mounting_hole_surface_keepouts"]["placement_enabled"])
        self.assertFalse(result["source_derived_facts"]["mounting_hole_surface_keepouts"]["enforced_placement_clearance"])
        self.assertEqual(result["user_specific_eda_conditions"], "unknown")
        self.assertFalse(result["source_hard_rules_verified"])
        coverage = result["source_rule_coverage"]
        self.assertEqual(coverage["status"], "partial")
        self.assertEqual(coverage["board_rule_count"], 19)
        self.assertEqual(coverage["board_rules_modeled_in_placement"], 3)
        self.assertEqual(coverage["board_rules_observed_but_not_mapped"], 16)
        self.assertTrue(coverage["source_values_authenticated"])
        self.assertEqual(coverage["board_rules_phase_dispositioned"], 17)
        self.assertEqual(coverage["board_rules_phase_disposition_unresolved"], 2)
        self.assertEqual(len(coverage["board_rules"]), 19)
        self.assertTrue(all(
            row["source_locator"] == f"board.design_settings.rules.{row['name']}"
            and row["phase_disposition"]
            and row["placement_predicate_status"]
            and row["deferred_gate"]
            and row["rationale"]
            and row["semantic_status"] in {"reviewed", "unresolved"}
            and row["semantics_reference"]["source_id"] == "rules-kicad9-board-setup-constraints"
            for row in coverage["board_rules"]
        ))
        unresolved_names = {
            row["name"] for row in coverage["board_rules"]
            if row["semantic_status"] == "unresolved"
        }
        self.assertEqual(unresolved_names, {"min_groove_width", "solder_mask_to_copper_clearance"})
        self.assertEqual(coverage["board_rules_by_phase_disposition"]["placement_hard_predicate_with_route_drc_residual"], 3)
        self.assertEqual(coverage["net_class_count"], 2)
        self.assertEqual(coverage["netclass_pattern_count"], 52)
        self.assertEqual(coverage["usb_diff_netclass_pattern_count"], 2)
        self.assertEqual(coverage["netclass_clearance_floor"]["normalized_value_mm"], 0.15)
        self.assertEqual(coverage["target_applicability"], "unknown")
        self.assertEqual(
            result["compat_member_sha256"],
            COMPAT_ZIP_MEMBERS,
        )

    def test_source_verification_rejects_legacy_j1_custom_pad_angles(self):
        altered = json.loads(json.dumps(self.problem))
        geometries = {row["geometry_id"]: row for row in altered["geometries"]}
        j1 = next(row for row in altered["components"] if row["reference"] == "J1")
        for pad in geometries[j1["geometry_id"]]["pads"]:
            if pad.get("shape") == "custom" and pad.get("number") in {"7", "10"}:
                pad["local_rotation_degrees"] = 180.0

        with self.assertRaisesRegex(
            PlacementProvenanceError,
            "Normalized physical pad J1/7 field local_rotation_degrees differs from source",
        ):
            verify_rp2040_challenge_provenance(altered, root=self.root)

    def test_sourced_through_hole_rule_maps_only_when_normalized_and_never_signs_global_rules(self):
        legacy_result=verify_rp2040_challenge_provenance(self.problem,root=self.root)
        legacy_row=next(row for row in legacy_result["source_rule_coverage"]["board_rules"]
                        if row["name"]=="min_through_hole_diameter")
        self.assertEqual(legacy_row["coverage_status"],"source_value_observed_not_mapped_to_placement_predicate")
        self.assertFalse(legacy_result["source_hard_rules_verified"])

        mapped=json.loads(json.dumps(self.problem))
        mapped["constraints"]["minimum_through_hole_diameter_mm"]=0.25
        result=verify_rp2040_challenge_provenance(mapped,root=self.root)
        coverage=result["source_rule_coverage"]
        row=next(item for item in coverage["board_rules"] if item["name"]=="min_through_hole_diameter")
        self.assertEqual(row["coverage_status"],"modeled_source_value_matches")
        self.assertEqual(row["placement_input_field"],"minimum_through_hole_diameter_mm")
        self.assertEqual(coverage["board_rules_modeled_in_placement"],4)
        self.assertEqual(coverage["board_rules_observed_but_not_mapped"],15)
        self.assertFalse(result["source_hard_rules_verified"])

        mapped["constraints"]["minimum_through_hole_diameter_mm"]=0.2
        with self.assertRaisesRegex(PlacementProvenanceError,"minimum_through_hole_diameter_mm"):
            verify_rp2040_challenge_provenance(mapped,root=self.root)

    def test_rebuilt_input_parses_and_optimizer_preserves_source_hole_poses(self):
        rebuilt = json.loads(json.dumps(self.problem))
        rebuilt["optimizer"].update({
            "candidate_count": 1,
            "iterations_per_candidate": 4,
            "grid_step_mm": 1.0,
            "initial_grid_step_mm": 4.0,
            "edge_clearance_mm": 0.25,
        })
        input_path = self.root / "rebuilt-rp2040-placement-input.json"
        input_path.write_text(json.dumps(rebuilt), encoding="utf-8")

        problem, config = read_problem(input_path)
        problem.validate(exploratory=config.exploratory_only)
        result = optimize_placement(problem, config)

        self.assertEqual(result["candidate_count"], 1)
        candidate = result["candidates"][0]
        component_by_reference = {component.reference: component for component in problem.components}
        holes_by_id = {hole.hole_id: hole for hole in problem.fixed_mechanical_holes}
        for index in range(1, 5):
            reference = f"MH{index}"
            component = component_by_reference[reference]
            pose = candidate["poses"][component.component_id]
            hole = holes_by_id[f"mounting-hole-{index}"]
            self.assertEqual((pose["x_mm"], pose["y_mm"]), (
                hole.center.x_mm, hole.center.y_mm,
            ))
            self.assertEqual(pose["rotation"], 0)
            self.assertEqual(pose["side"], "top")

    def test_rejects_changed_source_manifest_identity(self):
        manifest_path = self.root / "research" / "cases" / "sources.json"
        rows = json.loads(manifest_path.read_text(encoding="utf-8"))
        row = next(item for item in rows if item["id"] == "case-rp2040-pcb")
        row["sha256"] = "0" * 64
        manifest_path.write_text(json.dumps(rows), encoding="utf-8")

        with self.assertRaisesRegex(PlacementProvenanceError, "identity changed"):
            verify_rp2040_challenge_provenance(self.problem, root=self.root)

    def test_rejects_changed_source_snapshot_bytes(self):
        source = self.root / "research" / "cases" / "snapshots" / "rp2040-LICENSE.txt"
        source.write_bytes(source.read_bytes() + b"tampered")

        with self.assertRaisesRegex(PlacementProvenanceError, "snapshot hash differs"):
            verify_rp2040_challenge_provenance(self.problem, root=self.root)

    def test_rejects_modified_pro_compatible_zip_member_bytes(self):
        archive = self.root / COMPAT_ARCHIVE_PATH
        data = bytearray(archive.read_bytes())
        data[-20] ^= 1
        archive.write_bytes(data)

        with self.assertRaisesRegex(PlacementProvenanceError, "pinned receipt hash"):
            verify_rp2040_challenge_provenance(self.problem, root=self.root)

    def test_rejects_outline_hole_and_keepout_mismatches(self):
        cases = (
            ("outline", lambda p: p["board_outline_mm"][0].__setitem__(0, -1)),
            ("hole center", lambda p: p["constraints"]["fixed_mechanical_holes"][0]["center_mm"].__setitem__(0, 0)),
            ("hole keepout diameter", lambda p: p["constraints"]["fixed_mechanical_holes"][0].__setitem__("surface_copper_keepout_diameter_mm", 5.9)),
            ("hole keepout layer", lambda p: p["constraints"]["fixed_mechanical_holes"][0]["surface_copper_keepout_layers"].pop()),
            ("hole keepout scope", lambda p: p["constraints"]["fixed_mechanical_holes"][0]["surface_copper_keepout_disallow"].remove("vias")),
            ("hole keepout placement flag", lambda p: p["constraints"]["fixed_mechanical_holes"][0].__setitem__("surface_copper_keepout_placement_enabled", True)),
        )
        for label, mutate in cases:
            with self.subTest(label=label):
                altered = json.loads(json.dumps(self.problem))
                mutate(altered)
                with self.assertRaises(PlacementProvenanceError):
                    verify_rp2040_challenge_provenance(altered, root=self.root)

    def test_rejects_changed_kicad_rules_or_claimed_global_signoff(self):
        altered_rule = json.loads(json.dumps(self.problem))
        altered_rule["constraints"]["minimum_hole_gap_mm"] = 0.3
        with self.assertRaisesRegex(PlacementProvenanceError, "minimum_hole_gap_mm"):
            verify_rp2040_challenge_provenance(altered_rule, root=self.root)

        altered_pair = json.loads(json.dumps(self.problem))
        altered_pair["constraints"]["differential_pairs"][0]["trace_width_mm"] = 0.9
        with self.assertRaisesRegex(PlacementProvenanceError, "USB pair width/gap"):
            verify_rp2040_challenge_provenance(altered_pair, root=self.root)

        altered_edge = json.loads(json.dumps(self.problem))
        altered_edge["constraints"]["edge_anchors"][0]["max_distance_mm"] = 0.1
        with self.assertRaisesRegex(PlacementProvenanceError, "PCB-END anchor"):
            verify_rp2040_challenge_provenance(altered_edge, root=self.root)

        falsely_signed = json.loads(json.dumps(self.problem))
        falsely_signed["hard_rules"]["verified"] = True
        with self.assertRaisesRegex(PlacementProvenanceError, "over-claimed"):
            verify_rp2040_challenge_provenance(falsely_signed, root=self.root)

    def test_rejects_changed_schematic_to_physical_pad_endpoints(self):
        altered = json.loads(json.dumps(self.problem))
        altered["nets"][0]["endpoints"].pop()

        with self.assertRaisesRegex(PlacementProvenanceError, "net endpoints differ"):
            verify_rp2040_challenge_provenance(altered, root=self.root)

    def test_rejects_legacy_input_with_movable_source_mounting_holes(self):
        legacy = self._legacy_problem_with_surface_keepouts()
        with self.assertRaisesRegex(PlacementProvenanceError, "not locked to its observed source pose"):
            verify_rp2040_challenge_provenance(legacy, root=self.root)

    def test_rejects_forged_or_mutable_mounting_hole_crosswalk(self):
        cases = (
            ("component binding", lambda p: p["constraints"]["fixed_mechanical_holes"][0].__setitem__("component_id", "wrong-component")),
            ("pad binding", lambda p: p["constraints"]["fixed_mechanical_holes"][0].__setitem__("pad_primitive_id", "wrong-pad")),
            ("duplicate binding", lambda p: p["constraints"]["fixed_mechanical_holes"][1].__setitem__("component_id", p["constraints"]["fixed_mechanical_holes"][0]["component_id"])),
            ("movable component", lambda p: next(row for row in p["components"] if row["reference"] == "MH1").__setitem__("locked", False)),
            ("wrong fixed center", lambda p: next(row for row in p["components"] if row["reference"] == "MH1")["fixed_pose"].__setitem__("x_mm", 0.0)),
            ("wrong fixed rotation", lambda p: next(row for row in p["components"] if row["reference"] == "MH1")["fixed_pose"].__setitem__("rotation", 90)),
            ("wrong fixed side", lambda p: next(row for row in p["components"] if row["reference"] == "MH1")["fixed_pose"].__setitem__("side", "bottom")),
            ("wrong source rotation", lambda p: p["constraints"]["fixed_mechanical_holes"][0].__setitem__("source_rotation_degrees", 90)),
            ("wrong source layer", lambda p: p["constraints"]["fixed_mechanical_holes"][0].__setitem__("source_layer", "B.Cu")),
        )
        for label, mutate in cases:
            with self.subTest(label=label):
                altered = json.loads(json.dumps(self.problem))
                mutate(altered)
                with self.assertRaises(PlacementProvenanceError):
                    verify_rp2040_challenge_provenance(altered, root=self.root)

    def _problem_with_surface_keepouts(self):
        problem = json.loads(INPUT_PATH.read_text(encoding="utf-8"))
        problem["schema_version"] = "pcb-placement-problem/1.6.0"
        board_path = self.root / SOURCE_PACKAGE_DIRECTORY / "RPI-RP2040-MINIMAL_R3-S1.kicad_pcb"
        problem["constraints"]["fixed_mechanical_holes"] = []
        return add_source_fixed_mechanical_holes(problem, board_path)

    def _legacy_problem_with_surface_keepouts(self):
        problem = json.loads(INPUT_PATH.read_text(encoding="utf-8"))
        problem["schema_version"] = "pcb-placement-problem/1.6.0"
        board_path = self.root / SOURCE_PACKAGE_DIRECTORY / "RPI-RP2040-MINIMAL_R3-S1.kicad_pcb"
        source_geometry = extract_rp2040_reference_mechanical_geometry(board_path)
        for target, source in zip(problem["constraints"]["fixed_mechanical_holes"], source_geometry["mounting_holes"]):
            target["surface_copper_keepout_diameter_mm"] = source["surface_copper_keepout_diameter_mm"]
            target["surface_copper_keepout_layers"] = source["surface_copper_keepout_layers"]
            target["surface_copper_keepout_disallow"] = source["surface_copper_keepout_disallow"]
            target["surface_copper_keepout_placement_enabled"] = source["surface_copper_keepout_placement_enabled"]
            target["evidence"]["locator"] = f"RP2040 source {source['mechanical_feature_id'].replace('mounting-hole-', 'MH')} NPTH and outer-copper keepout"
        problem["constraints"]["unknown_hard_constraints"].append(
            "The source two-layer design does not establish mounting-hole copper keepouts on internal layers of the four-layer target."
        )
        return problem

    def _copy_fixture(self):
        source_root = REPOSITORY_ROOT
        paths = [
            "research/cases/sources.json",
            *(f"research/cases/snapshots/{name}" for name in SNAPSHOT_FILES),
            COMPAT_ARCHIVE_PATH,
            CONNECTIVITY_RECEIPT_PATH,
        ]
        paths.extend(f"{SOURCE_PACKAGE_DIRECTORY}/{name}" for name in SOURCE_PACKAGE_FILES)
        for relative in paths:
            source = source_root / relative
            target = self.root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)


if __name__ == "__main__":
    unittest.main()
