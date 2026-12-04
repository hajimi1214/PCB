"""Tests for the hash-bound independent placement verification entry point."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tests.test_placement_cli import payload_from_problem
from tools.placement_cli import read_problem, run
from tools.placement_engine import Pose, _candidate_digest
from tools.placement_verification import verify_candidate_set


class PlacementVerificationCliTests(unittest.TestCase):
    def _artifacts(self, directory: Path):
        input_path = directory / "input.json"
        candidate_path = directory / "candidates.json"
        input_path.write_text(json.dumps(payload_from_problem()), encoding="utf-8")
        result = run(input_path)
        candidate_path.write_text(json.dumps(result), encoding="utf-8")
        return input_path, candidate_path

    def test_independently_recomputes_complete_candidate_set_with_byte_hashes(self):
        with TemporaryDirectory() as directory:
            input_path, candidate_path = self._artifacts(Path(directory))
            expected_input_hash = hashlib.sha256(input_path.read_bytes()).hexdigest()
            expected_candidate_hash = hashlib.sha256(candidate_path.read_bytes()).hexdigest()

            result = verify_candidate_set(input_path, candidate_path)

        self.assertEqual(result["status"], "independent_verification_complete")
        self.assertEqual(result["input_sha256"], expected_input_hash)
        self.assertEqual(result["candidate_sha256"], expected_candidate_hash)
        self.assertEqual(result["candidate_result_input_sha256"], result["input_sha256"])
        self.assertEqual(result["quality"]["candidate_count"], 1)
        self.assertEqual(result["geometry"][0]["independent_geometry_violation_count"], 0)

    def test_refuses_candidate_result_from_different_input_bytes(self):
        with TemporaryDirectory() as directory:
            input_path, candidate_path = self._artifacts(Path(directory))
            payload = json.loads(input_path.read_text(encoding="utf-8"))
            payload["optimizer"]["random_seed"] += 1
            input_path.write_text(json.dumps(payload), encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "not bound to the supplied input"):
                verify_candidate_set(input_path, candidate_path)

    def test_unverified_hard_gates_finish_verification_without_passing_candidates(self):
        with TemporaryDirectory() as directory:
            input_path, candidate_path = self._artifacts(Path(directory))
            payload = json.loads(input_path.read_text(encoding="utf-8"))
            payload["hard_rules"]["verified"] = False
            payload["optimizer"]["exploratory_only"] = True
            input_path.write_text(json.dumps(payload), encoding="utf-8")
            candidate_path.write_text(json.dumps(run(input_path)), encoding="utf-8")

            result = verify_candidate_set(input_path, candidate_path)

        self.assertEqual(result["status"], "independent_verification_complete")
        self.assertFalse(result["hard_rule_status"]["verified"])
        self.assertEqual(result["hard_rule_status"]["feasible_candidate_count"], 0)

    def test_reads_v0316_candidate_receipt_and_rechecks_bottom_copper_layers(self):
        payload = payload_from_problem()
        payload["constraints"]["minimum_component_gap_mm"] = 0
        payload["constraints"]["minimum_different_net_pad_clearance_mm"] = 0.15
        for component in payload["components"]:
            if component["component_id"] == "c-c1":
                component["side"] = "fixed"
        for geometry in payload["geometries"]:
            if geometry["geometry_id"] == "g-u1":
                geometry["pads"][1]["copper_layers"] = ["F.Cu"]
            elif geometry["geometry_id"] == "g-c1":
                geometry["courtyard"] = [
                    {"x_mm": -2, "y_mm": 0},
                    {"x_mm": -1, "y_mm": 0},
                    {"x_mm": -1, "y_mm": 2},
                    {"x_mm": -2, "y_mm": 2},
                ]
                geometry["pads"][0]["copper_layers"] = ["B.Cu"]

        with TemporaryDirectory() as directory:
            root = Path(directory)
            input_path = root / "input.json"
            candidate_path = root / "candidates.json"
            input_path.write_text(json.dumps(payload), encoding="utf-8")
            input_sha256 = hashlib.sha256(input_path.read_bytes()).hexdigest()
            result = run(input_path)
            problem, config = read_problem(input_path)

            poses = {
                "c-u1": Pose(2, 2, 0, "top"),
                "c-c1": Pose(7.05, 5.5, 0, "bottom"),
                "c-r1": Pose(12, 2, 0, "top"),
                "c-j1": Pose(17, 4, 0, "top"),
            }
            candidate = result["candidates"][0]
            candidate["engine_version"] = "0.3.16"
            candidate["candidate_id"] = _candidate_digest(
                problem, poses, config, 0, engine_version="0.3.16"
            )[:20]
            candidate["poses"] = {
                component_id: {
                    "x_mm": pose.x_mm,
                    "y_mm": pose.y_mm,
                    "rotation": pose.rotation,
                    "side": pose.side,
                }
                for component_id, pose in poses.items()
            }
            candidate["feasible"] = True
            candidate["hard_violation_count"] = 0
            candidate["violations"] = []
            result["engine_version"] = "0.3.16"
            result["problem_input_sha256"] = input_sha256
            candidate_path.write_text(json.dumps(result), encoding="utf-8")

            verification = verify_candidate_set(input_path, candidate_path)

        geometry = verification["geometry"][0]
        self.assertEqual(verification["status"], "independent_verification_complete")
        self.assertEqual(verification["hard_rule_status"]["feasible_candidate_count"], 0)
        self.assertTrue(any(
            item["code"] == "different_net_pad_clearance"
            for item in geometry["violations"]
        ))


if __name__ == "__main__":
    unittest.main()
