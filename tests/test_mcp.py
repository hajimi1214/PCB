import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
import zipfile
from unittest.mock import Mock, patch
from tests.test_placement_cli import payload_from_problem
from tools.placement_cli import read_problem

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("pcb_mcp_under_test", ROOT / "tools" / "pcb_mcp.py")
pcb_mcp = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(pcb_mcp)


class MpcServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "tools").mkdir()
        (self.root / "wiki" / "concepts").mkdir(parents=True)
        (self.root / "docs").mkdir()
        (self.root / "research" / "eda").mkdir(parents=True)
        (self.root / "raw").mkdir()
        (self.root / "tools" / "pcb.py").write_text(
            "import json, unicodedata\n"
            "def normalize(s): return unicodedata.normalize('NFKC', s).casefold()\n"
            "def query_terms(s): return [x for x in normalize(s).split() if x]\n"
            "def search(root, query, limit): return [{'path':'wiki/concepts/test.md','line':1,'title':'四层回流','score':1,'snippet':'四层板要保持参考平面连续。'}][:limit]\n"
            "def read_sources(root): return json.loads((root/'research/eda/sources.json').read_text(encoding='utf-8'))\n",
            encoding="utf-8",
        )
        self.sources = [{
            "id": "eda-cli", "title": "专业版 CLI 指南", "url": "https://example.org/cli",
            "local_path": "research/eda/snapshots/cli.md", "sha256": "0" * 64,
            "retrieved_at": "2026-11-21T00:00:00Z", "authority": "官方文档",
            "license_or_terms": "本地研究", "claims": ["专业版提供只读 API 探测"],
            "limitations": ["未验证用户安装环境"], "evidence": [],
        }]
        (self.root / "research" / "eda" / "sources.json").write_text(
            json.dumps(self.sources, ensure_ascii=False), encoding="utf-8"
        )
        (self.root / "wiki" / "concepts" / "test.md").write_text("# 四层回流\n", encoding="utf-8")
        self.server = pcb_mcp.PcbMcpServer(self.root)

    def test_initialize_and_tool_catalog(self):
        reply = self.server.dispatch({
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}},
        })
        self.assertEqual(reply["result"]["protocolVersion"], "2025-03-26")
        catalog = self.server.dispatch({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
        self.assertEqual([x["name"] for x in catalog], ["pcb_search", "pcb_sources", "pcb_case_search", "pcb_inspect_local_project", "pcb_query_board",
            "pcb_eda_status", "pcb_eda_sessions", "pcb_eda_inspect", "pcb_eda_import_diagnostics", "pcb_eda_open_pcb", "pcb_eda_open_schematic_page", "pcb_eda_inspect_copper", "pcb_eda_component_physical_pads", "pcb_eda_capture_target_mounting_holes", "pcb_eda_capture_g0", "pcb_eda_probe_device_package", "pcb_eda_search_device_library_exact_names", "pcb_eda_connectivity", "pcb_eda_ratlines", "pcb_eda_drc", "pcb_eda_create_project_device_from_source",
            "pcb_eda_copy", "pcb_eda_recover_schematic_only_copy_identity", "pcb_eda_create_empty_pcb_for_schematic_only_board", "pcb_eda_apply_rp2040_source_no_connect", "pcb_eda_resume_rp2040_schematic_import_validation", "pcb_eda_import_local_epro2", "pcb_eda_import_public_project_local", "pcb_eda_import_rp2040_local_kicad", "pcb_eda_import_cloud_epro2", "pcb_import_reference_project", "pcb_eda_create_layout_board", "pcb_eda_recover_import_attempt", "pcb_eda_resume_recovered_schematic_import", "pcb_eda_initialize_layout_board", "pcb_eda_initialize_copy_layout", "pcb_eda_resume_layout", "pcb_eda_register_visual_target",
            "pcb_draw_preview", "pcb_draw_apply", "pcb_draw_auto_layout", "pcb_draw_auto_layout_status", "pcb_draw_set_four_layers", "pcb_draw_copy_source_outline", "pcb_draw_rebuild_copper", "pcb_draw_export", "pcb_draw_export_manufacturing",
            "pcb_route_preview", "pcb_route_start", "pcb_route_status", "pcb_route_cancel", "pcb_route_export",
            "pcb_eda_test_copy", "pcb_eda_test_copy_cleanup", "pcb_eda_test_copy_resume",
            "pcb_ir_inspect", "pcb_ir_compare_native_netlist", "pcb_ir_compare_schematic_netlist", "pcb_rules_validate",
            "pcb_placement_run", "pcb_placement_candidate_preflight"])
        initialize=next(x for x in catalog if x["name"]=="pcb_eda_initialize_layout_board")["inputSchema"]
        self.assertNotIn("layout_pcb_uuid",initialize["required"])
        self.assertNotIn("session_id",initialize["required"])
        self.assertEqual(initialize["properties"]["layout_pcb_uuid"]["type"],"string")
        self.assertTrue(next(x for x in catalog if x["name"]=="pcb_eda_component_physical_pads")["annotations"]["readOnlyHint"])
        mounting_holes=next(x for x in catalog if x["name"]=="pcb_eda_capture_target_mounting_holes")
        self.assertTrue(mounting_holes["annotations"]["readOnlyHint"])
        self.assertEqual(set(mounting_holes["inputSchema"]["required"]),
                         {"session_id","expected_project_uuid","expected_document_uuid","pcb_uuid","board_name","schematic_uuid"})
        self.assertFalse(mounting_holes["inputSchema"]["additionalProperties"])
        self.assertTrue(next(x for x in catalog if x["name"]=="pcb_eda_capture_g0")["annotations"]["readOnlyHint"])
        diagnostics=next(x for x in catalog if x["name"]=="pcb_eda_import_diagnostics")
        self.assertTrue(diagnostics["annotations"]["readOnlyHint"])
        self.assertNotIn("search_terms",diagnostics["inputSchema"]["properties"])
        self.assertTrue(all(x["annotations"]["readOnlyHint"] for x in catalog[:9]))
        self.assertFalse(next(x for x in catalog if x["name"] == "pcb_eda_test_copy_cleanup")["annotations"]["readOnlyHint"])
        self.assertTrue(next(x for x in catalog if x["name"] == "pcb_draw_auto_layout_status")["annotations"]["readOnlyHint"])
        self.assertTrue(all(next(x for x in catalog if x["name"] == name)["annotations"]["readOnlyHint"]
                            for name in ("pcb_ir_inspect", "pcb_ir_compare_native_netlist",
                                         "pcb_ir_compare_schematic_netlist", "pcb_rules_validate")))
        self.assertTrue(all(x["annotations"]["openWorldHint"] is False for x in catalog[:5]))
        self.assertTrue(all(x["annotations"]["openWorldHint"] is True for x in catalog[5:12]))
        self.assertTrue(all(x["annotations"]["openWorldHint"] is True for x in catalog[13:33]))
        ir_names={"pcb_ir_inspect","pcb_ir_compare_native_netlist","pcb_ir_compare_schematic_netlist","pcb_rules_validate"}
        self.assertTrue(all(x["annotations"]["openWorldHint"] is False for x in catalog if x["name"] in ir_names))
        placement = next(x for x in catalog if x["name"] == "pcb_placement_run")
        self.assertEqual(set(placement["inputSchema"]["properties"]),
                         {"input_path", "input_sha256", "experiment_id", "hypothesis"})
        self.assertEqual(set(placement["inputSchema"]["required"]),
                         {"input_path", "input_sha256", "experiment_id", "hypothesis"})
        self.assertFalse(placement["inputSchema"]["additionalProperties"])
        self.assertFalse(placement["annotations"]["readOnlyHint"])
        self.assertFalse(placement["annotations"]["idempotentHint"])
        preflight = next(x for x in catalog if x["name"] == "pcb_placement_candidate_preflight")
        self.assertEqual(set(preflight["inputSchema"]["properties"]), {"experiment_id", "candidate_id"})
        self.assertEqual(set(preflight["inputSchema"]["required"]), {"experiment_id", "candidate_id"})
        self.assertTrue(preflight["inputSchema"]["additionalProperties"] is False)
        self.assertTrue(preflight["annotations"]["readOnlyHint"])
        self.assertTrue(preflight["annotations"]["idempotentHint"])

    def test_placement_candidate_preflight_dispatches_only_artifact_ids(self):
        result = {
            "status": "blocked",
            "candidate_id": "a" * 20,
            "eda_called": False,
            "pose_data_returned": False,
            "source_evidence_authenticated": False,
            "eda_preconditions_complete": False,
        }
        service = Mock()
        service.placement_candidate_preflight.return_value = result
        self.server._drawing_service = service

        response = self.server.dispatch({
            "jsonrpc": "2.0", "id": 42, "method": "tools/call",
            "params": {"name": "pcb_placement_candidate_preflight", "arguments": {
                "experiment_id": "mcp-rp2040-g1-20261202",
                "candidate_id": "a" * 20,
            }},
        })

        service.placement_candidate_preflight.assert_called_once_with(
            "mcp-rp2040-g1-20261202", "a" * 20
        )
        self.assertEqual(response["result"]["structuredContent"], result)
        for invalid in (
            {"experiment_id": "mcp-rp2040-g1-20261202", "candidate_id": "a" * 20,
             "poses": {"U1": {"x": 1, "y": 2}}},
            {"experiment_id": "mcp-rp2040-g1-20261202", "candidate_id": "a" * 20,
             "coordinate_frame": {"status": "observed"}},
        ):
            with self.assertRaises(pcb_mcp.ToolError):
                self.server.call_tool({"name": "pcb_placement_candidate_preflight", "arguments": invalid})
        service.placement_candidate_preflight.assert_called_once()

    def test_placement_tool_runs_only_hash_bound_local_input_and_returns_pose_free_summary(self):
        analysis = self.root / "local" / "board-challenges" / "analysis"
        analysis.mkdir(parents=True)
        problem = analysis / "problem.json"
        problem.write_text(json.dumps(payload_from_problem()), encoding="utf-8")
        requested_hash = hashlib.sha256(problem.read_bytes()).hexdigest()
        pipeline_result = {
            "status": "pipeline_complete",
            "input_sha256": requested_hash,
            "candidate_count": 8,
            "hard_feasible_candidate_count": 0,
            "learning_disposition": "recorded_no_promotion",
            "artifacts": {
                label: {"name": f"mcp-layout-check.{label}.json", "sha256": "b" * 64}
                for label in ("candidates", "verification", "experiment", "pipeline")
            },
        }

        with patch("tools.placement_pipeline.run_pipeline", return_value=pipeline_result) as run_pipeline:
            response = self.server.dispatch({
                "jsonrpc": "2.0",
                "id": 31,
                "method": "tools/call",
                "params": {"name": "pcb_placement_run", "arguments": {
                    "input_path": "local/board-challenges/analysis/problem.json",
                    "input_sha256": requested_hash,
                    "experiment_id": "mcp-layout-check",
                    "hypothesis": "Verify the normal MCP entry point for the offline optimizer.",
                }},
            })
            result = response["result"]["structuredContent"]

        run_pipeline.assert_called_once_with(
            problem.resolve(),
            analysis.resolve(),
            experiment_id="mcp-layout-check",
            hypothesis="Verify the normal MCP entry point for the offline optimizer.",
            expected_input_sha256=requested_hash,
        )
        self.assertEqual(result["candidate_count"], 8)
        self.assertEqual(result["hard_feasible_candidate_count"], 0)
        self.assertFalse(result["eda_called"])
        self.assertFalse(result["pose_data_returned"])
        self.assertEqual(result["input_provenance"], "file_sha256_only")
        self.assertFalse(result["source_evidence_authenticated"])
        self.assertNotIn("poses", result)
        self.assertEqual(result["artifacts"]["pipeline"]["sha256"], "b" * 64)
        self.assertEqual(
            result["artifacts"]["pipeline"]["local_path"],
            "local/board-challenges/analysis/mcp-layout-check.pipeline.json",
        )

    def test_placement_tool_bounds_optimizer_work_before_pipeline_run(self):
        analysis = self.root / "local" / "board-challenges" / "analysis"
        analysis.mkdir(parents=True)
        problem_payload = payload_from_problem()
        problem_payload["optimizer"].update(candidate_count=16, iterations_per_candidate=100000)
        problem = analysis / "large-problem.json"
        problem.write_text(json.dumps(problem_payload), encoding="utf-8")
        arguments = {
            "input_path": "local/board-challenges/analysis/large-problem.json",
            "input_sha256": hashlib.sha256(problem.read_bytes()).hexdigest(),
            "experiment_id": "mcp-layout-budget",
            "hypothesis": "Reject work beyond the MCP execution budget.",
        }

        with patch("tools.placement_pipeline.run_pipeline") as run_pipeline:
            with self.assertRaisesRegex(pcb_mcp.ToolError, "limited to"):
                self.server.call_tool({"name": "pcb_placement_run", "arguments": arguments})

        run_pipeline.assert_not_called()

    def test_placement_tool_bounds_initial_grid_work_for_extreme_spacing_and_board_size(self):
        analysis = self.root / "local" / "board-challenges" / "analysis"
        analysis.mkdir(parents=True)
        payloads = []

        tiny_grid = payload_from_problem()
        tiny_grid["optimizer"].update(
            candidate_count=1,
            iterations_per_candidate=1,
            initial_grid_step_mm=1e-100,
        )
        payloads.append(("tiny-grid.json", tiny_grid))

        huge_board = payload_from_problem()
        huge_board["board_outline_mm"] = [
            [x * 1e60, y * 1e60]
            for x, y in huge_board["board_outline_mm"]
        ]
        huge_board["optimizer"].update(
            candidate_count=1,
            iterations_per_candidate=1,
            initial_grid_step_mm=1e-3,
        )
        payloads.append(("huge-board.json", huge_board))

        huge_narrow_board = payload_from_problem()
        huge_narrow_board["board_outline_mm"] = [
            [x * 1e60, y * 0.01]
            for x, y in huge_narrow_board["board_outline_mm"]
        ]
        huge_narrow_board["optimizer"].update(
            candidate_count=1,
            iterations_per_candidate=1,
            initial_grid_step_mm=1e-3,
        )
        payloads.append(("huge-narrow-board.json", huge_narrow_board))

        with patch("tools.placement_pipeline.run_pipeline") as run_pipeline:
            for filename, payload in payloads:
                with self.subTest(filename=filename):
                    problem = analysis / filename
                    problem.write_text(json.dumps(payload), encoding="utf-8")
                    arguments = {
                        "input_path": f"local/board-challenges/analysis/{filename}",
                        "input_sha256": hashlib.sha256(problem.read_bytes()).hexdigest(),
                        "experiment_id": "mcp-initial-grid-budget",
                        "hypothesis": "Reject initial placement grids beyond the bounded compute budget.",
                    }
                    with self.assertRaisesRegex(pcb_mcp.ToolError, "initial"):
                        self.server.call_tool({"name": "pcb_placement_run", "arguments": arguments})

        run_pipeline.assert_not_called()

    def test_placement_tool_bounds_one_bbox_congestion_score_for_large_board_and_fine_cells(self):
        analysis = self.root / "local" / "board-challenges" / "analysis"
        analysis.mkdir(parents=True)
        payload = payload_from_problem()
        payload["board_outline_mm"] = [[0, 0], [200000, 0], [200000, 200000], [0, 200000]]
        payload["optimizer"].update(
            candidate_count=1,
            iterations_per_candidate=1,
            grid_step_mm=200000,
            initial_grid_step_mm=200000,
            congestion_estimator="bbox_cells_v1",
            congestion_grid_size_mm=100,
        )
        problem = analysis / "bbox-score-single-budget.json"
        problem.write_text(json.dumps(payload), encoding="utf-8")
        normalized_problem, optimizer_config = read_problem(problem)
        total_work, per_score_work, score_calls = pcb_mcp._placement_bbox_cell_score_work(
            normalized_problem,
            optimizer_config,
            optimizer_config.candidate_count * optimizer_config.iterations_per_candidate,
            pcb_mcp.OPTIMIZER_PIPELINE_PASS_COUNT,
        )
        self.assertGreater(per_score_work, pcb_mcp.MAX_PLACEMENT_BBOX_CELLS_PER_SCORE)
        expected_score_calls = (
            pcb_mcp.OPTIMIZER_PIPELINE_PASS_COUNT
            * (optimizer_config.candidate_count * optimizer_config.iterations_per_candidate
               + 2 * optimizer_config.candidate_count)
            + optimizer_config.candidate_count
        )
        self.assertEqual(score_calls, expected_score_calls)

        arguments = {
            "input_path": "local/board-challenges/analysis/bbox-score-single-budget.json",
            "input_sha256": hashlib.sha256(problem.read_bytes()).hexdigest(),
            "experiment_id": "mcp-bbox-single-score-budget",
            "hypothesis": "Reject a large per-score bbox congestion grid before pipeline claim creation.",
        }
        with patch("tools.placement_pipeline.run_pipeline") as run_pipeline:
            with self.assertRaisesRegex(pcb_mcp.ToolError, "per-score bbox congestion cell limit"):
                self.server.call_tool({"name": "pcb_placement_run", "arguments": arguments})
        run_pipeline.assert_not_called()

    def test_placement_tool_bounds_total_bbox_score_calls_across_candidates_and_annealing(self):
        analysis = self.root / "local" / "board-challenges" / "analysis"
        analysis.mkdir(parents=True)
        payload = payload_from_problem()
        payload["board_outline_mm"] = [[0, 0], [550, 0], [550, 550], [0, 550]]
        payload["optimizer"].update(
            candidate_count=16,
            iterations_per_candidate=400,
            grid_step_mm=200000,
            initial_grid_step_mm=200000,
            congestion_estimator="bbox_cells_v1",
            congestion_grid_size_mm=1,
        )
        problem = analysis / "bbox-score-total-budget.json"
        problem.write_text(json.dumps(payload), encoding="utf-8")
        normalized_problem, optimizer_config = read_problem(problem)
        total_iterations = optimizer_config.candidate_count * optimizer_config.iterations_per_candidate
        total_work, per_score_work, score_calls = pcb_mcp._placement_bbox_cell_score_work(
            normalized_problem,
            optimizer_config,
            total_iterations,
            pcb_mcp.OPTIMIZER_PIPELINE_PASS_COUNT,
        )
        self.assertLessEqual(per_score_work, pcb_mcp.MAX_PLACEMENT_BBOX_CELLS_PER_SCORE)
        self.assertGreater(total_work, pcb_mcp.MAX_PLACEMENT_BBOX_CELL_SCORE_WORK)
        self.assertEqual(
            score_calls,
            pcb_mcp.OPTIMIZER_PIPELINE_PASS_COUNT
            * (total_iterations + 2 * optimizer_config.candidate_count)
            + optimizer_config.candidate_count,
        )

        arguments = {
            "input_path": "local/board-challenges/analysis/bbox-score-total-budget.json",
            "input_sha256": hashlib.sha256(problem.read_bytes()).hexdigest(),
            "experiment_id": "mcp-bbox-score-call-budget",
            "hypothesis": "Bound bbox congestion work over candidate, anneal and origin-replay scores.",
        }
        with patch("tools.placement_pipeline.run_pipeline") as run_pipeline:
            with self.assertRaisesRegex(pcb_mcp.ToolError, "bbox congestion score-call budget"):
                self.server.call_tool({"name": "pcb_placement_run", "arguments": arguments})
        run_pipeline.assert_not_called()

    def test_bbox_cell_budget_does_not_apply_to_rudy_estimator(self):
        payload = payload_from_problem()
        payload["optimizer"].update(
            congestion_estimator="rudy_density_v1",
            congestion_grid_size_mm=1e-100,
        )
        with tempfile.TemporaryDirectory() as directory:
            problem_path = Path(directory) / "rudy-problem.json"
            problem_path.write_text(json.dumps(payload), encoding="utf-8")
            problem, config = read_problem(problem_path)

        self.assertEqual(
            pcb_mcp._placement_bbox_cell_score_work(
                problem,
                config,
                6400,
                pcb_mcp.OPTIMIZER_PIPELINE_PASS_COUNT,
            ),
            (0, 0, 0),
        )

    def test_initial_grid_work_saturates_nonfinite_extent_to_step_ratio(self):
        points = (
            SimpleNamespace(x_mm=0.0, y_mm=0.0),
            SimpleNamespace(x_mm=1e300, y_mm=0.0),
            SimpleNamespace(x_mm=1e300, y_mm=1.0),
            SimpleNamespace(x_mm=0.0, y_mm=1.0),
        )
        problem = SimpleNamespace(
            board_outline=points,
            edge_anchors=(),
            components=(),
            fixed_mechanical_holes=(),
            keepouts=(),
            relations=(),
            nets=(),
            minimum_different_net_pad_clearance_mm=None,
            minimum_copper_edge_clearance_mm=None,
            minimum_hole_copper_clearance_mm=None,
            minimum_hole_gap_mm=None,
        )
        config = SimpleNamespace(
            initial_grid_step_mm=1e-300,
            grid_step_mm=1.0,
            edge_clearance_mm=0.0,
            candidate_count=1,
        )

        work, peak_pose_list, _peak_component_work, _candidate_work = (
            pcb_mcp._placement_initial_grid_work(problem, config)
        )

        self.assertEqual(work, pcb_mcp.MAX_PLACEMENT_INITIAL_GRID_WORK_PER_OPTIMIZER_PASS + 1)
        self.assertEqual(peak_pose_list, 0)

    def test_placement_tool_bounds_one_components_initial_candidate_list(self):
        analysis = self.root / "local" / "board-challenges" / "analysis"
        analysis.mkdir(parents=True)
        payload = payload_from_problem()
        component = next(row for row in payload["components"] if row["reference"] == "U1")
        component["physical_only"] = True
        component["physical_classification_evidence"] = payload["outline_evidence"]
        geometry = next(row for row in payload["geometries"] if row["geometry_id"] == component["geometry_id"])
        geometry["pads"] = []
        payload["components"] = [component]
        payload["geometries"] = [geometry]
        payload["nets"] = []
        payload["optimizer"].update(
            candidate_count=1,
            iterations_per_candidate=1,
            initial_grid_step_mm=1e-4,
        )
        problem = analysis / "single-component-grid.json"
        problem.write_text(json.dumps(payload), encoding="utf-8")
        arguments = {
            "input_path": "local/board-challenges/analysis/single-component-grid.json",
            "input_sha256": hashlib.sha256(problem.read_bytes()).hexdigest(),
            "experiment_id": "mcp-single-component-grid-budget",
            "hypothesis": "Bound peak memory for one component's initial candidate list.",
        }

        with patch("tools.placement_pipeline.run_pipeline") as run_pipeline:
            with self.assertRaisesRegex(pcb_mcp.ToolError, "per-component initial candidate-list limit"):
                self.server.call_tool({"name": "pcb_placement_run", "arguments": arguments})

        run_pipeline.assert_not_called()

    def test_placement_tool_weights_initial_work_by_soft_pad_group_pairs(self):
        analysis = self.root / "local" / "board-challenges" / "analysis"
        analysis.mkdir(parents=True)
        payload = payload_from_problem()
        components = [
            row for row in payload["components"] if row["reference"] in {"U1", "C1"}
        ]
        for component in components:
            component["allowed_rotations"] = [0]
        geometries_by_id = {row["geometry_id"]: row for row in payload["geometries"]}
        geometries = [geometries_by_id[row["geometry_id"]] for row in components]
        grouped_endpoints = []
        pad_groups = []
        for component, geometry in zip(components, geometries):
            pads = []
            endpoints = []
            for index in range(180):
                pad = dict(geometry["pads"][0])
                pad.update({
                    "primitive_id": f"{component['reference']}-pad-{index:03d}",
                    "number": str(index + 1),
                    "net_id": "n-common",
                    "local_x_mm": 0.1 + (index % 16) * 0.1,
                    "local_y_mm": 0.1 + (index // 16) * 0.1,
                    "width_mm": 0.05,
                    "height_mm": 0.05,
                    "copper_layers": ["F.Cu"],
                })
                pads.append(pad)
                endpoints.append([component["component_id"], pad["primitive_id"]])
            geometry["pads"] = pads
            grouped_endpoints.append(endpoints)
            pad_groups.append(endpoints)

        base_net = dict(payload["nets"][0])
        base_net.update({"net_id": "n-common", "endpoints": [*grouped_endpoints[0], *grouped_endpoints[1]]})
        base_relation = {
            "relation_id": "large-soft-pad-group",
            "kind": "near",
            "components": [component["component_id"] for component in components],
            "maximum_distance_mm": 1.0,
            "hard": False,
            "status": "observed",
            "evidence": payload["outline_evidence"],
            "supporting_net_ids": ["n-common"],
            "pad_groups": pad_groups,
            "objective_weight": 1.0,
        }
        payload["components"] = components
        payload["geometries"] = geometries
        payload["nets"] = [base_net]
        payload["constraints"]["relations"] = [base_relation]
        payload["optimizer"].update(
            candidate_count=16,
            iterations_per_candidate=1,
            initial_grid_step_mm=0.045,
        )
        problem = analysis / "pad-group-grid.json"
        problem.write_text(json.dumps(payload), encoding="utf-8")
        arguments = {
            "input_path": "local/board-challenges/analysis/pad-group-grid.json",
            "input_sha256": hashlib.sha256(problem.read_bytes()).hexdigest(),
            "experiment_id": "mcp-pad-group-grid-budget",
            "hypothesis": "Weight initial pose enumeration by exact soft Pad-group pair work.",
        }

        with patch("tools.placement_pipeline.run_pipeline") as run_pipeline:
            with self.assertRaisesRegex(pcb_mcp.ToolError, "per-component initial geometry budget"):
                self.server.call_tool({"name": "pcb_placement_run", "arguments": arguments})

        run_pipeline.assert_not_called()

    def test_placement_tool_bounds_aggregate_initial_work_per_candidate(self):
        analysis = self.root / "local" / "board-challenges" / "analysis"
        analysis.mkdir(parents=True)
        payload = payload_from_problem()
        source_components = payload["components"]
        source_u1 = next(row for row in source_components if row["reference"] == "U1")
        source_geometry = next(
            row for row in payload["geometries"]
            if row["geometry_id"] == source_u1["geometry_id"]
        )
        common_geometry = dict(source_geometry)
        common_geometry["pads"] = []
        endpoints = []
        for index in range(32):
            pad = dict(source_geometry["pads"][0])
            pad.update({
                "primitive_id": f"common-pad-{index:02d}",
                "number": str(index + 1),
                "net_id": "n-common",
                "copper_layers": ["F.Cu"],
            })
            common_geometry["pads"].append(pad)

        components = []
        for index in range(8):
            component = dict(source_u1)
            component.update({
                "component_id": f"component-{index:02d}",
                "reference": f"U{index + 1}",
                "geometry_id": common_geometry["geometry_id"],
                "footprint_id": common_geometry["footprint_id"],
                "allowed_rotations": [0],
                "side": "top",
            })
            components.append(component)
            endpoints.extend(
                [component["component_id"], pad["primitive_id"]]
                for pad in common_geometry["pads"]
            )

        net = dict(payload["nets"][0])
        net.update({"net_id": "n-common", "endpoints": endpoints})
        relation = {
            "relation_id": "aggregate-soft-pad-group",
            "kind": "near",
            "components": [component["component_id"] for component in components],
            "maximum_distance_mm": 1.0,
            "hard": False,
            "status": "observed",
            "evidence": payload["outline_evidence"],
            "supporting_net_ids": ["n-common"],
            "pad_groups": [endpoints[:128], endpoints[128:]],
            "objective_weight": 1.0,
        }
        payload["components"] = components
        payload["geometries"] = [common_geometry]
        payload["nets"] = [net]
        payload["constraints"]["relations"] = [relation]
        payload["optimizer"].update(
            candidate_count=1,
            iterations_per_candidate=1,
            grid_step_mm=0.06,
            initial_grid_step_mm=0.06,
        )
        problem = analysis / "aggregate-initial-work.json"
        problem.write_text(json.dumps(payload), encoding="utf-8")
        normalized_problem, optimizer_config = read_problem(problem)
        total_work, peak_pose_list, peak_component_work, per_candidate_work = (
            pcb_mcp._placement_initial_grid_work(normalized_problem, optimizer_config)
        )
        self.assertLessEqual(peak_pose_list, pcb_mcp.MAX_PLACEMENT_INITIAL_POSES_PER_COMPONENT)
        self.assertLessEqual(peak_component_work, pcb_mcp.MAX_PLACEMENT_INITIAL_WORK_PER_COMPONENT)
        self.assertGreater(per_candidate_work, pcb_mcp.MAX_PLACEMENT_INITIAL_WORK_PER_CANDIDATE)
        self.assertGreater(total_work, pcb_mcp.MAX_PLACEMENT_INITIAL_GRID_WORK_PER_OPTIMIZER_PASS)
        arguments = {
            "input_path": "local/board-challenges/analysis/aggregate-initial-work.json",
            "input_sha256": hashlib.sha256(problem.read_bytes()).hexdigest(),
            "experiment_id": "mcp-aggregate-initial-work-budget",
            "hypothesis": "Bound aggregate structural scoring across one candidate's initial placements.",
        }

        with patch("tools.placement_pipeline.run_pipeline") as run_pipeline:
            with self.assertRaisesRegex(pcb_mcp.ToolError, "per-candidate initial compute budget"):
                self.server.call_tool({"name": "pcb_placement_run", "arguments": arguments})

        run_pipeline.assert_not_called()

    def test_placement_tool_weights_custom_copper_primitive_vertex_products(self):
        analysis = self.root / "local" / "board-challenges" / "analysis"
        analysis.mkdir(parents=True)
        payload = payload_from_problem()
        components = [
            row for row in payload["components"] if row["reference"] in {"U1", "C1"}
        ]
        geometries_by_id = {row["geometry_id"]: row for row in payload["geometries"]}
        geometries = [geometries_by_id[row["geometry_id"]] for row in components]
        selected_pads = []
        for component, geometry in zip(components, geometries):
            pad = next(row for row in geometry["pads"] if row["net_id"] == "n-vcc")
            pad["copper_layers"] = ["F.Cu"]
            if component["reference"] == "U1":
                pad["shape"] = "custom"
                pad["geometry_is_conservative"] = True
                pad["custom_copper_polygons_local_mm"] = [
                    [[-0.01, -0.01], [0.01, -0.01], [0.0, 0.01]]
                    for _ in range(2700)
                ]
            geometry["pads"] = [pad]
            selected_pads.append([component["component_id"], pad["primitive_id"]])

        net = dict(next(row for row in payload["nets"] if row["net_id"] == "n-vcc"))
        net["endpoints"] = selected_pads
        payload["components"] = components
        payload["geometries"] = geometries
        payload["nets"] = [net]
        payload["constraints"]["minimum_different_net_pad_clearance_mm"] = 0.15
        payload["optimizer"].update(
            candidate_count=1,
            iterations_per_candidate=1,
            grid_step_mm=0.1,
            initial_grid_step_mm=0.1,
        )
        problem = analysis / "custom-copper-vertex-budget.json"
        problem.write_text(json.dumps(payload), encoding="utf-8")
        normalized_problem, optimizer_config = read_problem(problem)
        total_work, peak_pose_list, peak_component_work, per_candidate_work = (
            pcb_mcp._placement_initial_grid_work(normalized_problem, optimizer_config)
        )
        self.assertLessEqual(peak_pose_list, pcb_mcp.MAX_PLACEMENT_INITIAL_POSES_PER_COMPONENT)
        self.assertGreater(peak_component_work, pcb_mcp.MAX_PLACEMENT_INITIAL_WORK_PER_COMPONENT)
        self.assertGreater(per_candidate_work, pcb_mcp.MAX_PLACEMENT_INITIAL_WORK_PER_CANDIDATE)
        self.assertGreater(total_work, pcb_mcp.MAX_PLACEMENT_INITIAL_GRID_WORK_PER_OPTIMIZER_PASS)
        arguments = {
            "input_path": "local/board-challenges/analysis/custom-copper-vertex-budget.json",
            "input_sha256": hashlib.sha256(problem.read_bytes()).hexdigest(),
            "experiment_id": "mcp-custom-copper-vertex-budget",
            "hypothesis": "Bound pairwise geometry work from low Pad-count, high-vertex copper primitives.",
        }

        with patch("tools.placement_pipeline.run_pipeline") as run_pipeline:
            with self.assertRaisesRegex(pcb_mcp.ToolError, "per-component initial geometry budget"):
                self.server.call_tool({"name": "pcb_placement_run", "arguments": arguments})

        run_pipeline.assert_not_called()

    def test_placement_tool_counts_static_custom_copper_rebuild_for_non_copper_move(self):
        analysis = self.root / "local" / "board-challenges" / "analysis"
        analysis.mkdir(parents=True)
        payload = payload_from_problem()
        components = [
            row for row in payload["components"] if row["reference"] in {"U1", "C1"}
        ]
        geometries_by_id = {row["geometry_id"]: row for row in payload["geometries"]}
        geometries = [geometries_by_id[row["geometry_id"]] for row in components]
        static_component = next(row for row in components if row["reference"] == "U1")
        moving_component = next(row for row in components if row["reference"] == "C1")
        static_geometry = next(row for row in geometries if row["geometry_id"] == static_component["geometry_id"])
        moving_geometry = next(row for row in geometries if row["geometry_id"] == moving_component["geometry_id"])
        static_pad = next(row for row in static_geometry["pads"] if row["net_id"] == "n-vcc")
        moving_pad = next(row for row in moving_geometry["pads"] if row["net_id"] == "n-vcc")
        static_pad.update({
            "net_id": "n-static",
            "shape": "custom",
            "geometry_is_conservative": True,
            "copper_layers": ["F.Cu"],
            "custom_copper_polygons_local_mm": [
                [[-0.01, -0.01], [0.01, -0.01], [0.0, 0.01]]
                for _ in range(2700)
            ],
        })
        moving_pad["net_id"] = "n-moving"
        moving_pad["copper_layers"] = ["F.SilkS"]
        static_geometry["pads"] = [static_pad]
        moving_geometry["pads"] = [moving_pad]
        static_component.update({
            "locked": True,
            "allowed_rotations": [0],
            "fixed_pose": {"x_mm": 10.0, "y_mm": 10.0, "rotation": 0, "side": "top"},
        })
        moving_component["allowed_rotations"] = [0]

        static_net = dict(next(row for row in payload["nets"] if row["net_id"] == "n-vcc"))
        static_net.update({"net_id": "n-static", "endpoints": [[static_component["component_id"], static_pad["primitive_id"]]]})
        moving_net = dict(static_net)
        moving_net.update({"net_id": "n-moving", "endpoints": [[moving_component["component_id"], moving_pad["primitive_id"]]]})
        payload["components"] = components
        payload["geometries"] = geometries
        payload["nets"] = [static_net, moving_net]
        payload["board_outline_mm"] = [[0, 0], [500, 0], [500, 500], [0, 500]]
        payload["constraints"]["minimum_different_net_pad_clearance_mm"] = 0.15
        payload["optimizer"].update(
            candidate_count=1,
            iterations_per_candidate=1,
            grid_step_mm=1.01,
            initial_grid_step_mm=1.01,
            edge_clearance_mm=0.25,
        )
        problem = analysis / "static-custom-copper-rebuild-budget.json"
        problem.write_text(json.dumps(payload), encoding="utf-8")
        normalized_problem, optimizer_config = read_problem(problem)
        total_work, peak_pose_list, peak_component_work, per_candidate_work = (
            pcb_mcp._placement_initial_grid_work(normalized_problem, optimizer_config)
        )
        self.assertLessEqual(peak_pose_list, pcb_mcp.MAX_PLACEMENT_INITIAL_POSES_PER_COMPONENT)
        self.assertGreater(peak_component_work, pcb_mcp.MAX_PLACEMENT_INITIAL_WORK_PER_COMPONENT)
        self.assertGreater(per_candidate_work, pcb_mcp.MAX_PLACEMENT_INITIAL_WORK_PER_CANDIDATE)
        self.assertGreater(total_work, pcb_mcp.MAX_PLACEMENT_INITIAL_GRID_WORK_PER_OPTIMIZER_PASS)

        arguments = {
            "input_path": "local/board-challenges/analysis/static-custom-copper-rebuild-budget.json",
            "input_sha256": hashlib.sha256(problem.read_bytes()).hexdigest(),
            "experiment_id": "mcp-static-custom-copper-rebuild-budget",
            "hypothesis": "Bound static custom-copper reconstruction when the moving component has no copper.",
        }
        with patch("tools.placement_pipeline.run_pipeline") as run_pipeline:
            with self.assertRaisesRegex(pcb_mcp.ToolError, "per-component initial geometry budget"):
                self.server.call_tool({"name": "pcb_placement_run", "arguments": arguments})
        run_pipeline.assert_not_called()

    def test_placement_tool_bounds_sa_custom_pad_vertex_pair_work_before_pipeline(self):
        analysis = self.root / "local" / "board-challenges" / "analysis"
        analysis.mkdir(parents=True)
        payload = payload_from_problem()
        components = [
            row for row in payload["components"] if row["reference"] in {"U1", "C1"}
        ]
        geometries_by_id = {row["geometry_id"]: row for row in payload["geometries"]}
        geometries = [geometries_by_id[row["geometry_id"]] for row in components]
        endpoints = []
        nets = []
        for index, (component, geometry) in enumerate(zip(components, geometries)):
            pad = next(row for row in geometry["pads"] if row["net_id"] == "n-vcc")
            net_id = f"n-custom-{index}"
            pad.update({
                "net_id": net_id,
                "shape": "custom",
                "geometry_is_conservative": True,
                "copper_layers": ["F.Cu"],
                "custom_copper_polygons_local_mm": [
                    [[-0.01, -0.01], [0.01, -0.01], [0.0, 0.01]]
                    for _ in range(1300)
                ],
            })
            geometry["pads"] = [pad]
            endpoints.append([component["component_id"], pad["primitive_id"]])
            net = dict(payload["nets"][0])
            net.update({"net_id": net_id, "endpoints": [endpoints[-1]]})
            nets.append(net)
            component["allowed_rotations"] = [0]
            component["side"] = "top"

        payload["components"] = components
        payload["geometries"] = geometries
        payload["nets"] = nets
        payload["constraints"]["minimum_different_net_pad_clearance_mm"] = 0.15
        payload["optimizer"].update(
            candidate_count=1,
            iterations_per_candidate=400,
            grid_step_mm=20.0,
            initial_grid_step_mm=20.0,
            coordinated_move_probability=0.0,
        )
        problem = analysis / "sa-custom-pad-pair-budget.json"
        problem.write_text(json.dumps(payload), encoding="utf-8")
        normalized_problem, optimizer_config = read_problem(problem)
        initial_work, peak_pose_list, peak_component_work, per_candidate_work = (
            pcb_mcp._placement_initial_grid_work(normalized_problem, optimizer_config)
        )
        self.assertLessEqual(peak_pose_list, pcb_mcp.MAX_PLACEMENT_INITIAL_POSES_PER_COMPONENT)
        self.assertLessEqual(peak_component_work, pcb_mcp.MAX_PLACEMENT_INITIAL_WORK_PER_COMPONENT)
        self.assertLessEqual(per_candidate_work, pcb_mcp.MAX_PLACEMENT_INITIAL_WORK_PER_CANDIDATE)
        self.assertLessEqual(
            initial_work,
            pcb_mcp.MAX_PLACEMENT_INITIAL_GRID_WORK_PER_OPTIMIZER_PASS,
        )

        total_iterations = optimizer_config.candidate_count * optimizer_config.iterations_per_candidate
        iteration_work, per_proposal_work = pcb_mcp._placement_iteration_geometry_work_per_optimizer_pass(
            normalized_problem,
            optimizer_config,
            total_iterations,
        )
        self.assertGreater(per_proposal_work, pcb_mcp.MAX_PLACEMENT_GEOMETRY_WORK_PER_PROPOSAL)
        self.assertGreater(iteration_work, 6_000_000_000)
        self.assertGreater(
            iteration_work * pcb_mcp.OPTIMIZER_PIPELINE_PASS_COUNT,
            12_000_000_000,
        )

        arguments = {
            "input_path": "local/board-challenges/analysis/sa-custom-pad-pair-budget.json",
            "input_sha256": hashlib.sha256(problem.read_bytes()).hexdigest(),
            "experiment_id": "mcp-sa-custom-pad-pair-budget",
            "hypothesis": "Bound repeated simulated-annealing custom-copper vertex-pair checks.",
        }
        with patch("tools.placement_pipeline.run_pipeline") as run_pipeline:
            with self.assertRaisesRegex(pcb_mcp.ToolError, "per-proposal geometry work limit"):
                self.server.call_tool({"name": "pcb_placement_run", "arguments": arguments})
        run_pipeline.assert_not_called()

    def test_placement_geometry_budget_covers_entire_hard_near_group(self):
        from dataclasses import replace
        from tests.test_placement_engine import hard_near_group_problem
        from tools.placement_engine import OptimizerConfig

        problem, _initial = hard_near_group_problem()
        config = OptimizerConfig(candidate_count=1, iterations_per_candidate=10,
                                 coordinated_move_probability=1.0)
        single_total, single_proposal = pcb_mcp._placement_iteration_geometry_work_per_optimizer_pass(
            problem, replace(config, coordinated_move_probability=0.0), 10,
        )
        group_total, group_proposal = pcb_mcp._placement_iteration_geometry_work_per_optimizer_pass(
            problem, config, 10,
        )

        self.assertEqual(group_proposal, 3 * single_proposal)
        self.assertEqual(group_total, 3 * single_total)
        self.assertEqual(group_total, 10 * group_proposal)

    def test_placement_tool_rejects_group_work_that_old_pair_bound_would_allow(self):
        from dataclasses import asdict, replace
        from tests.test_placement_engine import Relation, evidence

        analysis = self.root / "local" / "board-challenges" / "analysis"
        analysis.mkdir(parents=True)
        payload = payload_from_problem()
        relation = Relation(
            "all-components-near", "near",
            tuple(component["component_id"] for component in payload["components"]),
            100.0, True, "user", evidence("user", "near-group-budget-fixture"),
        )
        payload["constraints"]["relations"] = [asdict(relation)]
        payload["optimizer"]["coordinated_move_probability"] = 1.0
        path = analysis / "coordinated-group-budget.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        problem, config = read_problem(path)
        _old_total, pair_proposal = pcb_mcp._placement_iteration_geometry_work_per_optimizer_pass(
            replace(problem, relations=()), config, 2,
        )
        _new_total, group_proposal = pcb_mcp._placement_iteration_geometry_work_per_optimizer_pass(
            problem, config, 2,
        )
        self.assertGreater(group_proposal, pair_proposal)
        arguments = {
            "input_path": "local/board-challenges/analysis/coordinated-group-budget.json",
            "input_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "experiment_id": "mcp-coordinated-group-budget",
            "hypothesis": "Account for every member of an atomic hard-near group proposal.",
        }

        with patch.object(pcb_mcp, "MAX_PLACEMENT_GEOMETRY_WORK_PER_PROPOSAL", pair_proposal), patch(
            "tools.placement_pipeline.run_pipeline"
        ) as run_pipeline:
            with self.assertRaisesRegex(pcb_mcp.ToolError, "per-proposal geometry work limit"):
                self.server.call_tool({"name": "pcb_placement_run", "arguments": arguments})
        run_pipeline.assert_not_called()

    def _relation_budget_payload(self, member_count=4, relation_count=1, *, hard=True, kind="near"):
        payload = payload_from_problem()
        geometry = payload["geometries"][0]
        for pad in geometry["pads"]:
            pad["net_id"] = None
        component = payload["components"][0]
        payload["components"] = [
            {**component, "component_id": f"component-{index:03d}", "reference": f"U{index + 1}",
             "allowed_rotations": [0], "functional_labels": []}
            for index in range(member_count)
        ]
        payload["geometries"] = [geometry]
        payload["nets"] = []
        payload["board_outline_mm"] = [[0, 0], [160, 0], [160, 160], [0, 160]]
        payload["constraints"]["relations"] = [
            {"relation_id": f"repeated-rule-{index:03d}", "kind": kind,
             "components": [row["component_id"] for row in payload["components"]],
             "maximum_distance_mm": 1000.0, "hard": hard, "status": "observed",
             "evidence": payload["outline_evidence"]}
            for index in range(relation_count)
        ]
        payload["optimizer"].update(initial_grid_step_mm=20.0, coordinated_move_probability=0.0)
        return payload

    def _write_relation_budget_input(self, name, payload):
        analysis = self.root / "local" / "board-challenges" / "analysis"
        analysis.mkdir(parents=True, exist_ok=True)
        path = analysis / f"{name}.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path, {
            "input_path": f"local/board-challenges/analysis/{name}.json",
            "input_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "experiment_id": f"mcp-{name}".lower().replace("_", "-"),
            "hypothesis": "Bound relation arity and each declared rule before optimizer execution.",
        }

    def test_relation_budget_covers_measured_hard_and_soft_pair_kernels(self):
        from tools.placement_engine import Pose, _hard_relation_violations, score_candidate
        import math

        for hard in (True, False):
            with self.subTest(hard=hard):
                path, _arguments = self._write_relation_budget_input(
                    f"measured-pairs-{hard}", self._relation_budget_payload(64, hard=hard),
                )
                problem, config = read_problem(path)
                poses = {row.component_id: Pose(index, 10, 0, "top")
                         for index, row in enumerate(problem.components)}
                with patch("tools.placement_engine.math.hypot", wraps=math.hypot) as distance:
                    if hard:
                        _hard_relation_violations(problem, poses, set(poses))
                    else:
                        score_candidate(problem, poses, config, check_hard_constraints=False)
                self.assertEqual(distance.call_count, 64 * 63 // 2)
                proposal, full_score = pcb_mcp._placement_relation_work_per_proposal_and_full_score(
                    problem, config,
                )
                self.assertGreaterEqual(proposal, distance.call_count)
                self.assertGreaterEqual(full_score, distance.call_count)

    def test_initial_grid_budget_covers_partial_hard_near_pair_checks(self):
        from dataclasses import replace
        from tools.placement_engine import Pose, _single_pose_violations
        import math

        member_count = 64
        path, _arguments = self._write_relation_budget_input(
            "initial-prefix-pairs", self._relation_budget_payload(member_count),
        )
        problem, config = read_problem(path)
        without_relation = replace(problem, relations=())
        component = problem.components[-1]
        proposal = Pose(80, 40, 0, "top")
        hypot = math.hypot
        for prefix_size in (2, 32, 64):
            with self.subTest(prefix_size=prefix_size):
                placed = {
                    row.component_id: Pose(index + 5, 10, 0, "top")
                    for index, row in enumerate(problem.components[:prefix_size - 1])
                }
                _single_pose_violations(without_relation, component, proposal, placed, {}, 0)
                counts = []
                for model in (without_relation, problem):
                    with patch("tools.placement_engine.math.hypot", wraps=hypot) as distance:
                        _single_pose_violations(model, component, proposal, placed, {}, 0)
                    counts.append(distance.call_count)
                pair_checks = counts[1] - counts[0]
                self.assertEqual(pair_checks, prefix_size * (prefix_size - 1) // 2)
                self.assertLessEqual(pair_checks, member_count * member_count)

        baseline = pcb_mcp._placement_initial_grid_work(without_relation, config)
        related = pcb_mcp._placement_initial_grid_work(problem, config)
        pose_count = related[1]
        # One declaration scan plus the existing r^2 allowance is charged for
        # every sampled pose of every member, including incomplete prefixes.
        per_candidate_increment = member_count * pose_count * (1 + member_count * member_count)
        self.assertEqual(related[3] - baseline[3], per_candidate_increment)
        self.assertEqual(related[0] - baseline[0], config.candidate_count * per_candidate_increment)

    def test_relation_budget_keeps_repeated_rules_and_counts_entire_movable_group(self):
        from dataclasses import replace
        from tools.placement_engine import Pose

        path, _arguments = self._write_relation_budget_input("group-relations", self._relation_budget_payload())
        problem, config = read_problem(path)
        relation = problem.relations[0]
        single, full_score = pcb_mcp._placement_relation_work_per_proposal_and_full_score(problem, config)
        grouped, grouped_full = pcb_mcp._placement_relation_work_per_proposal_and_full_score(
            problem, replace(config, coordinated_move_probability=1.0),
        )
        self.assertGreater(grouped, single)
        self.assertEqual(grouped_full, full_score)
        for probability in (0.0, 1.0):
            configuration = replace(config, coordinated_move_probability=probability)
            baseline = pcb_mcp._placement_relation_work_per_proposal_and_full_score(problem, configuration)
            repeated = replace(problem, relations=tuple(
                replace(relation, relation_id=f"same-members-{index}") for index in range(512)
            ))
            repeated.validate()
            actual = pcb_mcp._placement_relation_work_per_proposal_and_full_score(repeated, configuration)
            self.assertEqual(actual, tuple(value * 512 for value in baseline))
        locked = replace(problem, components=(
            replace(problem.components[0], locked=True, fixed_pose=Pose(2, 2, 0, "top")),
            *problem.components[1:],
        ))
        locked_work, locked_full = pcb_mcp._placement_relation_work_per_proposal_and_full_score(
            locked, replace(config, coordinated_move_probability=1.0),
        )
        self.assertGreater(locked_work, 0)
        self.assertLess(locked_work, grouped)
        self.assertEqual(locked_full, full_score)
        all_locked = replace(problem, components=tuple(
            replace(row, locked=True, fixed_pose=Pose(index, 2, 0, "top"))
            for index, row in enumerate(problem.components)
        ))
        self.assertEqual(pcb_mcp._placement_relation_work_per_proposal_and_full_score(all_locked, config),
                         (0, full_score))

    def test_relation_budget_accounts_for_soft_pad_products_and_same_side_scans(self):
        from dataclasses import replace
        from tools.placement_engine import Net

        path, _arguments = self._write_relation_budget_input("soft-relations", self._relation_budget_payload(hard=False))
        problem, config = read_problem(path)
        relation = problem.relations[0]
        center_work = pcb_mcp._placement_relation_work_per_proposal_and_full_score(problem, config)
        endpoints = tuple((row.component_id, pad.primitive_id) for row in problem.components
                          for pad in problem.geometries[row.geometry_id].pads)
        pad_relation = replace(relation, pad_groups=(endpoints[:4], endpoints[4:]), supporting_net_ids=("shared",))
        pad_problem = replace(problem, relations=(pad_relation,),
            geometries={key: replace(geometry, pads=tuple(replace(pad, net_id="shared") for pad in geometry.pads))
                        for key, geometry in problem.geometries.items()},
            nets=(Net("shared", endpoints, 1.0, "observed", relation.evidence),))
        pad_problem.validate()
        pad_work = pcb_mcp._placement_relation_work_per_proposal_and_full_score(
            pad_problem, config,
        )
        self.assertGreater(pad_work[1], center_work[1])
        self.assertGreaterEqual(pad_work[1], 4 * 4)
        self.assertEqual(pad_work, pcb_mcp._placement_relation_work_per_proposal_and_full_score(
            pad_problem, replace(config, relation_weight=0.0),
        ))
        unknown_soft = replace(relation, status="unknown",
                               evidence=replace(relation.evidence, status="unknown"))
        self.assertEqual(center_work, pcb_mcp._placement_relation_work_per_proposal_and_full_score(
            replace(problem, relations=(unknown_soft,)), config,
        ))
        side_work = pcb_mcp._placement_relation_work_per_proposal_and_full_score(
            replace(problem, relations=(replace(relation, kind="same_side"),)), config,
        )
        self.assertGreater(side_work[1], 2 * len(problem.components))
        self.assertLess(side_work[1], center_work[1])

    def test_placement_tool_rejects_high_arity_or_repeated_relations_at_existing_budget(self):
        cases = (
            ("hard-many-members", 64, 1, True, "near", 0.0),
            ("soft-many-members", 64, 1, False, "near", 0.0),
            ("hard-many-rules", 2, 512, True, "near", 0.0),
            ("soft-many-rules", 2, 512, False, "near", 0.0),
            ("hard-side-many-rules", 2, 512, True, "same_side", 0.0),
            ("soft-side-many-rules", 2, 512, False, "same_side", 0.0),
            ("hard-group-work", 64, 1, True, "near", 1.0),
        )
        for name, members, count, hard, kind, probability in cases:
            with self.subTest(case=name):
                payload = self._relation_budget_payload(members, count, hard=hard, kind=kind)
                payload["optimizer"].update(iterations_per_candidate=2000,
                                            coordinated_move_probability=probability)
                _path, arguments = self._write_relation_budget_input(name, payload)
                with patch("tools.placement_pipeline.run_pipeline") as run_pipeline:
                    with self.assertRaisesRegex(pcb_mcp.ToolError, "MCP compute budget"):
                        self.server.call_tool({"name": "pcb_placement_run", "arguments": arguments})
                run_pipeline.assert_not_called()

    def test_placement_tool_still_admits_normal_small_relations(self):
        for hard in (True, False):
            for kind in ("near", "same_side"):
                with self.subTest(hard=hard, kind=kind):
                    payload = self._relation_budget_payload(4, 2, hard=hard, kind=kind)
                    payload["optimizer"].update(iterations_per_candidate=40, coordinated_move_probability=1.0)
                    _path, arguments = self._write_relation_budget_input(f"normal-{hard}-{kind}", payload)
                    pipeline_result = {"status": "pipeline_complete", "candidate_count": 1,
                                       "hard_feasible_candidate_count": 0}
                    with patch("tools.placement_pipeline.run_pipeline", return_value=pipeline_result) as run_pipeline:
                        result = self.server.call_tool({"name": "pcb_placement_run", "arguments": arguments})["structuredContent"]
                    run_pipeline.assert_called_once()
                    self.assertFalse(result["eda_called"])
                    self.assertEqual(result["candidate_count"], 1)

    def test_relation_budget_still_counts_full_scores_when_every_component_is_locked(self):
        payload = self._relation_budget_payload(64, 512)
        for index, component in enumerate(payload["components"]):
            component.update(locked=True, fixed_pose={
                "x_mm": 1.0 + (index % 8) * 20, "y_mm": 1.0 + (index // 8) * 20,
                "rotation": 0, "side": "top",
            })
        payload["optimizer"].update(iterations_per_candidate=1)
        path, arguments = self._write_relation_budget_input("locked-full-scores", payload)
        problem, config = read_problem(path)
        proposal_work, full_score_work = pcb_mcp._placement_relation_work_per_proposal_and_full_score(problem, config)
        self.assertEqual(proposal_work, 0)
        self.assertGreater(full_score_work, 512 * 64 * 63 // 2)

        with patch("tools.placement_pipeline.run_pipeline") as run_pipeline:
            with self.assertRaisesRegex(pcb_mcp.ToolError, "MCP compute budget"):
                self.server.call_tool({"name": "pcb_placement_run", "arguments": arguments})
        run_pipeline.assert_not_called()

    def test_relation_free_input_keeps_existing_iteration_limit_admission(self):
        payload = payload_from_problem()
        payload["optimizer"]["iterations_per_candidate"] = pcb_mcp.MAX_PLACEMENT_TOTAL_ITERATIONS
        path, arguments = self._write_relation_budget_input("relation-free-max-iterations", payload)
        problem, config = read_problem(path)
        self.assertEqual(pcb_mcp._placement_relation_work_per_proposal_and_full_score(problem, config), (0, 0))
        with patch("tools.placement_pipeline.run_pipeline", return_value={"status": "pipeline_complete"}) as run_pipeline:
            self.server.call_tool({"name": "pcb_placement_run", "arguments": arguments})
        run_pipeline.assert_called_once()

    def test_optimizer_pipeline_pass_count_covers_generation_and_origin_replay(self):
        self.assertEqual(pcb_mcp.OPTIMIZER_PIPELINE_PASS_COUNT, 2)
        self.assertEqual(
            pcb_mcp.MAX_PLACEMENT_INITIAL_GRID_WORK_PER_OPTIMIZER_PASS
            * pcb_mcp.OPTIMIZER_PIPELINE_PASS_COUNT,
            220_000_000_000,
        )
        self.assertEqual(
            pcb_mcp.MAX_PLACEMENT_ITERATION_GEOMETRY_WORK_PER_OPTIMIZER_PASS
            * pcb_mcp.OPTIMIZER_PIPELINE_PASS_COUNT,
            34_000_000_000,
        )
        self.assertEqual(
            pcb_mcp.MAX_PLACEMENT_ITERATION_WORK_PER_OPTIMIZER_PASS
            * pcb_mcp.OPTIMIZER_PIPELINE_PASS_COUNT,
            10_400_000,
        )

    def test_placement_tool_rejects_path_escape_and_pose_override(self):
        base = {
            "input_path": "local/board-challenges/analysis/problem.json",
            "input_sha256": "a" * 64,
            "experiment_id": "mcp-layout-check",
            "hypothesis": "Reject unsafe arguments before execution.",
        }

        with self.assertRaises(pcb_mcp.ToolError):
            self.server.call_tool({"name": "pcb_placement_run", "arguments": {
                **base,
                "poses": {"U1": {"x": 1, "y": 2}},
            }})
        with self.assertRaises(pcb_mcp.ToolError):
            self.server.call_tool({"name": "pcb_placement_run", "arguments": {
                **base,
                "input_path": "local/board-challenges/analysis/../../outside.json",
            }})
        with self.assertRaises(pcb_mcp.ToolError):
            self.server.call_tool({"name": "pcb_placement_run", "arguments": {
                **base,
                "input_path": "local/board-challenges/analysis/nested/problem.json",
            }})
        analysis = self.root / "local" / "board-challenges" / "analysis"
        with patch.object(self.server, "_is_link", side_effect=lambda path: Path(path) == analysis):
            with self.assertRaisesRegex(pcb_mcp.ToolError, "symbolic links"):
                self.server.call_tool({"name": "pcb_placement_run", "arguments": base})

    def test_placement_tool_rejects_oversized_model_with_small_iteration_budget(self):
        analysis = self.root / "local" / "board-challenges" / "analysis"
        analysis.mkdir(parents=True)
        payload = payload_from_problem()
        payload["components"] *= pcb_mcp.MAX_PLACEMENT_COMPONENTS + 1
        payload["optimizer"].update(candidate_count=1, iterations_per_candidate=1)
        problem = analysis / "oversized-model.json"
        problem.write_text(json.dumps(payload), encoding="utf-8")
        arguments = {
            "input_path": "local/board-challenges/analysis/oversized-model.json",
            "input_sha256": hashlib.sha256(problem.read_bytes()).hexdigest(),
            "experiment_id": "mcp-layout-model-limit",
            "hypothesis": "Reject oversized models before optimizer work begins.",
        }

        with patch("tools.placement_pipeline.run_pipeline") as run_pipeline:
            with self.assertRaisesRegex(pcb_mcp.ToolError, "components"):
                self.server.call_tool({"name": "pcb_placement_run", "arguments": arguments})

        run_pipeline.assert_not_called()

    def test_placement_tool_bounds_board_outline_before_geometry_validation(self):
        analysis = self.root / "local" / "board-challenges" / "analysis"
        analysis.mkdir(parents=True)
        payload = payload_from_problem()
        payload["board_outline_mm"] = [[float(index), 0.0] for index in range(257)]
        payload["optimizer"].update(candidate_count=1, iterations_per_candidate=1)
        problem = analysis / "large-outline.json"
        problem.write_text(json.dumps(payload), encoding="utf-8")
        arguments = {
            "input_path": "local/board-challenges/analysis/large-outline.json",
            "input_sha256": hashlib.sha256(problem.read_bytes()).hexdigest(),
            "experiment_id": "mcp-layout-outline-limit",
            "hypothesis": "Reject a large outline before quadratic polygon validation.",
        }

        with patch("tools.placement_pipeline.run_pipeline") as run_pipeline:
            with self.assertRaisesRegex(pcb_mcp.ToolError, "256-vertex"):
                self.server.call_tool({"name": "pcb_placement_run", "arguments": arguments})

        run_pipeline.assert_not_called()

    def test_placement_tool_bounds_relation_pad_group_pair_work(self):
        analysis = self.root / "local" / "board-challenges" / "analysis"
        analysis.mkdir(parents=True)
        payload = payload_from_problem()
        payload["constraints"]["relations"] = [{
            "pad_groups": [
                [["U1", str(index)] for index in range(182)],
                [["C1", str(index)] for index in range(182)],
            ],
        }]
        payload["optimizer"].update(candidate_count=1, iterations_per_candidate=1)
        problem = analysis / "large-pad-groups.json"
        problem.write_text(json.dumps(payload), encoding="utf-8")
        arguments = {
            "input_path": "local/board-challenges/analysis/large-pad-groups.json",
            "input_sha256": hashlib.sha256(problem.read_bytes()).hexdigest(),
            "experiment_id": "mcp-layout-pad-groups-limit",
            "hypothesis": "Bound the Cartesian work in Pad-anchored relations.",
        }

        with patch("tools.placement_pipeline.run_pipeline") as run_pipeline:
            with self.assertRaisesRegex(pcb_mcp.ToolError, "pad_group_pair_work"):
                self.server.call_tool({"name": "pcb_placement_run", "arguments": arguments})

        run_pipeline.assert_not_called()

    def test_local_epro2_import_tool_dispatches_only_the_explicit_live_session(self):
        service=Mock()
        service.import_local_epro2.return_value={"status":"precondition_failed_no_project_created","retry_allowed":True}
        self.server._drawing_service=service
        response=self.server.dispatch({"jsonrpc":"2.0","id":9,"method":"tools/call",
            "params":{"name":"pcb_eda_import_local_epro2","arguments":{"session_id":"session-local"}}})
        service.import_local_epro2.assert_called_once_with("session-local")
        self.assertIn("precondition_failed_no_project_created",response["result"]["content"][0]["text"])

    def test_public_local_epro2_import_tool_dispatches_exact_source_registry_identity(self):
        service=Mock()
        service.import_local_public_epro2.return_value={"status":"precondition_failed_no_project_created",
            "source_id":"case-openemg-pro-epro2-artifact","local_only":True,"cloud_upload":False}
        self.server._drawing_service=service

        response=self.server.dispatch({"jsonrpc":"2.0","id":20,"method":"tools/call",
            "params":{"name":"pcb_eda_import_public_project_local","arguments":{
                "session_id":"blank-local-session","source_id":"case-openemg-pro-epro2-artifact"}}})

        service.import_local_public_epro2.assert_called_once_with(
            "blank-local-session","case-openemg-pro-epro2-artifact"
        )
        self.assertIn("precondition_failed_no_project_created",response["result"]["content"][0]["text"])

    def test_rp2040_offline_kicad_import_tool_dispatches_only_explicit_session(self):
        service=Mock()
        service.import_local_rp2040_kicad.return_value={
            "status":"precondition_failed_no_project_created","retry_allowed":True,
            "local_only":True,"cloud_upload":False,
        }
        self.server._drawing_service=service

        response=self.server.dispatch({"jsonrpc":"2.0","id":21,"method":"tools/call",
            "params":{"name":"pcb_eda_import_rp2040_local_kicad","arguments":{
                "session_id":"offline-pro-session"}}})

        service.import_local_rp2040_kicad.assert_called_once_with("offline-pro-session")
        self.assertIn("precondition_failed_no_project_created",response["result"]["content"][0]["text"])

    def test_native_schematic_netlist_capture_persists_identity_bound_receipt(self):
        snapshot_directory = self.root / "local" / "eda-snapshots"
        snapshot_directory.mkdir(parents=True)
        temporary_path = snapshot_directory / "attempt.netlist"
        netlist_bytes = b'{"projectId":"project-1","components":{}}'
        temporary_path.write_bytes(netlist_bytes)
        netlist_digest = hashlib.sha256(netlist_bytes).hexdigest()
        result = {
            "value": {
                "ok": True,
                "kind": "schematic",
                "project_uuid": "project-1",
                "document_uuid": "page-1",
                "pcb_uuid": "pcb-1",
                "schematic_uuid": "schematic-1",
                "units": "10mil",
                "source_document_sha256": "a" * 64,
                "captured_at_utc": "2026-11-28T00:00:00.000Z",
                "editor_version": "4.1.100",
                "native_netlist": {
                    "format": "JLCEDA",
                    "sha256": netlist_digest,
                    "bytes": len(netlist_bytes),
                    "artifact_path": str(temporary_path),
                },
            },
            "evidence": {"script_sha256": "b" * 64},
        }

        saved = self.server._save_netlist(result, temporary_path)

        metadata = saved["value"]["native_netlist"]
        netlist_path = self.root / metadata["local_path"]
        receipt_path = self.root / metadata["capture_receipt"]["local_path"]
        self.assertTrue(netlist_path.is_file())
        self.assertTrue(receipt_path.is_file())
        self.assertEqual(hashlib.sha256(netlist_path.read_bytes()).hexdigest(), netlist_digest)
        self.assertEqual(
            hashlib.sha256(receipt_path.read_bytes()).hexdigest(),
            metadata["capture_receipt"]["sha256"],
        )
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        self.assertEqual(receipt["project_uuid"], "project-1")
        self.assertEqual(receipt["document_uuid"], "page-1")
        self.assertEqual(receipt["native_netlist"]["sha256"], netlist_digest)

    def test_import_diagnostics_requires_exact_project_and_forwards_no_search_terms(self):
        calls=[]
        client=Mock()
        def invoke(action,session_id,args,**kwargs):
            calls.append((action,session_id,args,kwargs))
            if action=="inspect_project":
                return {"status":"observed","value":{"ok":True,"project":{"uuid":"project-exact"}}}
            return {"status":"observed","value":{"ok":True,"read_only":True,"entries":[]}}
        client.invoke_script.side_effect=invoke
        self.server._eda_client=client

        reply=self.server.dispatch({"jsonrpc":"2.0","id":17,"method":"tools/call",
            "params":{"name":"pcb_eda_import_diagnostics","arguments":{
                "session_id":"session-exact","expected_project_uuid":"project-exact"}}})

        self.assertEqual([item[0] for item in calls],["inspect_project","inspect_import_diagnostics"])
        self.assertEqual(calls[0][2],{"expected_project_uuid":"project-exact"})
        self.assertEqual(calls[1][2],{})
        self.assertIn("read_only",reply["result"]["content"][0]["text"])

    def test_import_diagnostics_stops_when_project_identity_does_not_match(self):
        calls=[]
        client=Mock()
        def invoke(action,session_id,args,**kwargs):
            calls.append(action)
            return {"status":"observed","value":{"ok":True,"project":{"uuid":"other-project"}}}
        client.invoke_script.side_effect=invoke
        self.server._eda_client=client

        reply=self.server.dispatch({"jsonrpc":"2.0","id":18,"method":"tools/call",
            "params":{"name":"pcb_eda_import_diagnostics","arguments":{
                "session_id":"session-exact","expected_project_uuid":"project-exact"}}})

        self.assertEqual(calls,["inspect_project"])
        self.assertIn("target_mismatch",reply["result"]["content"][0]["text"])

    def test_import_diagnostics_stops_on_malformed_project_readback(self):
        client=Mock()
        client.invoke_script.return_value={"status":"observed","value":{"ok":True,"project":None}}
        self.server._eda_client=client

        reply=self.server.dispatch({"jsonrpc":"2.0","id":19,"method":"tools/call",
            "params":{"name":"pcb_eda_import_diagnostics","arguments":{
                "session_id":"session-exact","expected_project_uuid":"project-exact"}}})

        client.invoke_script.assert_called_once_with(
            "inspect_project","session-exact",{"expected_project_uuid":"project-exact"},
            backend="cli",timeout_seconds=30
        )
        self.assertIn("target_mismatch",reply["result"]["content"][0]["text"])

    def test_cloud_epro2_import_tool_dispatches_a_named_new_project(self):
        service=Mock()
        service.import_cloud_epro2.return_value={"status":"reference_project_imported","project_uuid":"project-id",
            "project_slug":"pcb-g0-epro2-20261126","cloud_upload":True}
        self.server._drawing_service=service
        response=self.server.dispatch({"jsonrpc":"2.0","id":10,"method":"tools/call",
            "params":{"name":"pcb_eda_import_cloud_epro2","arguments":{"session_id":"session-local",
                "project_slug":"pcb-g0-epro2-20261126","project_friendly_name":"PCB G0 EPRO2 test 2026-11-26"}}})
        service.import_cloud_epro2.assert_called_once_with("session-local","pcb-g0-epro2-20261126",
            "PCB G0 EPRO2 test 2026-11-26")
        self.assertIn("project-id",response["result"]["content"][0]["text"])

    def test_recovered_schematic_import_tool_dispatches_exact_attempt_identity(self):
        service=Mock()
        service.resume_recovered_schematic_import.return_value={"status":"g0_imported_pending_independent_reopen",
            "copy_id":"copy-id","creation_id":"creation-id","retry_allowed":False}
        self.server._drawing_service=service
        response=self.server.dispatch({"jsonrpc":"2.0","id":11,"method":"tools/call",
            "params":{"name":"pcb_eda_resume_recovered_schematic_import","arguments":{
                "copy_id":"a"*32,"creation_id":"b"*32}}})
        service.resume_recovered_schematic_import.assert_called_once_with(copy_id="a"*32,creation_id="b"*32)
        self.assertIn("g0_imported_pending_independent_reopen",response["result"]["content"][0]["text"])

    def test_schematic_only_pcb_creation_tool_dispatches_exact_document_identities(self):
        service=Mock()
        service.create_empty_pcb_for_schematic_only_board.return_value={
            "status":"empty_schematic_pcb_created","copy_id":"a"*32,"pcb_uuid":"b"*16,
            "inventory":{"component_count":0,"net_count":0,"track_count":0,"via_count":0,"outline_count":0}}
        self.server._drawing_service=service
        response=self.server.dispatch({"jsonrpc":"2.0","id":12,"method":"tools/call",
            "params":{"name":"pcb_eda_create_empty_pcb_for_schematic_only_board","arguments":{
                "copy_id":"a"*32,"board_name":"Board1","schematic_uuid":"c"*16,"page_uuid":"d"*16}}})
        service.create_empty_pcb_for_schematic_only_board.assert_called_once_with(
            "a"*32,"Board1","c"*16,"d"*16)
        self.assertIn("empty_schematic_pcb_created",response["result"]["content"][0]["text"])

    def test_codex_plugin_package_and_local_marketplace_agree(self):
        plugin = json.loads((ROOT / ".codex-plugin" / "plugin.json").read_text(encoding="utf-8"))
        mcp_manifest = json.loads((ROOT / ".mcp.json").read_text(encoding="utf-8"))
        marketplace = json.loads((ROOT / ".agents" / "plugins" / "marketplace.json").read_text(encoding="utf-8"))
        config = (ROOT / ".codex" / "config.toml").read_text(encoding="utf-8")
        self.assertEqual(plugin["name"], "pcb")
        self.assertTrue((ROOT / plugin["skills"] / "pcb" / "SKILL.md").is_file())
        self.assertEqual(plugin["mcpServers"], "./.mcp.json")
        self.assertEqual(set(mcp_manifest["mcpServers"]["pcb"]["enabled_tools"]),
                         {tool["name"] for tool in pcb_mcp.PcbMcpServer(ROOT).tool_catalog()})
        windows = mcp_manifest["mcpServers"]["windows_control"]
        self.assertEqual(windows["command"], "python")
        self.assertEqual(windows["args"], ["tools/windows_mcp_launcher.py"])
        self.assertFalse(any(name in windows["enabled_tools"] for name in ("PowerShell", "Registry", "FileSystem", "Process")))
        self.assertEqual(windows["env"]["ANONYMIZED_TELEMETRY"], "false")
        self.assertEqual(marketplace["name"], "local-pcb")
        self.assertEqual(marketplace["plugins"][0]["name"], plugin["name"])
        self.assertEqual(marketplace["plugins"][0]["source"]["path"], "./")
        self.assertIn('[plugins."pcb@local-pcb"]', config)
        self.assertIn("enabled = true", config)
        self.assertNotIn("[mcp_servers.pcb]", config)

    def test_notification_returns_no_message(self):
        self.assertIsNone(self.server.dispatch({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        self.assertTrue(self.server.initialized)

    def test_unknown_method_and_invalid_request(self):
        result = self.server.dispatch({"jsonrpc": "2.0", "id": 8, "method": "not/a/method"})
        self.assertEqual(result["error"]["code"], -32601)
        result = self.server.dispatch([{"jsonrpc": "2.0", "id": 1, "method": "ping"}])
        self.assertEqual(result["error"]["code"], -32600)

    def test_search_call_returns_structured_and_text_content(self):
        result = self.server.dispatch({
            "jsonrpc": "2.0", "id": 3, "method": "tools/call",
            "params": {"name": "pcb_search", "arguments": {"query": "四层 回流", "limit": 1}},
        })["result"]
        self.assertFalse(result.get("isError", False))
        self.assertEqual(result["structuredContent"]["count"], 1)
        self.assertEqual(result["content"][0]["type"], "text")

    def test_source_call_contains_citation_but_not_local_path(self):
        result = self.server.dispatch({
            "jsonrpc": "2.0", "id": 4, "method": "tools/call",
            "params": {"name": "pcb_sources", "arguments": {"query": "CLI"}},
        })["result"]["structuredContent"]
        source = result["sources"][0]
        self.assertEqual(source["url"], "https://example.org/cli")
        self.assertNotIn("local_path", source)

    def test_private_case_search_has_bounded_line_citations(self):
        guide = self.root / "local" / "board-case" / "learning-guide.md"
        guide.parent.mkdir(parents=True)
        guide.write_text("# 四层板经验\n\n四层板的内层分配和回流路径需要结合板厂叠层核实。\n\nUSB阻抗必须根据指定叠层计算。\n", encoding="utf-8")
        result = self.server.dispatch({
            "jsonrpc": "2.0", "id": 7, "method": "tools/call",
            "params": {"name": "pcb_case_search", "arguments": {"query": "USB阻抗", "limit": 2}},
        })["result"]["structuredContent"]
        self.assertEqual(result["results"][0]["path"], "local/board-case/learning-guide.md")
        self.assertEqual(result["results"][0]["line"], 5)
        self.assertIn("private local", result["scope"])

    def test_case_search_missing_guide_and_arbitrary_path_fail_closed(self):
        missing = self.server.dispatch({
            "jsonrpc": "2.0", "id": 8, "method": "tools/call",
            "params": {"name": "pcb_case_search", "arguments": {"query": "回流"}},
        })["result"]
        self.assertTrue(missing["isError"])
        self.assertIn("No private", missing["content"][0]["text"])
        external_path = self.server.dispatch({
            "jsonrpc": "2.0", "id": 9, "method": "tools/call",
            "params": {"name": "pcb_case_search", "arguments": {"query": "回流", "path": "C:/secret.md"}},
        })["result"]
        self.assertTrue(external_path["isError"])
        self.assertNotIn("C:/secret", external_path["content"][0]["text"])

    def test_case_search_rejects_linked_ancestor_before_opening_file(self):
        guide = self.root / "local" / "board-case" / "learning-guide.md"
        guide.parent.mkdir(parents=True)
        guide.write_text("# Local\nUSB input data", encoding="utf-8")
        original = Path.is_symlink

        def fake_link(node):
            return node == self.root / "local" or original(node)

        with patch.object(Path, "is_symlink", fake_link):
            with self.assertRaises(pcb_mcp.ToolError):
                self.server._case_search({"query": "USB"})

    def test_case_search_quotes_matching_rows_inside_long_tables(self):
        guide = self.root / "local" / "board-case" / "learning-guide.md"
        guide.parent.mkdir(parents=True)
        rows = ["| unrelated history | " + "x" * 80 + " |" for _ in range(30)]
        rows.append("| USB | historical width cannot be reused as a new design default |")
        guide.write_text("\n".join(rows), encoding="utf-8")
        result = self.server._case_search({"query": "USB"})
        self.assertIn("USB", result["results"][0]["excerpt"])
        self.assertIn("cannot be reused", result["results"][0]["excerpt"])
        self.assertEqual(result["results"][0]["line"], 31)

    def test_case_search_keeps_part_heading_with_specific_rule_row(self):
        guide = self.root / "local" / "board-case" / "learning-guide.md"
        guide.parent.mkdir(parents=True)
        guide.write_text(
            "# Sensor A123\n\n| Rule | Evidence |\n|---|---|\n"
            "| no current carrying traces below sensor | PDF p.5 |\n"
            "| operating voltage | PDF p.4 |\n\n"
            "# Source metadata\n\nA123 A123 A123 supplier URL.\n",
            encoding="utf-8",
        )
        result = self.server._case_search({"query": "A123 current", "limit": 1})
        self.assertIn("current carrying", result["results"][0]["excerpt"])
        self.assertIn("Sensor A123", result["results"][0]["section"])
        self.assertEqual(result["results"][0]["line"], 5)

    def test_case_search_cites_the_matching_numbered_item(self):
        guide = self.root / "local" / "board-case" / "learning-guide.md"
        guide.parent.mkdir(parents=True)
        guide.write_text(
            "# Charger A123\n\n1. unrelated description.\n2. VDD capacitor values conflict; review both PDF pages.\n",
            encoding="utf-8",
        )
        result = self.server._case_search({"query": "A123 VDD conflict", "limit": 1})
        self.assertIn("VDD capacitor values conflict", result["results"][0]["excerpt"])
        self.assertEqual(result["results"][0]["line"], 4)

    def test_invalid_tool_arguments_fail_as_tool_error(self):
        result = self.server.dispatch({
            "jsonrpc": "2.0", "id": 5, "method": "tools/call",
            "params": {"name": "pcb_search", "arguments": {"query": "x", "path": "C:/secret"}},
        })["result"]
        self.assertTrue(result["isError"])
        self.assertNotIn("C:/secret", result["content"][0]["text"])

    def test_inspection_rejects_paths_outside_root_and_symlinks(self):
        for value in ("../outside.epro2", "C:\\secret.epro2", "/etc/passwd.epro2", "tools/pcb.py"):
            with self.subTest(value=value):
                with self.assertRaises(pcb_mcp.ToolError):
                    self.server._resolve_archive(value)
        secret = self.root.parent / (self.root.name + "-secret.epro2")
        secret.write_bytes(b"secret")
        self.addCleanup(lambda: secret.unlink(missing_ok=True))
        link = self.root / "outside.epro2"
        try:
            link.symlink_to(secret)
        except (OSError, NotImplementedError):
            self.skipTest("Symlinks are unavailable in this environment")
        with self.assertRaises(pcb_mcp.ToolError):
            self.server._resolve_archive("outside.epro2")

    def test_archive_without_reader_fails_closed(self):
        archive = self.root / "sample.epro2"
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("project2.json", "{}")
        result = self.server.dispatch({
            "jsonrpc": "2.0", "id": 6, "method": "tools/call",
            "params": {"name": "pcb_inspect_local_project", "arguments": {"path": archive.name}},
        })["result"]
        self.assertTrue(result["isError"])
        self.assertIn("parser", result["content"][0]["text"].lower())

    def _board_archive(self, *, pad_count=3, component_count=2):
        (self.root / "tools" / "epro2.py").write_bytes((ROOT / "tools" / "epro2.py").read_bytes())
        rows = []
        ticket = 0

        def record(kind, identifier, body):
            nonlocal ticket
            ticket += 1
            header = {"type": kind, "ticket": ticket}
            if identifier is not None:
                header["id"] = identifier
            rows.append(json.dumps(header, ensure_ascii=False) + "||" + json.dumps(body, ensure_ascii=False) + "|")

        def head(kind, uuid):
            record("DOCHEAD", None, {"docType": kind, "uuid": uuid, "client": "fixture-client", "editVersion": "4.1.105"})

        head("DEVICE", "device-1")
        record("META", "META", {"title": "Test MCU", "attributes": {"Footprint": "footprint-1"}})
        head("PCB", "pcb-1")
        record("META", "META", {"title": "Four layer fixture", "board": "parent-board-1"})
        record("LAYER", '["LAYER",1]', {"layerType": "TOP", "layerName": "Top", "use": True})
        record("LAYER", '["LAYER",2]', {"layerType": "BOTTOM", "layerName": "Bottom", "use": True})
        record("NET", '["NET","GND"]', {})
        record("NET", '["NET","VCC"]', {})
        for index in range(component_count):
            cid = f"component-{index + 1}"
            record("COMPONENT", cid, {"x": 10 + index, "y": 20, "angle": 90, "layerId": 1,
                                      "attrs": {"DeviceName": json.dumps({"uuid": "device-1"})}})
            record("ATTR", f"{cid}-ref", {"parentId": cid, "key": "Designator", "value": f"U{index + 1}"})
            count = pad_count if index == 0 else 1
            for pad_index in range(count):
                # Two different physical pads intentionally share logical pad number 1.
                pad_number = "1" if pad_index < 2 else str(pad_index)
                net = "GND" if pad_index != 2 or pad_count > 3 else "VCC"
                composite = json.dumps(["PAD_NET", cid, pad_number, f"physical-{pad_index + 1}"])
                record("PAD_NET", composite, {"padNet": net})
        record("LINE", "segment-1", {"netName": "GND", "layerId": 1, "width": 4.1,
                                     "startX": 10, "startY": 20, "endX": 30, "endY": 20})
        record("LINE", "segment-2", {"netName": "GND", "layerId": 2, "width": 6.7,
                                     "startX": 20, "startY": 20, "endX": 30, "endY": 20})
        record("VIA", "via-1", {"netName": "GND", "centerX": 20, "centerY": 20})
        head("PCB", "pcb-2")
        record("META", "META", {"title": "Separate fixture", "board": "parent-board-2"})
        record("LAYER", '["LAYER",1]', {"layerType": "TOP", "layerName": "Top", "use": True})
        record("NET", '["NET","GND"]', {})
        record("COMPONENT", "component-1", {"x": 999, "y": 999, "angle": 0, "layerId": 1, "attrs": {}})
        record("ATTR", "component-1-ref", {"parentId": "component-1", "key": "Designator", "value": "U1"})
        record("PAD_NET", '["PAD_NET","component-1","1","separate-physical"]', {"padNet": "GND"})
        record("LINE", "other-segment", {"netName": "GND", "layerId": 1, "width": 100,
                                         "startX": 999, "startY": 999, "endX": 998, "endY": 999})
        archive = self.root / "board.epro2"
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr("project2.json", json.dumps({"title": "Synthetic fixture", "editorVersion": "4.1.100"}))
            z.writestr("test-board.epru", "\n".join(rows) + "\n")
        return archive

    def _query(self, archive, **arguments):
        args = {"path": archive.name, "board_uuid": "pcb-1", **arguments}
        response = self.server.dispatch({"jsonrpc": "2.0", "id": 30, "method": "tools/call",
                                         "params": {"name": "pcb_query_board", "arguments": args}})["result"]
        self.assertFalse(response.get("isError"), response)
        return response["structuredContent"]

    def test_board_query_keeps_repeated_physical_pads_and_exact_source_evidence(self):
        archive = self._board_archive()
        result = self._query(archive, component_ref="U1")
        self.assertTrue(result["found"])
        component = result["components"][0]
        self.assertEqual(component["device_title"], "Test MCU")
        self.assertEqual(component["side"], "top")
        self.assertEqual(component["x"], 10)
        self.assertEqual(component["pads"][0]["pad_number"], component["pads"][1]["pad_number"])
        self.assertNotEqual(component["pads"][0]["footprint_pad_id"], component["pads"][1]["footprint_pad_id"])
        self.assertEqual(component["evidence"]["archive_member"], "test-board.epru")
        self.assertEqual(component["evidence"]["client"], "fixture-client")
        self.assertTrue(component["pads"][0]["evidence"]["line"] > 0)
        self.assertEqual(result["unit"], "mil")
        self.assertEqual(result["routing"]["segment_count"], 2)
        self.assertEqual(result["routing"]["via_count"], 1)
        self.assertNotIn(100, [row["width"] for row in result["routing"]["segments_by_layer_width"]])
        self.assertIn("No schematic", result["scope"])

    def test_board_query_intersects_literal_selectors_and_rejects_unknown_board(self):
        archive = self._board_archive()
        result = self._query(archive, component_ref="U1", net_name="VCC")
        self.assertEqual(result["component_count_total"], 1)
        self.assertEqual([row["net"] for row in result["components"][0]["pads"]], ["VCC"])
        self.assertEqual(result["routing"]["segment_count"], 0)
        no_match = self._query(archive, component_ref="U2", net_name="VCC")
        self.assertFalse(no_match["found"])
        self.assertEqual(no_match["components"], [])
        with self.assertRaises(pcb_mcp.ToolError):
            self.server._query_board({"path": archive.name, "board_uuid": "parent-board-1", "component_ref": "U1"})
        selector = "__import__('pathlib').Path('MUST_NOT_EXIST').touch()"
        result = self._query(archive, component_ref=selector)
        self.assertFalse(result["found"])
        self.assertFalse((self.root / "MUST_NOT_EXIST").exists())

    def test_board_query_paginates_physical_pad_rows_and_limits_endpoint_components(self):
        archive = self._board_archive(pad_count=102, component_count=14)
        result = self._query(archive, component_ref="U1")
        self.assertEqual(result["pad_count_total"], 102)
        self.assertTrue(1 <= result["pad_count_returned"] <= 100)
        self.assertEqual(result["next_pad_offset"], result["pad_count_returned"])
        self.assertTrue(result["pads_truncated"])
        pad_ids = [row["id"] for row in result["components"][0]["pads"]]
        next_offset = result["next_pad_offset"]
        while next_offset is not None:
            page = self._query(archive, component_ref="U1", pad_offset=next_offset)
            self.assertTrue(page["pad_count_returned"] > 0)
            self.assertLess(self.server._tool_result_bytes(page), pcb_mcp.MAX_TOOL_OUTPUT_BYTES)
            pad_ids.extend(row["id"] for row in page["components"][0]["pads"])
            next_offset = page["next_pad_offset"]
        self.assertEqual(len(pad_ids), 102)
        self.assertEqual(len(set(pad_ids)), 102)
        net = self._query(archive, net_name="GND", limit=2)
        self.assertEqual(net["component_count_total"], 14)
        self.assertEqual(net["component_count_returned"], 2)
        self.assertTrue(net["components_truncated"])
        references = [item["designator"] for item in net["components"]]
        next_component = net["next_component_offset"]
        while next_component is not None:
            next_page = self._query(archive, net_name="GND", limit=2, component_offset=next_component)
            references.extend(item["designator"] for item in next_page["components"])
            next_component = next_page["next_component_offset"]
        self.assertEqual(len(references), 14)
        self.assertEqual(len(set(references)), 14)

    def test_board_query_validates_input_bounds(self):
        archive = self._board_archive()
        for args in ({"board_uuid": "pcb-1"}, {"board_uuid": "pcb-1", "component_ref": "x" * 129},
                     {"board_uuid": "pcb-1", "net_name": "GND", "limit": 13},
                     {"board_uuid": "pcb-1", "net_name": "GND", "pad_offset": -1}):
            with self.subTest(args=args), self.assertRaises(pcb_mcp.ToolError):
                self.server._query_board({"path": archive.name, **args})

    def test_archive_resolution_rejects_mock_windows_junction(self):
        archive = self._board_archive()
        raw = self.root / "raw"
        with patch.object(Path, "is_junction", lambda path: path == raw, create=True):
            for relative in (None, archive.name, "raw/board.epro2"):
                with self.subTest(relative=relative), self.assertRaises(pcb_mcp.ToolError):
                    self.server._resolve_archive(relative)
        nested = raw / "linked"
        nested.mkdir()
        with patch.object(Path, "is_junction", lambda path: path == nested, create=True):
            with self.assertRaises(pcb_mcp.ToolError):
                self.server._resolve_archive("raw/linked/board.epro2")

    def test_inspector_returns_compact_summary_without_absolute_paths(self):
        archive = self.root / "sample.epro2"
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("project2.json", "{}")
        (self.root / "tools" / "epro2.py").write_text(
            "def read_project(path): return {'source': str(path)}\n"
            "def summarize_model(model): return {'model_version':'test','source':{'path':model['source'],'sha256':'hash'},"
            "'project':{'title':'示例板'},'document_counts':{'PCB':1},'library_counts':{},'boards':[],"
            "'schematics':[],'pcb':[{'title':'核心板','enabled_copper_layer_count':4,'copper_layers':["
            "{'id':1,'name':'Top','type':'TOP','enabled':True},{'id':17,'name':'Inner5','type':'SIGNAL','enabled':False}],"
            "'component_count':2,'net_count':2,'net_names':['GND','VCC'],'named_components':['U1','R1'],"
            "'evidence':{'archive_member':'project.epru','line':3}}],'warnings':[],'unsupported_deletions':[],"
            "'geometry':{'raw':'must not escape'}}\n",
            encoding="utf-8",
        )
        result = self.server.dispatch({
            "jsonrpc": "2.0", "id": 10, "method": "tools/call",
            "params": {"name": "pcb_inspect_local_project", "arguments": {"path": archive.name}},
        })["result"]["structuredContent"]
        encoded = json.dumps(result, ensure_ascii=False)
        self.assertNotIn(str(self.root), encoded)
        self.assertNotIn("geometry", encoded)
        self.assertEqual(result["summary"]["pcb"][0]["enabled_copper_layer_count"], 4)
        self.assertEqual([x["id"] for x in result["summary"]["pcb"][0]["copper_layers"]], [1])

    def test_stdio_newline_protocol_and_parse_error(self):
        incoming = b"\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}}).encode(),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}).encode(),
            b"{bad json}",
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}).encode(),
        ]) + b"\n"
        out = io.BytesIO()
        pcb_mcp.serve(io.BytesIO(incoming), out, self.server)
        responses = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual(len(responses), 3)  # notification emits no response
        self.assertEqual(responses[0]["id"], 1)
        self.assertEqual(responses[1]["error"]["code"], -32700)
        self.assertEqual(responses[2]["id"], 2)

    def test_oversized_line_is_rejected_and_stream_recovers(self):
        incoming = b"x" * 80 + b"\n" + json.dumps({"jsonrpc": "2.0", "id": 9, "method": "ping"}).encode() + b"\n"
        out = io.BytesIO()
        pcb_mcp.serve(io.BytesIO(incoming), out, self.server, max_request_bytes=64)
        responses = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual(responses[0]["error"]["code"], -32600)
        self.assertEqual(responses[1]["id"], 9)


if __name__ == "__main__":
    unittest.main()
