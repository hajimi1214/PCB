"""Tests for the evidence-bound placement CLI input contract."""
from __future__ import annotations

from dataclasses import asdict
import json
import hashlib
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tests.test_placement_engine import SOURCE_SHA, test_problem
from tools.placement_cli import _write_new_file, read_problem, run


def payload_from_problem():
    problem = test_problem()
    payload = {
        "schema_version": "pcb-placement-problem/1.0.0",
        "problem_id": problem.problem_id,
        "source": {
            "project_id": problem.source_project_id,
            "board_id": problem.source_board_id,
            "sha256": problem.source_sha256,
        },
        "unit": problem.unit,
        "board_outline_mm": [
            [point.x_mm, point.y_mm] for point in problem.board_outline
        ],
        "outline_evidence": asdict(problem.outline_evidence),
        "components": [asdict(component) for component in problem.components],
        "geometries": [
            asdict(geometry) for geometry in problem.geometries.values()
        ],
        "nets": [asdict(net) for net in problem.nets],
        "connectivity": {
            "verified": problem.connectivity_verified,
            "evidence": asdict(problem.connectivity_evidence),
        },
        "hard_rules": {
            "verified": problem.hard_rules_verified,
            "evidence": asdict(problem.hard_rules_evidence),
        },
        "constraints": {
            "minimum_component_gap_mm": problem.minimum_component_gap_mm,
            "keepouts": [],
            "relations": [],
            "edge_anchors": [],
            "unknown_hard_constraints": [],
        },
        "optimizer": {
            "candidate_count": 1,
            "iterations_per_candidate": 2,
            "random_seed": 37,
            "grid_step_mm": 1.5,
            "edge_clearance_mm": 0.25,
        },
    }
    return payload


