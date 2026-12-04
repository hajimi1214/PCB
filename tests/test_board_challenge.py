"""Tests for vendor-neutral KiCad challenge input extraction."""
from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tools.board_challenge import (
    _normalized_kicad_pad_rotation,
    compare_kicad_schematic_to_board,
    compare_kicad_schematic_to_native_netlist,
    extract_kicad_footprint_geometry,
    extract_kicad_schematic_connectivity,
)


SCHEMATIC = """
(kicad_sch
  (lib_symbols
    (symbol "Test:Conn"
      (symbol "Conn_0_1")
      (symbol "Conn_1_1"
        (pin passive line (at -2 0 0) (length 1)
          (name "A") (number "1"))
        (pin passive line (at 2 0 180) (length 1)
          (name "B") (number "2")))))
  (wire (pts (xy 12 10) (xy 14 10)))
  (wire (pts (xy 8 10) (xy 6 10)))
  (wire (pts (xy 22 10) (xy 24 10)))
  (wire (pts (xy 30 12) (xy 32 12)))
  (wire (pts (xy 30 8) (xy 32 8)))
  (label "VBUS" (at 14 10 0))
  (label "GND" (at 6 10 0))
  (label "DATA" (at 24 10 0))
  (label "ROTATED1" (at 32 12 0))
  (label "ROTATED2" (at 32 8 0))
  (no_connect (at 18 10))
  (symbol "Test:Conn"
    (lib_id "Test:Conn")
    (at 10 10 0)
    (mirror y)
    (unit 1)
    (property "Reference" "J1")
    (property "Value" "connector")
    (property "Footprint" "Test:Conn_FP")
    (pin "1" (uuid "j1-pin1"))
    (pin "2" (uuid "j1-pin2"))
    (uuid "j1-symbol"))
  (symbol "Test:Conn"
    (lib_id "Test:Conn")
    (at 20 10 0)
    (unit 1)
    (property "Reference" "J2")
    (property "Value" "connector")
    (property "Footprint" "Test:Conn_FP")
    (pin "1" (uuid "j2-pin1"))
    (pin "2" (uuid "j2-pin2"))
    (uuid "j2-symbol"))
  (symbol "Test:Conn"
    (lib_id "Test:Conn")
    (at 30 10 270)
    (mirror x)
    (unit 1)
    (property "Reference" "J3")
    (property "Value" "connector")
    (property "Footprint" "Test:Conn_FP")
    (pin "1" (uuid "j3-pin1"))
    (pin "2" (uuid "j3-pin2"))
    (uuid "j3-symbol")))
"""


def board_footprints():
    return [
        {
            "reference": "J1",
            "schematic_component_id": "j1-symbol",
            "lib_id": "Test:Conn_FP",
            "pads": [
                {"primitive_id": "j1-pad1", "number": "1", "net_name": "VBUS", "type": "smd"},
                {"primitive_id": "j1-pad2", "number": "2", "net_name": "GND", "type": "smd"},
            ],
        },
        {
            "reference": "J2",
            "schematic_component_id": "j2-symbol",
            "lib_id": "Test:Conn_FP",
            "pads": [
                {"primitive_id": "j2-pad1", "number": "1", "net_name": None, "type": "smd"},
                {"primitive_id": "j2-pad2", "number": "2", "net_name": "DATA", "type": "smd"},
            ],
        },
        {
            "reference": "J3",
            "schematic_component_id": "j3-symbol",
            "lib_id": "Test:Conn_FP",
            "pads": [
                {"primitive_id": "j3-pad1", "number": "1", "net_name": "ROTATED1", "type": "smd"},
                {"primitive_id": "j3-pad2", "number": "2", "net_name": "ROTATED2", "type": "smd"},
            ],
        },
    ]


def native_netlist_from_schematic(schematic):
    components = {}
    for component in schematic["components"]:
        pin_info = {}
        for pin in component["pins"]:
            net_name = pin["net_names"][0] if pin["net_names"] else pin["net_id"]
            pin_info[pin["number"]] = {"number": pin["number"], "net": net_name}
        components[component["reference"]] = {
            "props": {"Designator": component["reference"]},
            "pinInfoMap": pin_info,
        }
    return {"projectId": "fixture-project", "components": components}


