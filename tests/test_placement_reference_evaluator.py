"""Tests for reference-route comparison isolated from placement generation."""
from __future__ import annotations

import unittest

from tests.test_placement_engine import test_problem
from tools.placement_engine import Pose
from tools.placement_reference_evaluator import evaluate_reference_route_metrics


def reference_schematic(problem, *, include_names=True):
    names_by_net = {
        "n-vcc": "SUPPLY",
        "n-data": "DATA",
        "n-gnd": "GND",
        "n-conn": "CONN",
    }
    components = []
    for component in problem.components:
        geometry = problem.geometries[component.geometry_id]
        pins = []
        for pad in geometry.pads:
            if pad.net_id is None:
                continue
            pins.append({
                "number": pad.number,
                "net_id": pad.net_id,
                "net_names": [names_by_net[pad.net_id]] if include_names else [],
            })
        components.append({"reference": component.reference, "pins": pins})
    return {"status": "observed", "components": components}


def board_with_pad_net_names(problem, names_by_net):
    rows = ["(kicad_pcb"]
    for component in problem.components:
        geometry = problem.geometries[component.geometry_id]
        rows.append(f'  (footprint "{component.footprint_id}" (property "Reference" "{component.reference}")')
        for pad in geometry.pads:
            if pad.net_id is None:
                continue
            rows.append(
                f'    (pad "{pad.number}" smd rect (at 0 0) (size 1 1) '
                f'(layers "F.Cu" "F.Mask") (net "{names_by_net[pad.net_id]}"))'
            )
        rows.append("  )")
    rows.extend((
        '  (segment (start 0 0) (end 3 4) (width 0.15) (layer F.Cu) (net SUPPLY))',
        ")",
    ))
    return read_sexpr_from_text("\n".join(rows))


class PlacementReferenceEvaluatorTests(unittest.TestCase):
    def test_compares_hash_graph_net_hpwl_with_reference_track_lengths(self):
        problem = test_problem()
        schematic = reference_schematic(problem)
        board_root = read_sexpr_from_text("""
        (kicad_pcb
          (segment (start 0 0) (end 3 4) (width 0.15) (layer F.Cu) (net SUPPLY))
          (segment (start 3 4) (end 6 4) (width 0.15) (layer B.Cu) (net SUPPLY))
          (segment (start 1 1) (end 5 1) (width 0.15) (layer F.Cu) (net DATA))
          (segment (start 0 0) (end 1 0) (width 0.15) (layer F.Cu) (net UNMODELED))
          (via (at 3 4) (size 0.6) (drill 0.3) (layers F.Cu B.Cu) (net SUPPLY))
          (zone (net 1 GND)))
        """)
        candidate = {
            "candidate_id": "candidate-fixture",
            "poses": {
                "c-u1": {"x_mm": 1, "y_mm": 1, "rotation": 0, "side": "top"},
                "c-c1": {"x_mm": 8, "y_mm": 1, "rotation": 0, "side": "top"},
                "c-r1": {"x_mm": 3, "y_mm": 11, "rotation": 0, "side": "top"},
                "c-j1": {"x_mm": 18, "y_mm": 9, "rotation": 0, "side": "top"},
            },
        }

        result = evaluate_reference_route_metrics(problem, candidate, schematic, board_root)

        supply = next(row for row in result["net_metrics"] if row["net_id"] == "n-vcc")
        data = next(row for row in result["net_metrics"] if row["net_id"] == "n-data")
        self.assertEqual(result["status"], "reference_routes_compared")
        self.assertEqual(result["reference_track_segment_count_mapped"], 3)
        self.assertEqual(result["reference_via_count_mapped"], 1)
        self.assertEqual(result["unmatched_reference_segment_count"], 1)
        self.assertEqual(result["reference_zone_count"], 1)
        self.assertAlmostEqual(supply["reference_track_length_mm"], 8.0)
        self.assertEqual(supply["reference_segment_count"], 2)
        self.assertEqual(supply["reference_via_count"], 1)
        self.assertAlmostEqual(data["reference_track_length_mm"], 4.0)
        self.assertNotIn("poses", result)
        self.assertNotIn("reference_coordinates", result)

    def test_disconnected_or_unmatched_schematic_net_names_stay_unmatched(self):
        problem = test_problem()
        schematic = reference_schematic(problem)
        board_root = read_sexpr_from_text("""
        (kicad_pcb
          (segment (start 0 0) (end 3 4) (width 0.15) (layer F.Cu) (net NOT_A_SOURCE_NET)))
        """)
        candidate = {
            "candidate_id": "candidate-fixture",
            "poses": {
                "c-u1": {"x_mm": 1, "y_mm": 1, "rotation": 0, "side": "top"},
                "c-c1": {"x_mm": 8, "y_mm": 1, "rotation": 0, "side": "top"},
                "c-r1": {"x_mm": 3, "y_mm": 11, "rotation": 0, "side": "top"},
                "c-j1": {"x_mm": 18, "y_mm": 9, "rotation": 0, "side": "top"},
            },
        }

        result = evaluate_reference_route_metrics(problem, candidate, schematic, board_root)

        self.assertEqual(result["unmatched_reference_segment_count"], 1)
        self.assertEqual(result["reference_track_segment_count_mapped"], 0)
        self.assertEqual(result["reference_track_length_mm_mapped"], 0)

    def test_board_pad_map_resolves_tracks_when_schematic_net_has_no_label(self):
        problem = test_problem()
        names = {
            "n-vcc": "SUPPLY",
            "n-data": "DATA",
            "n-gnd": "GND",
            "n-conn": "CONN",
        }
        schematic = reference_schematic(problem, include_names=False)
        board_root = board_with_pad_net_names(problem, names)
        candidate = {
            "candidate_id": "candidate-fixture",
            "poses": {
                "c-u1": {"x_mm": 1, "y_mm": 1, "rotation": 0, "side": "top"},
                "c-c1": {"x_mm": 8, "y_mm": 1, "rotation": 0, "side": "top"},
                "c-r1": {"x_mm": 3, "y_mm": 11, "rotation": 0, "side": "top"},
                "c-j1": {"x_mm": 18, "y_mm": 9, "rotation": 0, "side": "top"},
            },
        }

        result = evaluate_reference_route_metrics(problem, candidate, schematic, board_root)

        self.assertEqual(result["reference_track_segment_count_mapped"], 1)
        supply = next(row for row in result["net_metrics"] if row["net_id"] == "n-vcc")
        self.assertAlmostEqual(supply["reference_track_length_mm"], 5.0)


def read_sexpr_from_text(text):
    from tools.board_challenge import _tokens

    stack = []
    root = None
    for token in _tokens(text):
        if token == "(":
            node = []
            if stack:
                stack[-1].append(node)
            else:
                root = node
            stack.append(node)
        elif token == ")":
            stack.pop()
        else:
            stack[-1].append(token)
    if stack or root is None:
        raise ValueError("Test S-expression is incomplete.")
    return root


if __name__ == "__main__":
    unittest.main()