class PlacementCliTests(unittest.TestCase):
    def test_reads_optional_sourced_through_hole_minimum(self):
        payload=payload_from_problem()
        payload["constraints"]["minimum_through_hole_diameter_mm"]=0.25
        with TemporaryDirectory() as temporary:
            path=Path(temporary)/"input.json"
            path.write_text(json.dumps(payload),encoding="utf-8")
            problem,_=read_problem(path)

        self.assertEqual(problem.minimum_through_hole_diameter_mm,0.25)

    def test_legacy_custom_pad_inputs_are_loaded_as_conservative_envelopes(self):
        payload = payload_from_problem()
        pad = payload["geometries"][0]["pads"][0]
        pad["shape"] = "custom"
        pad.pop("geometry_is_conservative", None)
        with TemporaryDirectory() as directory:
            input_path = Path(directory) / "problem.json"
            input_path.write_text(json.dumps(payload), encoding="utf-8")

            problem, _ = read_problem(input_path)

        loaded_pad = problem.geometries[payload["geometries"][0]["geometry_id"]].pads[0]
        self.assertTrue(loaded_pad.geometry_is_conservative)
        self.assertEqual(loaded_pad.evidence.status, "derived")

    def test_reads_typed_provenance_bound_problem_and_runs_optimizer(self):
        with TemporaryDirectory() as directory:
            input_path = Path(directory) / "problem.json"
            input_path.write_text(json.dumps(payload_from_problem()), encoding="utf-8")
            expected_input_sha256 = hashlib.sha256(input_path.read_bytes()).hexdigest()

            problem, config = read_problem(input_path)
            result = run(input_path)

        self.assertEqual(problem.source_sha256, SOURCE_SHA)
        self.assertEqual(len(problem.components), 4)
        self.assertEqual(config.candidate_count, 1)
        self.assertEqual(config.congestion_estimator, "bbox_cells_v1")
        self.assertEqual(config.congestion_grid_size_mm, 5.0)
        self.assertEqual(result["status"], "candidates_generated")
        self.assertEqual(result["feasible_candidate_count"], 1)
        self.assertEqual(result["problem_input_sha256"], expected_input_sha256)
        self.assertEqual(result["problem_input_schema_version"], "pcb-placement-problem/1.0.0")

    def test_schema_14_selects_the_grid_independent_rudy_estimator(self):
        payload = payload_from_problem()
        payload["schema_version"] = "pcb-placement-problem/1.4.0"
        payload["optimizer"].update({
            "congestion_estimator": "rudy_density_v1",
            "congestion_min_box_dimension_mm": 0.25,
        })
        with TemporaryDirectory() as directory:
            input_path = Path(directory) / "problem.json"
            input_path.write_text(json.dumps(payload), encoding="utf-8")

            _, config = read_problem(input_path)
            result = run(input_path)

        self.assertEqual(config.congestion_estimator, "rudy_density_v1")
        self.assertEqual(result["congestion_estimator"], "rudy_density_v1")
        self.assertEqual(result["problem_input_schema_version"], "pcb-placement-problem/1.4.0")
        self.assertTrue(math.isfinite(result["candidates"][0]["objectives"]["coarse_channel_congestion"]))

    def test_schema_15_reads_fixed_mechanical_holes_and_keeps_legacy_inputs_empty(self):
        payload = payload_from_problem()
        payload["schema_version"] = "pcb-placement-problem/1.5.0"
        payload["constraints"]["fixed_mechanical_holes"] = [{
            "hole_id": "mounting-hole-1",
            "center_mm": [10.0, 8.0],
            "drill_diameter_mm": 2.75,
            "evidence": {
                "status": "observed",
                "source_id": "rp2040-kicad-mechanical-source",
                "locator": "MH1 NPTH",
                "sha256": SOURCE_SHA,
            },
        }]
        with TemporaryDirectory() as directory:
            input_path = Path(directory) / "problem.json"
            input_path.write_text(json.dumps(payload), encoding="utf-8")

            problem, _ = read_problem(input_path)

        self.assertEqual(len(problem.fixed_mechanical_holes), 1)
        self.assertEqual(problem.fixed_mechanical_holes[0].hole_id, "mounting-hole-1")
        self.assertEqual(problem.fixed_mechanical_holes[0].drill_diameter_mm, 2.75)

        legacy = payload_from_problem()
        with TemporaryDirectory() as directory:
            input_path = Path(directory) / "legacy.json"
            input_path.write_text(json.dumps(legacy), encoding="utf-8")

            problem, _ = read_problem(input_path)

        self.assertEqual(problem.fixed_mechanical_holes, ())

    def test_schema_16_reads_surface_copper_keepout_on_fixed_mechanical_holes(self):
        payload = payload_from_problem()
        payload["schema_version"] = "pcb-placement-problem/1.6.0"
        payload["constraints"]["fixed_mechanical_holes"] = [{
            "hole_id": "mounting-hole-1",
            "center_mm": [10.0, 8.0],
            "drill_diameter_mm": 2.75,
            "surface_copper_keepout_diameter_mm": 6.0,
            "surface_copper_keepout_layers": ["F.Cu", "B.Cu"],
            "surface_copper_keepout_disallow": ["tracks", "vias", "pads", "copperpour", "footprints"],
            "surface_copper_keepout_placement_enabled": False,
            "evidence": {
                "status": "observed",
                "source_id": "rp2040-kicad-mechanical-source",
                "locator": "MH1 NPTH and F.Cu/B.Cu keepout",
                "sha256": SOURCE_SHA,
            },
        }]
        with TemporaryDirectory() as directory:
            input_path = Path(directory) / "problem.json"
            input_path.write_text(json.dumps(payload), encoding="utf-8")

            problem, _ = read_problem(input_path)

        self.assertEqual(
            problem.fixed_mechanical_holes[0].surface_copper_keepout_diameter_mm,
            6.0,
        )

    def test_reads_and_preserves_the_current_pad_relation_input_schema(self):
        payload = payload_from_problem()
        payload["schema_version"] = "pcb-placement-problem/1.1.0"
        with TemporaryDirectory() as directory:
            input_path = Path(directory) / "problem.json"
            input_path.write_text(json.dumps(payload), encoding="utf-8")

            problem, _ = read_problem(input_path)
            result = run(input_path)

        self.assertEqual(len(problem.components), 4)
        self.assertEqual(result["problem_input_schema_version"], "pcb-placement-problem/1.1.0")

    def test_schema_12_relations_default_to_unit_objective_weight(self):
        payload = payload_from_problem()
        payload["schema_version"] = "pcb-placement-problem/1.2.0"
        payload["constraints"]["relations"] = [{
            "relation_id": "legacy-soft-note",
            "kind": "near",
            "components": ["c-u1", "c-c1"],
            "maximum_distance_mm": 3.0,
            "hard": False,
            "status": "observed",
            "evidence": {
                "status": "observed",
                "source_id": "source-schematic",
                "locator": "legacy note",
                "sha256": SOURCE_SHA,
            },
        }]
        with TemporaryDirectory() as directory:
            input_path = Path(directory) / "problem.json"
            input_path.write_text(json.dumps(payload), encoding="utf-8")

            problem, _config = read_problem(input_path)

        self.assertEqual(problem.relations[0].objective_weight, 1.0)

    def test_unknown_hard_constraint_blocks_before_optimization(self):
        payload = payload_from_problem()
        payload["constraints"]["unknown_hard_constraints"] = ["board stackup is unresolved"]
        with TemporaryDirectory() as directory:
            input_path = Path(directory) / "problem.json"
            input_path.write_text(json.dumps(payload), encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "Unknown hard constraints"):
                read_problem(input_path)

    def test_unknown_optimizer_settings_are_rejected(self):
        payload = payload_from_problem()
        payload["optimizer"]["iteration_per_candidate"] = 3
        with TemporaryDirectory() as directory:
            input_path = Path(directory) / "problem.json"
            input_path.write_text(json.dumps(payload), encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "Unknown optimizer settings"):
                read_problem(input_path)

    def test_output_is_created_atomically_without_overwriting_existing_results(self):
        with TemporaryDirectory() as directory:
            output_path = Path(directory) / "result.json"
            _write_new_file(output_path, '{"status":"first"}\n')

            with self.assertRaises(FileExistsError):
                _write_new_file(output_path, '{"status":"replacement"}\n')

            self.assertEqual(output_path.read_text(encoding="utf-8"), '{"status":"first"}\n')
            self.assertEqual(list(Path(directory).glob("*.tmp")), [])


if __name__ == "__main__":
    unittest.main()