class BoardChallengeTests(unittest.TestCase):
    def test_closed_courtyard_fp_lines_form_a_pose_free_polygon(self):
        board = '''
        (kicad_pcb
          (footprint "Test:Connector" (at 91 82 180) (layer "F.Cu")
            (property "Reference" "J1")
            (fp_line (start 2 1) (end 2 -1) (layer "F.CrtYd"))
            (fp_line (start -2 -1) (end -2 1) (layer "F.CrtYd"))
            (fp_line (start 2 1) (end -2 1) (layer "F.CrtYd"))
            (fp_line (start -2 -1) (end 2 -1) (layer "F.CrtYd"))
            (pad "1" smd rect (at 0 0) (size 1 1)
              (layers "F.Cu" "F.Mask") (uuid "line-pad"))))
        '''
        with TemporaryDirectory() as directory:
            path = Path(directory) / "line-courtyard.kicad_pcb"
            path.write_text(board, encoding="utf-8")

            footprint = extract_kicad_footprint_geometry(path)[0]

        self.assertEqual(footprint["geometry_status"], "observed")
        self.assertTrue(footprint["courtyard_is_conservative"])
        self.assertCountEqual(
            [tuple(point) for point in footprint["courtyard_local_mm"]],
            [(-2.0, -1.0), (2.0, -1.0), (2.0, 1.0), (-2.0, 1.0)],
        )
        self.assertNotIn("x_mm", footprint)
        self.assertNotIn("pose", footprint)
        self.assertEqual(footprint["side"], "top")

    def test_closed_courtyard_fp_arc_uses_conservative_sampling(self):
        board = '''
        (kicad_pcb
          (footprint "Test:Connector" (at 91 82 180) (layer "F.Cu")
            (property "Reference" "J1")
            (fp_arc (start 1 0) (mid 0 1) (end -1 0) (layer "F.CrtYd"))
            (fp_line (start -1 0) (end -1 -1) (layer "F.CrtYd"))
            (fp_line (start -1 -1) (end 1 -1) (layer "F.CrtYd"))
            (fp_line (start 1 -1) (end 1 0) (layer "F.CrtYd"))
            (pad "1" smd rect (at 0 0) (size 1 1)
              (layers "F.Cu" "F.Mask") (uuid "arc-pad"))))
        '''
        with TemporaryDirectory() as directory:
            path = Path(directory) / "arc-courtyard.kicad_pcb"
            path.write_text(board, encoding="utf-8")

            footprint = extract_kicad_footprint_geometry(path)[0]

        self.assertEqual(footprint["geometry_status"], "observed")
        self.assertTrue(footprint["courtyard_is_conservative"])
        self.assertGreater(len(footprint["courtyard_local_mm"]), 4)
        self.assertGreater(max(point[1] for point in footprint["courtyard_local_mm"]), 1.0)
        self.assertEqual(footprint["pads"][0]["local_rotation_degrees"], 180)

    def test_pad_angle_is_normalized_independent_of_placement_and_respects_board_side(self):
        def parse(side, footprint_angle, local_angle, reference):
            if side == "top":
                board_angle = footprint_angle + local_angle
                layer = "F.Cu"
            else:
                board_angle = footprint_angle - local_angle
                layer = "B.Cu"
            board = f"""
            (kicad_pcb
              (footprint "Test:Asymmetric" (at 90 80 {footprint_angle}) (layer "{layer}")
                (property "Reference" "{reference}")
                (fp_rect (start -5 -5) (end 5 5) (layer "F.CrtYd"))
                (pad "7" smd custom
                  (at -2.725 -1.4 {board_angle})
                  (size 1.3 1.3)
                  (layers "F.Cu" "F.Mask")
                  (primitives
                    (gr_poly
                      (pts (xy 0.65 -0.65) (xy 0.65 2.1) (xy 0.25 2.1)
                           (xy 0.25 2.5) (xy -0.25 2.5) (xy -0.25 2.1)
                           (xy -0.65 2.1) (xy -0.65 0.05) (xy -1.175 0.05)
                           (xy -1.175 -0.65))
                      (width 0)
                      (fill yes))
                    (gr_circle (center 0.25 2.1) (end -0.15 2.1) (width 0) (fill yes)))
                  (uuid "{reference}-custom-pad"))))
            """
            with TemporaryDirectory() as directory:
                path = Path(directory) / f"{reference}.kicad_pcb"
                path.write_text(board, encoding="utf-8")
                return extract_kicad_footprint_geometry(path)[0]

        for side in ("top", "bottom"):
            unrotated = parse(side, 0, 31, f"{side}-zero")
            rotated = parse(side, 90, 31, f"{side}-ninety")
            self.assertEqual(unrotated["side"], side)
            self.assertEqual(rotated["side"], side)
            first_pad = unrotated["pads"][0]
            second_pad = rotated["pads"][0]
            self.assertEqual(first_pad["shape"], "custom")
            self.assertEqual(first_pad["local_rotation_degrees"], 31)
            self.assertEqual(second_pad["local_rotation_degrees"], 31)
            self.assertEqual(
                first_pad["custom_copper_polygons_local_mm"],
                second_pad["custom_copper_polygons_local_mm"],
            )

        self.assertEqual(_normalized_kicad_pad_rotation(31, 0, "top"), 31)
        self.assertEqual(_normalized_kicad_pad_rotation(329, 0, "bottom"), 31)
        self.assertIsNone(_normalized_kicad_pad_rotation(31, 0, None))

    def test_missing_footprint_side_leaves_pad_rotation_unknown(self):
        board = """
        (kicad_pcb
          (footprint "Test:Asymmetric" (at 0 0 90)
            (property "Reference" "J1")
            (fp_rect (start -2 -1) (end 2 1) (layer "F.CrtYd"))
            (pad "7" smd custom (at 0 0 27) (size 1 1)
              (layers "F.Cu" "F.Mask")
              (primitives
                (gr_poly (pts (xy -1 -1) (xy 1 -1) (xy 0 1)) (width 0) (fill yes)))
              (uuid "unknown-face-pad"))))
        """
        with TemporaryDirectory() as directory:
            path = Path(directory) / "unknown-face.kicad_pcb"
            path.write_text(board, encoding="utf-8")
            footprint = extract_kicad_footprint_geometry(path)[0]

        self.assertEqual(footprint["geometry_status"], "unknown")
        self.assertIsNone(footprint["side"])
        self.assertIsNone(footprint["pads"][0]["local_rotation_degrees"])

    def test_open_courtyard_fp_line_loop_remains_unknown(self):
        board = '''
        (kicad_pcb
          (footprint "Test:Connector" (at 0 0 0) (layer "F.Cu")
            (property "Reference" "J1")
            (fp_line (start -2 -1) (end 2 -1) (layer "F.CrtYd"))
            (fp_line (start 2 -1) (end 2 1) (layer "F.CrtYd"))
            (fp_line (start 2 1) (end -2 1) (layer "F.CrtYd"))
            (pad "1" smd rect (at 0 0) (size 1 1)
              (layers "F.Cu" "F.Mask") (uuid "open-pad"))))
        '''
        with TemporaryDirectory() as directory:
            path = Path(directory) / "open-courtyard.kicad_pcb"
            path.write_text(board, encoding="utf-8")

            footprint = extract_kicad_footprint_geometry(path)[0]

        self.assertEqual(footprint["geometry_status"], "unknown")
        self.assertIn("closed loops", footprint["geometry_reason"])
        self.assertEqual(len(footprint["pads"]), 1)

    def test_explicit_pcb_edge_datum_is_footprint_local_and_pose_free(self):
        board = '''
        (kicad_pcb
          (footprint "Test:Connector" (at 99 88 180) (layer "F.Cu")
            (property "Reference" "J1")
            (fp_text user "PCB Edge" (at 0 1.675 180)
              (layer "Cmts.User") (effects (font (size 1 1))))
            (fp_line (start -3.5 1.7) (end 3.5 1.7)
              (stroke (width 0.1) (type default)) (layer "Cmts.User"))
            (fp_rect (start -4 -3) (end 4 3) (layer "F.CrtYd"))
            (pad "1" smd rect (at 0 0) (size 1 1)
              (layers "F.Cu" "F.Mask") (uuid "pad-1"))))
        '''
        with TemporaryDirectory() as directory:
            path = Path(directory) / "edge-datum.kicad_pcb"
            path.write_text(board, encoding="utf-8")

            footprint = extract_kicad_footprint_geometry(path)[0]

        datum, = footprint["board_edge_datums"]
        self.assertEqual(datum["name"], "PCB Edge")
        self.assertEqual(datum["status"], "observed")
        self.assertEqual(datum["local_segment_mm"], [[-3.5, 1.7], [3.5, 1.7]])
        self.assertEqual(datum["evidence"]["sha256"], footprint["source_sha256"])
        self.assertNotIn("x_mm", footprint)
        self.assertNotIn("pose", footprint)

    def test_ambiguous_pcb_edge_datum_remains_unknown(self):
        board = '''
        (kicad_pcb
          (footprint "Test:Connector" (at 0 0 0) (layer "F.Cu")
            (property "Reference" "J1")
            (fp_text user "PCB Edge" (at 0 1 0)
              (layer "Cmts.User") (effects (font (size 1 1))))
            (fp_line (start -3 1) (end 3 1)
              (stroke (width 0.1) (type default)) (layer "Cmts.User"))
            (fp_line (start -2 1) (end 2 1)
              (stroke (width 0.1) (type default)) (layer "Cmts.User"))
            (fp_rect (start -4 -3) (end 4 3) (layer "F.CrtYd"))
            (pad "1" smd rect (at 0 0) (size 1 1)
              (layers "F.Cu" "F.Mask") (uuid "pad-1"))))
        '''
        with TemporaryDirectory() as directory:
            path = Path(directory) / "ambiguous-edge-datum.kicad_pcb"
            path.write_text(board, encoding="utf-8")

            footprint = extract_kicad_footprint_geometry(path)[0]

        datum, = footprint["board_edge_datums"]
        self.assertEqual(datum["status"], "unknown")
        self.assertIsNone(datum["local_segment_mm"])

    def test_schematic_parser_preserves_explicit_placement_notes_with_source_identity(self):
        schematic_text = '''
        (kicad_sch
          (uuid "page-uuid")
          (text "Make sure C8 is close to pin 45 of RP2040"
            (at 10 20 0)
            (uuid "placement-note-uuid")))
        '''
        with TemporaryDirectory() as directory:
            path = Path(directory) / "placement-note.kicad_sch"
            path.write_text(schematic_text, encoding="utf-8")

            schematic = extract_kicad_schematic_connectivity(path)

        self.assertEqual(len(schematic["placement_notes"]), 1)
        note = schematic["placement_notes"][0]
        self.assertEqual(note["note_id"], "placement-note-uuid")
        self.assertEqual(note["text"], "Make sure C8 is close to pin 45 of RP2040")
        self.assertEqual(note["source_sha256"], schematic["source_sha256"])

    @staticmethod
    def _hierarchical_page(reference, component_uuid, alias, pin_label_kind="global_label"):
        return f'''
        (kicad_sch
          (uuid "page-{reference}")
          (lib_symbols
            (symbol "Test:Conn"
              (symbol "Conn_0_1")
              (symbol "Conn_1_1"
                (pin passive line (at -2 0 0) (name "A") (number "1"))
                (pin passive line (at 2 0 180) (name "B") (number "2"))))
            (symbol "power:PWR_FLAG" (power)
              (symbol "PWR_FLAG_0_1")
              (symbol "PWR_FLAG_1_1"
                (pin power_out line (at 0 0 0) (name "pwr") (number "1")))))
          ({pin_label_kind} "SHARED" (shape input) (at 8 10 0))
          (label "SAME_LOCAL" (at 12 10 0))
          (global_label "{alias}" (shape input) (at 12 10 0))
          (symbol "Test:Conn"
            (lib_id "Test:Conn") (at 10 10 0) (unit 1)
            (property "Reference" "{reference}")
            (property "Value" "connector")
            (property "Footprint" "Test:Conn_FP")
            (pin "1" (uuid "{component_uuid}-pin1"))
            (pin "2" (uuid "{component_uuid}-pin2"))
            (uuid "{component_uuid}"))
          (symbol "power:PWR_FLAG"
            (lib_id "power:PWR_FLAG") (at 12 10 0) (unit 1)
            (property "Reference" "#FLG{reference}")
            (property "Value" "PWR_FLAG")
            (pin "1" (uuid "{component_uuid}-flag"))
            (uuid "{component_uuid}-flag-symbol")))
        '''

    def test_project_parser_merges_global_nets_but_keeps_local_labels_and_power_flags_scoped(self):
        with TemporaryDirectory() as directory:
            project = Path(directory)
            (project / "main.kicad_sch").write_text(
                '''
                (kicad_sch
                  (uuid "main-page")
                  (sheet
                    (uuid "sheet-a")
                    (property "Sheet name" "A")
                    (property "Sheet file" "a.kicad_sch"))
                  (sheet
                    (uuid "sheet-b")
                    (property "Sheet name" "B")
                    (property "Sheet file" "b.kicad_sch")))
                ''',
                encoding="utf-8",
            )
            (project / "a.kicad_sch").write_text(
                self._hierarchical_page("J1", "component-a", "ALIAS_A"),
                encoding="utf-8",
            )
            (project / "b.kicad_sch").write_text(
                self._hierarchical_page("J2", "component-b", "ALIAS_B"),
                encoding="utf-8",
            )

            schematic = extract_kicad_schematic_connectivity(project / "main.kicad_sch")

        self.assertEqual(schematic["status"], "observed")
        self.assertEqual(len(schematic["source_pages"]), 3)
        self.assertEqual(schematic["component_count"], 2)
        components = {item["reference"]: item for item in schematic["components"]}
        j1_pins = {pin["number"]: pin for pin in components["J1"]["pins"]}
        j2_pins = {pin["number"]: pin for pin in components["J2"]["pins"]}
        self.assertEqual(j1_pins["1"]["net_id"], j2_pins["1"]["net_id"])
        self.assertNotEqual(j1_pins["2"]["net_id"], j2_pins["2"]["net_id"])
        self.assertEqual(j1_pins["2"]["net_names"], ["A/SAME_LOCAL", "ALIAS_A", "SAME_LOCAL"])
        self.assertEqual(j2_pins["2"]["net_names"], ["ALIAS_B", "B/SAME_LOCAL", "SAME_LOCAL"])
        self.assertTrue(all("points" not in group for group in schematic["net_groups"]))

    def test_project_parser_connects_parent_sheet_pins_to_child_hierarchical_labels(self):
        with TemporaryDirectory() as directory:
            project = Path(directory)
            (project / "main.kicad_sch").write_text(
                '''
                (kicad_sch
                  (uuid "main-page")
                  (global_label "UPSTREAM" (shape input) (at 20 10 0))
                  (sheet
                    (uuid "sheet-a")
                    (property "Sheet name" "A")
                    (property "Sheet file" "a.kicad_sch")
                    (pin "SHARED" input (at 20 10 0)))
                )
                ''',
                encoding="utf-8",
            )
            (project / "a.kicad_sch").write_text(
                self._hierarchical_page(
                    "J1", "component-a", "LOCAL_ALIAS", "hierarchical_label"
                ),
                encoding="utf-8",
            )

            schematic = extract_kicad_schematic_connectivity(project / "main.kicad_sch")

        self.assertEqual(schematic["status"], "observed")
        pin = next(
            pin
            for component in schematic["components"]
            if component["reference"] == "J1"
            for pin in component["pins"]
            if pin["number"] == "1"
        )
        self.assertEqual(pin["net_names"], ["SHARED", "UPSTREAM"])
        self.assertIsNotNone(pin["net_id"])

    def test_project_parser_rejects_sheet_paths_outside_the_project_directory(self):
        with TemporaryDirectory() as directory:
            project = Path(directory) / "project"
            project.mkdir()
            (project / "main.kicad_sch").write_text(
                '''
                (kicad_sch
                  (uuid "main-page")
                  (sheet
                    (uuid "outside-sheet")
                    (property "Sheet name" "Outside")
                    (property "Sheet file" "../outside.kicad_sch")))
                ''',
                encoding="utf-8",
            )

            schematic = extract_kicad_schematic_connectivity(project / "main.kicad_sch")

        self.assertEqual(schematic["status"], "incomplete")
        self.assertTrue(any("escapes the project directory" in item for item in schematic["diagnostics"]))

    def test_unconnected_on_board_pins_without_no_connect_markers_make_graph_incomplete(self):
        schematic_text = '''
        (kicad_sch
          (lib_symbols
            (symbol "Test:Conn"
              (symbol "Conn_0_1")
              (symbol "Conn_1_1"
                (pin passive line (at -2 0 0) (name "A") (number "1"))
                (pin passive line (at 2 0 180) (name "B") (number "2")))))
          (symbol "Test:Conn"
            (lib_id "Test:Conn") (at 10 10 0) (unit 1)
            (property "Reference" "J9")
            (property "Value" "connector")
            (property "Footprint" "Test:Conn_FP")
            (pin "1" (uuid "j9-pin1"))
            (pin "2" (uuid "j9-pin2"))
            (uuid "j9-symbol")))
        '''
        with TemporaryDirectory() as directory:
            path = Path(directory) / "unconnected.kicad_sch"
            path.write_text(schematic_text, encoding="utf-8")

            schematic = extract_kicad_schematic_connectivity(path)

        self.assertEqual(schematic["status"], "incomplete")
        self.assertTrue(all(
            pin["status"] == "unresolved_unconnected"
            for pin in schematic["components"][0]["pins"]
        ))
        self.assertTrue(any("lack a Net and an explicit No-Connect" in item for item in schematic["diagnostics"]))

    def test_footprint_pad_nets_and_instance_path_survive_missing_courtyard_geometry(self):
        board = '''
        (kicad_pcb
          (footprint "Test:Conn" (at 0 0 0) (layer "F.Cu")
            (property "Reference" "J1")
            (path "/sheet-uuid/component-uuid")
            (pad "1" smd circle (at 0 0) (size 1 1) (layers "F.Cu" "F.Mask")
              (net 42 "GND") (tstamp "pad-uuid"))
            (tstamp "footprint-uuid")))
        '''
        with TemporaryDirectory() as directory:
            path = Path(directory) / "no-courtyard.kicad_pcb"
            path.write_text(board, encoding="utf-8")

            footprint = extract_kicad_footprint_geometry(path)[0]

        self.assertEqual(footprint["geometry_status"], "unknown")
        self.assertEqual(footprint["schematic_component_id"], "component-uuid")
        self.assertEqual(footprint["schematic_sheet_instance_id"], "sheet-uuid")
        self.assertEqual(footprint["footprint_instance_id"], "footprint-uuid")
        self.assertEqual(len(footprint["pads"]), 1)
        self.assertEqual(footprint["pads"][0]["net_code"], 42)
        self.assertEqual(footprint["pads"][0]["net_name"], "GND")

    def test_comparison_excludes_explicitly_off_board_schematic_symbols(self):
        with TemporaryDirectory() as directory:
            schematic_path = Path(directory) / "fixture.kicad_sch"
            schematic_path.write_text(SCHEMATIC, encoding="utf-8")
            schematic = extract_kicad_schematic_connectivity(schematic_path)

        schematic["components"] = [
            {**component, "on_board": component["reference"] != "J2"}
            for component in schematic["components"]
        ]
        footprints = [item for item in board_footprints() if item["reference"] != "J2"]
        result = compare_kicad_schematic_to_board(schematic, footprints)

        self.assertEqual(result["missing_components"], [])
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["counts"]["schematic_components_explicitly_off_board"], 1)

    def test_custom_pad_copper_envelope_uses_primitive_extents_not_anchor_size(self):
        board = """
        (kicad_pcb
          (footprint "Test:Connector" (at 0 0 180) (layer "F.Cu")
            (property "Reference" "J1")
            (fp_rect (start -5 -5) (end 5 5) (layer "F.CrtYd"))
            (pad "7" smd custom
              (at -2.725 -1.4 180)
              (size 1.3 1.3)
              (layers "F.Cu" "F.Mask")
              (primitives
                (gr_poly
                  (pts (xy 0.65 -0.65) (xy 0.65 2.1) (xy 0.25 2.1)
                       (xy 0.25 2.5) (xy -0.25 2.5) (xy -0.25 2.1)
                       (xy -0.65 2.1) (xy -0.65 0.05) (xy -1.175 0.05)
                       (xy -1.175 -0.65))
                  (width 0)
                  (fill yes))
                (gr_circle (center 0.25 2.1) (end -0.15 2.1) (width 0) (fill yes))
                (gr_circle (center -0.25 2.1) (end -0.65 2.1) (width 0) (fill yes)))
              (uuid "custom-pad"))))
        """
        with TemporaryDirectory() as directory:
            path = Path(directory) / "custom.kicad_pcb"
            path.write_text(board, encoding="utf-8")

            geometry = extract_kicad_footprint_geometry(path)[0]

        pad = geometry["pads"][0]
        self.assertEqual(pad["shape"], "custom")
        self.assertTrue(pad["geometry_is_conservative"])
        self.assertEqual(len(pad["custom_copper_polygons_local_mm"]), 3)
        self.assertAlmostEqual(pad["width_mm"], 2.35)
        self.assertAlmostEqual(pad["height_mm"], 5.0069, places=4)
        self.assertAlmostEqual(pad["local_x_mm"], -2.725)
        self.assertAlmostEqual(pad["local_y_mm"], -1.4)
        self.assertEqual(pad["local_rotation_degrees"], 0)

    def test_rotated_mirror_label_and_no_connect_input_matches_native_pad_nets(self):
        with TemporaryDirectory() as directory:
            schematic_path = Path(directory) / "fixture.kicad_sch"
            schematic_path.write_text(SCHEMATIC, encoding="utf-8")

            schematic = extract_kicad_schematic_connectivity(schematic_path)
            comparison = compare_kicad_schematic_to_board(schematic, board_footprints())

        self.assertEqual(schematic["status"], "observed")
        self.assertEqual(schematic["component_count"], 3)
        self.assertEqual(schematic["pin_entry_count"], 6)
        self.assertEqual(comparison["status"], "pass")
        self.assertEqual(comparison["counts"]["schematic_pin_numbers"], 6)
        j2 = next(item for item in schematic["components"] if item["reference"] == "J2")
        no_connect = next(pin for pin in j2["pins"] if pin["number"] == "1")
        self.assertTrue(no_connect["no_connect"])
        self.assertIsNone(no_connect["net_id"])

    def test_mismatched_physical_pad_net_fails_schematic_comparison(self):
        with TemporaryDirectory() as directory:
            schematic_path = Path(directory) / "fixture.kicad_sch"
            schematic_path.write_text(SCHEMATIC, encoding="utf-8")
            schematic = extract_kicad_schematic_connectivity(schematic_path)

        footprints = board_footprints()
        footprints[0]["pads"][0]["net_name"] = "GND"
        result = compare_kicad_schematic_to_board(schematic, footprints)

        self.assertEqual(result["status"], "fail")
        self.assertTrue(result["net_mismatches"])

    def test_duplicate_physical_pad_instances_are_all_compared(self):
        with TemporaryDirectory() as directory:
            schematic_path = Path(directory) / "fixture.kicad_sch"
            schematic_path.write_text(SCHEMATIC, encoding="utf-8")
            schematic = extract_kicad_schematic_connectivity(schematic_path)

        footprints = board_footprints()
        footprints[0]["pads"].append({
            "primitive_id": "j1-pad2-duplicate",
            "number": "2",
            "net_name": "GND",
            "type": "smd",
        })
        result = compare_kicad_schematic_to_board(schematic, footprints)

        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["counts"]["physical_pad_instances"], 7)

    def test_native_net_partition_comparison_accepts_matching_schematic(self):
        with TemporaryDirectory() as directory:
            schematic_path = Path(directory) / "fixture.kicad_sch"
            schematic_path.write_text(SCHEMATIC, encoding="utf-8")
            schematic = extract_kicad_schematic_connectivity(schematic_path)
        native = native_netlist_from_schematic(schematic)

        result = compare_kicad_schematic_to_native_netlist(schematic, native)

        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["counts"]["schematic_pins"], 6)
        self.assertEqual(result["counts"]["native_matched_pins"], 6)

    def test_native_net_partition_comparison_rejects_net_merge(self):
        with TemporaryDirectory() as directory:
            schematic_path = Path(directory) / "fixture.kicad_sch"
            schematic_path.write_text(SCHEMATIC, encoding="utf-8")
            schematic = extract_kicad_schematic_connectivity(schematic_path)
        native = native_netlist_from_schematic(schematic)
        native["components"]["J2"]["pinInfoMap"]["2"]["net"] = "VBUS"

        result = compare_kicad_schematic_to_native_netlist(schematic, native)

        self.assertEqual(result["status"], "fail")
        self.assertTrue(result["net_partition_mismatches"])


if __name__ == "__main__":
    unittest.main()
