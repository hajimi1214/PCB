"""Exact Pin/Pad/Net mapping tests for EAGLE source projects."""
from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tools.eagle_challenge import (
    compare_eagle_schematic_to_board,
    extract_eagle_footprint_geometry,
    extract_eagle_schematic_connectivity,
)


SCHEMATIC = """
<eagle>
  <drawing>
    <schematic>
      <libraries>
        <library name="Test">
          <packages>
            <package name="Conn">
              <pad name="1" x="0" y="0" drill="0.8" diameter="1.6"/>
              <pad name="3" x="2.54" y="0" drill="0.8" diameter="1.6"/>
              <smd name="A" x="5.08" y="0" dx="1.2" dy="0.8" layer="1"/>
            </package>
          </packages>
          <symbols>
            <symbol name="ConnSymbol">
              <pin name="DATA" x="0" y="0" direction="io"/>
              <pin name="NC" x="0" y="5.08" direction="nc"/>
            </symbol>
          </symbols>
          <devicesets>
            <deviceset name="ConnDevice" prefix="J">
              <gates><gate name="G$1" symbol="ConnSymbol"/></gates>
              <devices>
                <device name="DEFAULT" package="Conn">
                  <connects>
                    <connect gate="G$1" pin="DATA" pad="1 3"/>
                    <connect gate="G$1" pin="NC" pad="A"/>
                  </connects>
                </device>
              </devices>
            </deviceset>
          </devicesets>
        </library>
      </libraries>
      <parts><part name="J1" library="Test" deviceset="ConnDevice" device="DEFAULT" value="header"/></parts>
      <sheets>
        <sheet>
          <nets><net name="DATA_NET"><segment><pinref part="J1" gate="G$1" pin="DATA"/></segment></net></nets>
        </sheet>
      </sheets>
    </schematic>
  </drawing>
</eagle>
"""


BOARD = """
<eagle>
  <drawing>
    <board>
      <libraries>
        <library name="Test">
          <packages>
            <package name="Conn">
              <pad name="1" x="0" y="0" drill="0.8" diameter="1.6"/>
              <pad name="3" x="2.54" y="0" drill="0.8" diameter="1.6"/>
              <smd name="A" x="5.08" y="0" dx="1.2" dy="0.8" layer="1"/>
            </package>
          </packages>
        </library>
      </libraries>
      <elements><element name="J1" library="Test" package="Conn" x="21" y="34" rot="R90"/></elements>
      <signals>
        <signal name="DATA_NET">
          <contactref element="J1" pad="1"/>
          <contactref element="J1" pad="3"/>
        </signal>
      </signals>
    </board>
  </drawing>
</eagle>
"""


