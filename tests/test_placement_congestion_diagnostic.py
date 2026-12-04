from __future__ import annotations

import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tools.placement_congestion_diagnostic import _read_json, build_congestion_diagnostic


SOURCE_SHA = "a" * 64
BOARD_SHA = "c" * 64


def _write_json(path: Path, payload) -> str:
    content = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    path.write_text(content, encoding="utf-8")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_run(root: Path, label: str, board_sha: str = BOARD_SHA):
    input_path = root / f"{label}-input.json"
    input_sha = _write_json(input_path, {
        "problem_id": f"problem-{label}",
        "source": {"sha256": SOURCE_SHA, "board_id": board_sha},
    })
    candidates = {
        "problem_id": f"problem-{label}",
        "source_sha256": SOURCE_SHA,
        "problem_input_sha256": input_sha,
        "candidate_count": 3,
        "candidates": [
            {
                "candidate_id": f"{label}-{index}",
                "seed": 100 + index,
                "objectives": {
                    "coarse_channel_congestion": float(index + 1),
                    "total_hpwl_mm": float(index + 4),
                    "weighted_hpwl_mm": float(index + 2),
                },
            }
            for index in range(3)
        ],
    }
    candidate_path = root / f"{label}-candidates.json"
    candidate_sha = _write_json(candidate_path, candidates)
    reference_path = root / f"{label}-reference.json"
    reference = {
        "status": "reference_routes_compared",
        "sources": {
            "normalized_problem_sha256": input_sha,
            "candidate_result_sha256": candidate_sha,
            "reference_board_sha256": board_sha,
            "schematic_to_physical_pad_comparison": "pass",
        },
        "candidate_result": {"candidate_count": 3},
        "candidate_comparisons": [
            {
                "candidate_id": f"{label}-{index}",
                "aggregate_candidate_hpwl_to_reference_track_length_ratio": float(1 + index),
                "candidate_hpwl_exceeds_reference_track_length_count": index,
                "reference_net_count_with_route_segments": 10,
                "reference_track_segment_count_mapped": 20,
                "reference_via_count_mapped": 2,
            }
            for index in range(3)
        ],
    }
    _write_json(reference_path, reference)
    return label, input_path, candidate_path, reference_path


class PlacementCongestionDiagnosticTests(unittest.TestCase):
    def test_builds_hash_bound_pose_free_per_run_rank_summary(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            runs = [_write_run(root, "bbox"), _write_run(root, "rudy")]

            result = build_congestion_diagnostic(runs)

        self.assertEqual(result["status"], "descriptive_congestion_proxy_diagnostic")
        self.assertEqual(result["interpretation"]["calibration_status"], "not_established")
        self.assertTrue(result["interpretation"]["reference_metrics_are_post_generation_only"])
        self.assertEqual(len(result["runs"]), 2)
        for run in result["runs"]:
            self.assertEqual(run["candidate_count"], 3)
            self.assertEqual(run["congestion_vs_reference_hpwl_ratio"]["sample_count"], 3)
            self.assertEqual(run["congestion_vs_reference_hpwl_ratio"]["spearman_rho"], 1.0)
        serialized = json.dumps(result)
        self.assertNotIn("poses", serialized)
        self.assertNotIn("x_mm", serialized)

    def test_rejects_reference_receipt_bound_to_different_candidate_bytes(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            run = _write_run(root, "tampered")
            reference_path = run[3]
            reference = json.loads(reference_path.read_text(encoding="utf-8"))
            reference["sources"]["candidate_result_sha256"] = "0" * 64
            _write_json(reference_path, reference)

            with self.assertRaisesRegex(ValueError, "not bound to the exact input and candidates"):
                build_congestion_diagnostic([run])

    def test_rejects_mismatched_candidate_inventory(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            run = _write_run(root, "inventory")
            reference_path = run[3]
            reference = json.loads(reference_path.read_text(encoding="utf-8"))
            reference["candidate_comparisons"].pop()
            _write_json(reference_path, reference)

            with self.assertRaisesRegex(ValueError, "candidate inventories differ"):
                build_congestion_diagnostic([run])

    def test_rejects_runs_from_different_source_boards(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            runs = [_write_run(root, "one"), _write_run(root, "two", "b" * 64)]

            with self.assertRaisesRegex(ValueError, "same source Board digest"):
                build_congestion_diagnostic(runs)

    def test_rejects_duplicate_run_identifiers(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            run = _write_run(root, "duplicate")

            with self.assertRaisesRegex(ValueError, "non-empty and unique"):
                build_congestion_diagnostic([run, run])

    def test_rejects_artifact_mutation_during_diagnostic_generation(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            run = _write_run(root, "mutated")
            candidate_path = run[2]
            original_read_json = _read_json
            read_count = 0

            def read_then_mutate(path: Path, label: str):
                nonlocal read_count
                result = original_read_json(path, label)
                read_count += 1
                if read_count == 3:
                    candidate_path.write_text(
                        candidate_path.read_text(encoding="utf-8") + "\n",
                        encoding="utf-8",
                    )
                return result

            with patch("tools.placement_congestion_diagnostic._read_json", side_effect=read_then_mutate):
                with self.assertRaisesRegex(ValueError, "candidates changed during diagnostic generation"):
                    build_congestion_diagnostic([run])


if __name__ == "__main__":
    unittest.main()
