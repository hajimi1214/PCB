"""Tests for the isolated source-derived mounting-geometry extractor."""
from __future__ import annotations

import hashlib
import json
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tools.board_mechanics import extract_rp2040_reference_mechanical_geometry


def mechanical_board(
    *,
    extra_footprint: str = "",
    extra_primitives: str = "",
    annotation_value: str = "NPTH FD2.75mm SM3.15mm KO6mm",
    annotation_description: str = "Mounting Hole, NPTH, Finished Dia=2.75mm, Soldermask Dia=3.15mm, Keep Out Dia=6mm",
    keepout_diameter_mm: float = 6.0,
    keepout_offset_mm: tuple[float, float] = (0.0, 0.0),
    keepout_layers: tuple[str, ...] = ("F.Cu", "B.Cu"),
    keepout_flags: tuple[tuple[str, str], ...] = (
        ("tracks", "not_allowed"), ("vias", "not_allowed"),
        ("pads", "not_allowed"), ("copperpour", "not_allowed"),
        ("footprints", "not_allowed"),
    ),
    include_keepout: bool = True,
    placement_enabled: str | None = "no",
    include_placement: bool = True,
    duplicate_placement: bool = False,
) -> str:
    holes = []
    for index, x, y in ((1, 10, 10), (2, 30, 10), (3, 30, 30), (4, 10, 30)):
        zone = ""
        if include_keepout:
            radius = keepout_diameter_mm / 2
            offset_x, offset_y = keepout_offset_mm
            placement = ""
            if include_placement:
                placement = f"(placement (enabled {placement_enabled}))"
                if duplicate_placement:
                    placement += f"(placement (enabled {placement_enabled}))"
            zone = f'''
            (zone
              (net 0)
              (net_name "")
              (layers {' '.join(json.dumps(layer) for layer in keepout_layers)})
              (keepout {' '.join(f"({flag} {value})" for flag, value in keepout_flags)})
              {placement}
              (polygon (pts
                (arc (start {x + offset_x - radius} {y + offset_y})
                     (mid {x + offset_x + radius} {y + offset_y})
                     (end {x + offset_x - radius} {y + offset_y}))))
            )
            '''
        holes.append(f'''
          (footprint "Mechanical:NPTH"
            (property "Reference" "MH{index}")
            (property "Value" "{annotation_value}")
            (property "Description" "{annotation_description}")
            (layer "F.Cu")
            (at {x} {y} 0)
            (pad "" np_thru_hole circle (at 0 0) (size 3.15 3.15)
              (drill 2.75) (layers "*.Mask"))
            {zone})
        ''')
    return f'''
    (kicad_pcb
      {extra_footprint}
      (gr_line (start 0 0) (end 40 0) (stroke (width 0.05) (type default))
        (layer "Edge.Cuts"))
      (gr_line (start 40 0) (end 40 40) (stroke (width 0.05) (type default))
        (layer "Edge.Cuts"))
      (gr_line (start 40 40) (end 0 40) (stroke (width 0.05) (type default))
        (layer "Edge.Cuts"))
      (gr_line (start 0 40) (end 0 0) (stroke (width 0.05) (type default))
        (layer "Edge.Cuts"))
      {''.join(holes)}
      {extra_primitives}
    )
    '''