class EagleChallengeTests(unittest.TestCase):
    def _read_fixture(self, directory: Path):
        schematic_path = directory / "fixture.sch"
        board_path = directory / "fixture.brd"
        schematic_path.write_text(SCHEMATIC, encoding="utf-8")
        board_path.write_text(BOARD, encoding="utf-8")
        return (
            extract_eagle_schematic_connectivity(schematic_path),
            extract_eagle_footprint_geometry(board_path),
        )

    def test_explicit_device_connect_maps_logical_pin_to_every_physical_pad(self):
        with TemporaryDirectory() as directory:
            schematic, board = self._read_fixture(Path(directory))

        result = compare_eagle_schematic_to_board(schematic, board)

        component = schematic["components"][0]
        self.assertEqual(component["footprint"], "Test:Conn")
        data_map = next(row for row in component["physical_pad_map"] if row["number"] == "1")
        self.assertEqual(data_map["logical_pins"], [{"gate": "G$1", "pin": "DATA"}])
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["mapped_pad_connectivity_status"], "pass")
        self.assertEqual(result["unconnected_mapped_pad_count"], 1)
        self.assertEqual(result["counts"]["board_physical_pad_instances"], 3)

    def test_eagle_pad_net_mismatch_is_reported(self):
        with TemporaryDirectory() as directory:
            schematic, board = self._read_fixture(Path(directory))
        board["components"][0]["pads"][0]["net_name"] = "WRONG_NET"

        result = compare_eagle_schematic_to_board(schematic, board)

        self.assertEqual(result["status"], "fail")
        self.assertTrue(result["pad_net_mismatches"])

    def test_unnetted_non_nc_pin_makes_circuit_completeness_unknown(self):
        unresolved_schematic_text = SCHEMATIC.replace(
            'pin name="NC" x="0" y="5.08" direction="nc"',
            'pin name="NC" x="0" y="5.08" direction="io"',
        )
        with TemporaryDirectory() as directory:
            path = Path(directory) / "unresolved.sch"
            path.write_text(unresolved_schematic_text, encoding="utf-8")
            schematic = extract_eagle_schematic_connectivity(path)
            board = extract_eagle_footprint_geometry(
                self._write_board(Path(directory))
            )

        result = compare_eagle_schematic_to_board(schematic, board)

        self.assertEqual(schematic["status"], "incomplete")
        self.assertEqual(schematic["unconnected_physical_pad_mapping_count"], 1)
        self.assertEqual(result["mapped_pad_connectivity_status"], "pass")
        self.assertEqual(result["circuit_completeness_status"], "incomplete")
        self.assertEqual(result["status"], "fail")

    def test_unnetted_non_nc_pin_without_a_device_pad_mapping_stays_unresolved(self):
        text = SCHEMATIC.replace(
            'pin name="NC" x="0" y="5.08" direction="nc"',
            'pin name="NC" x="0" y="5.08" direction="io"',
        ).replace('                    <connect gate="G$1" pin="NC" pad="A"/>\n', "")
        with TemporaryDirectory() as directory:
            schematic_path = Path(directory) / "unmapped.sch"
            schematic_path.write_text(text, encoding="utf-8")
            schematic = extract_eagle_schematic_connectivity(schematic_path)
            board = extract_eagle_footprint_geometry(self._write_board(Path(directory)))

        result = compare_eagle_schematic_to_board(schematic, board)

        self.assertEqual(schematic["unconnected_on_board_pin_count"], 1)
        self.assertEqual(schematic["unconnected_physical_pad_mapping_count"], 0)
        self.assertEqual(schematic["unconnected_on_board_pins"][0]["pad_names"], [])
        self.assertEqual(result["unresolved_schematic_pins"], schematic["unconnected_on_board_pins"])
        self.assertEqual(result["circuit_completeness_status"], "incomplete")

    def test_device_pad_mapping_must_resolve_in_its_exact_package(self):
        text = SCHEMATIC.replace('pin="DATA" pad="1 3"', 'pin="DATA" pad="1 ABSENT"')
        with TemporaryDirectory() as directory:
            path = Path(directory) / "missing-pad.sch"
            path.write_text(text, encoding="utf-8")

            schematic = extract_eagle_schematic_connectivity(path)

        self.assertEqual(schematic["status"], "incomplete")
        self.assertTrue(any("absent package Pad J1/ABSENT" in item for item in schematic["diagnostics"]))

    def test_connected_pin_without_a_device_pad_mapping_fails_connectivity(self):
        text = SCHEMATIC.replace('                    <connect gate="G$1" pin="DATA" pad="1 3"/>\n', "")
        with TemporaryDirectory() as directory:
            path = Path(directory) / "unmapped-connected.sch"
            path.write_text(text, encoding="utf-8")
            schematic = extract_eagle_schematic_connectivity(path)
            board = extract_eagle_footprint_geometry(self._write_board(Path(directory)))

        result = compare_eagle_schematic_to_board(schematic, board)

        self.assertEqual(schematic["status"], "incomplete")
        self.assertEqual(result["mapped_pad_connectivity_status"], "fail")
        self.assertEqual(result["unresolved_device_mappings"][0]["pin"], "DATA")

    def test_net_pinref_must_resolve_to_an_exact_part_gate_pin(self):
        text = SCHEMATIC.replace('gate="G$1" pin="DATA"', 'gate="G$1" pin="MISSING"')
        with TemporaryDirectory() as directory:
            path = Path(directory) / "dangling-pinref.sch"
            path.write_text(text, encoding="utf-8")

            schematic = extract_eagle_schematic_connectivity(path)

        self.assertEqual(schematic["status"], "incomplete")
        self.assertTrue(any(
            "pinref J1/G$1/MISSING does not resolve" in item
            for item in schematic["diagnostics"]
        ))

    def test_duplicate_pad_names_in_a_device_mapping_are_rejected(self):
        text = SCHEMATIC.replace('pin="DATA" pad="1 3"', 'pin="DATA" pad="1 1"')
        with TemporaryDirectory() as directory:
            path = Path(directory) / "duplicate-mapping.sch"
            path.write_text(text, encoding="utf-8")

            schematic = extract_eagle_schematic_connectivity(path)

        self.assertEqual(schematic["status"], "incomplete")
        self.assertTrue(any("repeats a physical Pad" in item for item in schematic["diagnostics"]))

    def test_long_through_hole_pad_does_not_get_a_false_round_geometry(self):
        long_pad = '<pad name="1" x="0" y="0" drill="0.8" diameter="1.6" shape="long"/>'
        with TemporaryDirectory() as directory:
            _, board = self._read_fixture(Path(directory))
            board_path = Path(directory) / "long-pad.brd"
            board_path.write_text(BOARD.replace(
                '<pad name="1" x="0" y="0" drill="0.8" diameter="1.6"/>',
                long_pad,
            ), encoding="utf-8")
            board = extract_eagle_footprint_geometry(board_path)
            schematic, _ = self._read_fixture(Path(directory))

        result = compare_eagle_schematic_to_board(schematic, board)
        pad = next(row for row in board["components"][0]["pads"] if row["number"] == "1")

        self.assertEqual(pad["shape"], "unknown")
        self.assertIsNone(pad["width_mm"])
        self.assertEqual(pad["geometry_status"], "unknown")
        self.assertEqual(board["pad_geometry_status"], "incomplete")
        self.assertEqual(result["mapped_pad_connectivity_status"], "pass")

    def test_supported_pad_dimensions_and_rotation_are_preserved(self):
        text = BOARD.replace(
            '<smd name="A" x="5.08" y="0" dx="1.2" dy="0.8" layer="1"/>',
            '<smd name="A" x="5.08" y="0" dx="1.2" dy="0.8" layer="1" rot="R90"/>',
        )
        with TemporaryDirectory() as directory:
            path = Path(directory) / "rotated-pad.brd"
            path.write_text(text, encoding="utf-8")
            board = extract_eagle_footprint_geometry(path)

        component = board["components"][0]
        through_hole = next(row for row in component["pads"] if row["number"] == "1")
        surface_mount = next(row for row in component["pads"] if row["number"] == "A")

        self.assertEqual((through_hole["width_mm"], through_hole["height_mm"]), (1.6, 1.6))
        self.assertEqual(through_hole["hole_diameter_mm"], 0.8)
        self.assertTrue(through_hole["plated"])
        self.assertEqual(surface_mount["local_rotation_degrees"], 90.0)

    def test_through_hole_layers_follow_the_declared_eagle_stackup(self):
        text = BOARD.replace(
            "      </libraries>",
            '      </libraries><designrules><param name="layerSetup" value="(1*2*15*16)"/></designrules>',
            1,
        )
        with TemporaryDirectory() as directory:
            path = Path(directory) / "four-layer.brd"
            path.write_text(text, encoding="utf-8")
            board = extract_eagle_footprint_geometry(path)

        through_hole = next(
            row for row in board["components"][0]["pads"] if row["number"] == "1"
        )

        self.assertEqual(board["copper_layers"], [
            "F.Cu", "EAGLE layer 2", "EAGLE layer 15", "B.Cu",
        ])
        self.assertEqual(through_hole["layers"], board["copper_layers"])

    def test_nonfinite_and_nonpositive_pad_dimensions_remain_unknown(self):
        text = BOARD.replace(
            '<pad name="1" x="0" y="0" drill="0.8" diameter="1.6"/>',
            '<pad name="1" x="NaN" y="0" drill="0.8" diameter="-1.6"/>',
        )
        with TemporaryDirectory() as directory:
            path = Path(directory) / "invalid-geometry.brd"
            path.write_text(text, encoding="utf-8")
            board = extract_eagle_footprint_geometry(path)

        pad = next(row for row in board["components"][0]["pads"] if row["number"] == "1")

        self.assertIsNone(pad["local_x_mm"])
        self.assertIsNone(pad["width_mm"])
        self.assertEqual(pad["geometry_status"], "unknown")

    def test_unsupported_mirrored_pad_rotation_remains_unknown(self):
        text = BOARD.replace(
            '<smd name="A" x="5.08" y="0" dx="1.2" dy="0.8" layer="1"/>',
            '<smd name="A" x="5.08" y="0" dx="1.2" dy="0.8" layer="1" rot="MR90"/>',
        )
        with TemporaryDirectory() as directory:
            path = Path(directory) / "mirrored-pad.brd"
            path.write_text(text, encoding="utf-8")
            board = extract_eagle_footprint_geometry(path)

        pad = next(row for row in board["components"][0]["pads"] if row["number"] == "A")

        self.assertEqual(pad["local_rotation_raw"], "MR90")
        self.assertIsNone(pad["local_rotation_degrees"])
        self.assertEqual(pad["geometry_status"], "unknown")

    @staticmethod
    def _write_board(directory: Path) -> Path:
        path = directory / "fixture.brd"
        path.write_text(BOARD, encoding="utf-8")
        return path

    def test_unmapped_board_pad_keeps_connectivity_pass_separate_from_inventory(self):
        with TemporaryDirectory() as directory:
            schematic, board = self._read_fixture(Path(directory))
        board["components"][0]["pads"].append({
            "primitive_id": "J1:smd:UNMAPPED:0",
            "number": "UNMAPPED",
            "net_name": None,
            "type": "smd",
        })

        result = compare_eagle_schematic_to_board(schematic, board)

        self.assertEqual(result["mapped_pad_connectivity_status"], "pass")
        self.assertEqual(result["inventory_status"], "incomplete")
        self.assertEqual(result["extra_pads"], [{"reference": "J1", "number": "UNMAPPED"}])
        self.assertEqual(result["status"], "fail")

    def test_board_pad_extraction_does_not_return_element_instance_pose(self):
        with TemporaryDirectory() as directory:
            _, board = self._read_fixture(Path(directory))

        footprint = board["components"][0]
        self.assertEqual(footprint["geometry_status"], "unknown")
        self.assertNotIn("x", footprint)
        self.assertNotIn("y", footprint)
        self.assertNotIn("rotation", footprint)
        self.assertEqual(footprint["pads"][0]["local_x_mm"], 0.0)


if __name__ == "__main__":
    unittest.main()