class BoardMechanicalTests(unittest.TestCase):
    def test_extracts_only_outline_and_four_named_npth_holes(self):
        ordinary_footprint = '''
          (footprint "Test:Ordinary"
            (property "Reference" "U1")
            (at "this-is-not-a-coordinate")
            (pad "1" smd rect (at 0 0) (size 1 1) (net 1 "SECRET_NET")))
        '''
        unrelated_routes = '''
          (net 1 "SECRET_NET")
          (segment (start 2 2) (end 3 3) (width 0.2) (layer "F.Cu") (net 1))
          (via (at 4 4) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 1))
        '''
        with TemporaryDirectory() as directory:
            path = Path(directory) / "mechanical.kicad_pcb"
            path.write_text(
                mechanical_board(
                    extra_footprint=ordinary_footprint,
                    extra_primitives=unrelated_routes,
                ),
                encoding="utf-8",
            )
            expected_source_sha256 = hashlib.sha256(path.read_bytes()).hexdigest()
            first_result = extract_rp2040_reference_mechanical_geometry(path)
            second_result = extract_rp2040_reference_mechanical_geometry(path)

        self.assertEqual(
            json.dumps(first_result, sort_keys=True, separators=(",", ":")),
            json.dumps(second_result, sort_keys=True, separators=(",", ":")),
        )
        self.assertEqual(first_result["status"], "observed")
        self.assertEqual(first_result["source"]["sha256"], expected_source_sha256)
        self.assertEqual(first_result["schema_version"], "pcb-mechanical-geometry/1.2.0")
        self.assertEqual(first_result["source"]["scope"],
            "KiCad Edge.Cuts, MH1-MH4 NPTH poses, and their F.Cu/B.Cu surface copper keepout zones")
        self.assertEqual(first_result["board_outline"]["sampled_polygon_mm"], [
            [0.0, 0.0], [40.0, 0.0], [40.0, 40.0], [0.0, 40.0], [0.0, 0.0],
        ])
        self.assertEqual(len(first_result["mounting_holes"]), 4)
        self.assertEqual(
            [hole["mechanical_feature_id"] for hole in first_result["mounting_holes"]],
            ["mounting-hole-1", "mounting-hole-2", "mounting-hole-3", "mounting-hole-4"],
        )
        self.assertEqual(
            [hole["center_mm"] for hole in first_result["mounting_holes"]],
            [[10.0, 10.0], [30.0, 10.0], [30.0, 30.0], [10.0, 30.0]],
        )
        for hole in first_result["mounting_holes"]:
            self.assertEqual(hole["rotation_degrees"], 0.0)
            self.assertEqual(hole["layer"], "F.Cu")
            self.assertEqual(hole["finished_hole_diameter_mm"], 2.75)
            self.assertEqual(hole["mask_pad_diameter_mm"], 3.15)
            self.assertEqual(hole["plating"], "non-plated-through-hole")
            self.assertEqual(hole["surface_copper_keepout_diameter_mm"], 6.0)
            self.assertEqual(hole["surface_copper_keepout_layers"], ["F.Cu", "B.Cu"])
            self.assertEqual(hole["surface_copper_keepout_disallow"], [
                "tracks", "vias", "pads", "copperpour", "footprints",
            ])
            self.assertFalse(hole["surface_copper_keepout_placement_enabled"])
            self.assertEqual(hole["surface_copper_keepout_evidence"]["status"], "observed")
            self.assertEqual(hole["surface_copper_keepout_evidence"]["sha256"], expected_source_sha256)

        forbidden_keys = {
            "component", "components", "component_id", "reference", "footprint",
            "pose", "net", "nets", "route", "routes",
            "segment", "segments", "via", "vias", "uuid", "path",
        }
        for key in _all_keys(first_result):
            self.assertNotIn(key.lower(), forbidden_keys)
        serialized = json.dumps(first_result)
        self.assertNotIn("SECRET_NET", serialized)
        self.assertNotIn("U1", serialized)
        self.assertIn("does not authenticate", serialized)
        self.assertIn("do not pass", serialized)

    def test_missing_or_duplicate_named_hole_is_rejected(self):
        missing = mechanical_board().replace('"MH4"', '"MHX"')
        duplicate = mechanical_board().replace(
            '(property "Reference" "MH4")', '(property "Reference" "MH3")'
        )
        for source in (missing, duplicate):
            with self.subTest(source=source[-80:]), TemporaryDirectory() as directory:
                path = Path(directory) / "invalid.kicad_pcb"
                path.write_text(source, encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "MH1 through MH4"):
                    extract_rp2040_reference_mechanical_geometry(path)

    def test_rejects_non_npth_ambiguous_or_offset_hole_features(self):
        cases = {
            "plated": mechanical_board().replace("np_thru_hole", "thru_hole", 1),
            "non-circular": mechanical_board().replace("circle", "oval", 1),
            "offset-pad": mechanical_board().replace("(at 0 0)", "(at 0.1 0)", 1),
            "multiple-pads": mechanical_board().replace(
                '(property "Reference" "MH1")',
                '(property "Reference" "MH1")'
                '(pad "" np_thru_hole circle (at 0 0) (size 3.15 3.15) '
                '(drill 2.75) (layers "*.Mask"))',
                1,
            ),
        }
        for label, source in cases.items():
            with self.subTest(label=label), TemporaryDirectory() as directory:
                path = Path(directory) / "invalid.kicad_pcb"
                path.write_text(source, encoding="utf-8")
                with self.assertRaises(ValueError):
                    extract_rp2040_reference_mechanical_geometry(path)

    def test_rejects_unsupported_mounting_hole_pose_or_layer(self):
        cases = {
            "non-cardinal-rotation": mechanical_board().replace("(at 10 10 0)", "(at 10 10 45)", 1),
            "unsupported-layer": mechanical_board().replace('(layer "F.Cu")', '(layer "In1.Cu")', 1),
        }
        for label, source in cases.items():
            with self.subTest(label=label), TemporaryDirectory() as directory:
                path = Path(directory) / "invalid.kicad_pcb"
                path.write_text(source, encoding="utf-8")
                with self.assertRaises(ValueError):
                    extract_rp2040_reference_mechanical_geometry(path)

    def test_rejects_missing_or_duplicate_copper_keepout_zones(self):
        cases = {
            "missing": mechanical_board(include_keepout=False),
            "duplicate": mechanical_board().replace(
                '(property "Reference" "MH1")',
                '(property "Reference" "MH1")' +
                '(zone (layers "F.Cu" "B.Cu") '
                '(keepout (tracks not_allowed) (vias not_allowed) (pads not_allowed) '
                '(copperpour not_allowed) (footprints not_allowed)) '
                '(polygon (pts (arc (start 7 10) (mid 13 10) (end 7 10)))))',
                1,
            ),
        }
        for label, source in cases.items():
            with self.subTest(label=label), TemporaryDirectory() as directory:
                path = Path(directory) / "invalid.kicad_pcb"
                path.write_text(source, encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "exactly one circular copper keepout zone"):
                    extract_rp2040_reference_mechanical_geometry(path)

    def test_rejects_keepout_annotation_disagreement(self):
        cases = {
            "value": mechanical_board(annotation_value="NPTH FD2.75mm SM3.15mm KO5mm"),
            "description": mechanical_board(
                annotation_description="Mounting Hole, NPTH, Keep Out Dia=5mm"
            ),
            "value_description": mechanical_board(
                annotation_value="NPTH FD2.75mm SM3.15mm KO5mm",
                annotation_description="Mounting Hole, NPTH, Keep Out Dia=6mm",
            ),
        }
        for label, source in cases.items():
            with self.subTest(label=label), TemporaryDirectory() as directory:
                path = Path(directory) / "invalid.kicad_pcb"
                path.write_text(source, encoding="utf-8")
                with self.assertRaises(ValueError):
                    extract_rp2040_reference_mechanical_geometry(path)

    def test_rejects_keepout_with_mismatched_circle_geometry_or_center(self):
        cases = {
            "diameter": mechanical_board(keepout_diameter_mm=5.9),
            "center": mechanical_board(keepout_offset_mm=(0.1, 0.0)),
            "not_full_circle": mechanical_board().replace(
                "(end 7.0 10.0)", "(end 8.0 10.0)", 1
            ),
        }
        for label, source in cases.items():
            with self.subTest(label=label), TemporaryDirectory() as directory:
                path = Path(directory) / "invalid.kicad_pcb"
                path.write_text(source, encoding="utf-8")
                with self.assertRaises(ValueError):
                    extract_rp2040_reference_mechanical_geometry(path)

    def test_rejects_keepout_with_wrong_layers_or_missing_disallow_flags(self):
        cases = {
            "wrong_layers": mechanical_board(keepout_layers=("F.Cu", "In1.Cu", "B.Cu")),
            "missing_flag": mechanical_board(keepout_flags=(
                ("tracks", "not_allowed"), ("vias", "not_allowed"),
                ("pads", "not_allowed"), ("copperpour", "not_allowed"),
            )),
            "allowed_flag": mechanical_board(keepout_flags=(
                ("tracks", "allowed"), ("vias", "not_allowed"),
                ("pads", "not_allowed"), ("copperpour", "not_allowed"),
                ("footprints", "not_allowed"),
            )),
        }
        for label, source in cases.items():
            with self.subTest(label=label), TemporaryDirectory() as directory:
                path = Path(directory) / "invalid.kicad_pcb"
                path.write_text(source, encoding="utf-8")
                with self.assertRaises(ValueError):
                    extract_rp2040_reference_mechanical_geometry(path)

    def test_rejects_missing_enabled_or_duplicate_keepout_placement_records(self):
        cases = {
            "missing_placement": mechanical_board(include_placement=False),
            "missing_enabled": mechanical_board(placement_enabled=None),
            "enabled_yes": mechanical_board(placement_enabled="yes"),
            "duplicate_placement": mechanical_board(duplicate_placement=True),
        }
        for label, source in cases.items():
            with self.subTest(label=label), TemporaryDirectory() as directory:
                path = Path(directory) / "invalid.kicad_pcb"
                path.write_text(source, encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "placement"):
                    extract_rp2040_reference_mechanical_geometry(path)

    def test_source_hash_changes_when_source_bytes_change(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "mechanical.kicad_pcb"
            path.write_text(mechanical_board(), encoding="utf-8")
            original = extract_rp2040_reference_mechanical_geometry(path)
            revised_board = mechanical_board().replace(
                "(kicad_pcb", "(kicad_pcb (version 20260206)", 1
            )
            path.write_text(revised_board, encoding="utf-8")
            revised = extract_rp2040_reference_mechanical_geometry(path)

        self.assertNotEqual(original["source"]["sha256"], revised["source"]["sha256"])
        for first_hole, revised_hole in zip(original["mounting_holes"], revised["mounting_holes"]):
            self.assertEqual(
                first_hole["surface_copper_keepout_diameter_mm"],
                revised_hole["surface_copper_keepout_diameter_mm"],
            )
            self.assertNotEqual(
                first_hole["surface_copper_keepout_evidence"]["sha256"],
                revised_hole["surface_copper_keepout_evidence"]["sha256"],
            )


def _all_keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _all_keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from _all_keys(item)


if __name__ == "__main__":
    unittest.main()
