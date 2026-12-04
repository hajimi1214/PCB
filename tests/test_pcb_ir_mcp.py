import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
sys.path.insert(0, str(TOOLS))

from pcb_ir_adapters import AdapterError

spec = importlib.util.spec_from_file_location("pcb_ir_mcp_test", TOOLS / "pcb_mcp.py")
pcb_mcp = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = pcb_mcp
spec.loader.exec_module(pcb_mcp)

try:
    from test_pcb_ir import _make_board_archive
except ImportError:
    from tests.test_pcb_ir import _make_board_archive


class PcbIrMcpTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "tools").mkdir()
        for name in ("pcb_mcp.py", "epro2.py", "pcb_ir.py", "pcb_ir_adapters.py", "pcb_rules.py"):
            (self.root / "tools" / name).write_bytes((TOOLS / name).read_bytes())
        self.archive = _make_board_archive(self.root)
        self.server = pcb_mcp.PcbMcpServer(self.root)

    def _call(self, name, arguments):
        response = self.server.call_tool({"name": name, "arguments": arguments})
        return response["structuredContent"]

    def test_catalog_matches_enabled_tools_and_marks_ir_tools_read_only(self):
        config = json.loads((ROOT / ".mcp.json").read_text(encoding="utf-8"))
        names = {tool["name"] for tool in self.server.tool_catalog()}
        enabled = set(config["mcpServers"]["pcb"]["enabled_tools"])
        self.assertEqual(names, enabled)
        for name in ("pcb_ir_inspect", "pcb_ir_compare_native_netlist",
                     "pcb_ir_compare_schematic_netlist", "pcb_rules_validate"):
            item = next(tool for tool in self.server.tool_catalog() if tool["name"] == name)
            self.assertTrue(item["annotations"]["readOnlyHint"])

    def test_ir_inspection_reports_conversion_and_connectivity_status(self):
        result = self._call("pcb_ir_inspect", {"path": self.archive.name, "board_uuid": "board-u1"})
        self.assertEqual(result["summary"]["conversion_status"], "pass")
        self.assertEqual(result["summary"]["source_records"], result["summary"]["preserved_records"])
        self.assertGreater(result["summary"]["opaque_records"], 0)
        self.assertEqual(result["schematic_to_pcb"][0]["status"], "partial")
        encoded = json.dumps(result)
        self.assertNotIn(str(self.root), encoded)

    def test_native_netlist_comparison_requires_a_content_addressed_artifact(self):
        result = self._call("pcb_ir_inspect", {"path": self.archive.name, "board_uuid": "board-u1"})
        summary = result["summary"]
        components = {
            "native-u1": {"props": {"Designator": "U1"}, "pinInfoMap": {
                "u1-1": {"number": "1", "net": "NET_A"},
                "u1-2": {"number": "2", "net": "NET_B"}}},
            "native-r1": {"props": {"Designator": "R1"}, "pinInfoMap": {
                "r1-1": {"number": "1", "net": "NET_A"},
                "r1-2": {"number": "2", "net": "NET_B"}}},
        }
        native = json.dumps({"version": "2.0.0", "projectId": "fixture", "components": components}).encode()
        digest = hashlib.sha256(native).hexdigest()
        evidence = self.root / "local" / "eda-snapshots"
        evidence.mkdir(parents=True)
        (evidence / f"{digest}.netlist").write_bytes(native)
        compared = self._call("pcb_ir_compare_native_netlist", {
            "path": self.archive.name, "board_uuid": "board-u1", "native_netlist_sha256": digest,
        })
        self.assertEqual(compared["status"], "pass")
        self.assertEqual(compared["matched_instances"], 4)
        with self.assertRaises(pcb_mcp.ToolError):
            self._call("pcb_ir_compare_native_netlist", {
                "path": self.archive.name, "board_uuid": "board-u1", "native_netlist_sha256": "0" * 64,
            })

    def test_schematic_native_netlist_requires_a_matching_capture_receipt(self):
        components = {
            "native-u1": {"props": {"Designator": "U1"}, "pinInfoMap": {
                "u1-1": {"number": "1", "net": "NET_A"},
                "u1-2": {"number": "2", "net": "NET_B"}}},
            "native-r1": {"props": {"Designator": "R1"}, "pinInfoMap": {
                "r1-1": {"number": "1", "net": "NET_A"},
                "r1-2": {"number": "2", "net": "NET_B"}}},
        }
        native = json.dumps({"version": "2.0.0", "projectId": "fixture", "components": components},
                            sort_keys=True, separators=(",", ":")).encode()
        native_digest = hashlib.sha256(native).hexdigest()
        snapshot_dir = self.root / "local" / "eda-snapshots"
        snapshot_dir.mkdir(parents=True)
        (snapshot_dir / f"{native_digest}.netlist").write_bytes(native)
        receipt = {
            "capture_format": "jlceda-native-netlist-capture", "capture_version": 1,
            "action_script_sha256": "b" * 64,
            "kind": "schematic", "project_uuid": "fixture", "document_uuid": "page-u1",
            "source_document_sha256": "a" * 64, "pcb_uuid": "pcb-u1", "schematic_uuid": "schematic-u1",
            "units": "10mil", "editor_version": "4.1.100", "captured_at_utc": "2026-11-23T00:00:00.000Z",
            "native_netlist": {"format": "JLCEDA", "sha256": native_digest, "bytes": len(native)},
        }
        receipt_bytes = json.dumps(receipt, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        receipt_digest = hashlib.sha256(receipt_bytes).hexdigest()
        (snapshot_dir / f"{native_digest}.{receipt_digest}.capture.json").write_bytes(receipt_bytes)

        compared = self._call("pcb_ir_compare_schematic_netlist", {
            "path": self.archive.name, "board_uuid": "board-u1", "native_netlist_sha256": native_digest,
            "capture_receipt_sha256": receipt_digest,
        })

        self.assertEqual(compared["status"], "pass")
        self.assertEqual(compared["capture_kind"], "schematic")
        self.assertEqual(compared["matched_instances"], 4)
        self.assertEqual(compared["geometric_candidate_status"], "partial")
        wrong_receipt = dict(receipt, document_uuid="unassociated-page")
        wrong_bytes = json.dumps(wrong_receipt, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        wrong_digest = hashlib.sha256(wrong_bytes).hexdigest()
        (snapshot_dir / f"{native_digest}.{wrong_digest}.capture.json").write_bytes(wrong_bytes)
        with self.assertRaises(pcb_mcp.ToolError):
            self._call("pcb_ir_compare_schematic_netlist", {
                "path": self.archive.name, "board_uuid": "board-u1", "native_netlist_sha256": native_digest,
                "capture_receipt_sha256": wrong_digest,
            })

    def test_rules_mcp_tool_returns_unknown_when_condition_facts_are_missing(self):
        pack = json.loads((ROOT / "templates" / "rules" / "four-layer-mcu.example.json").read_text(encoding="utf-8"))
        pack["constraints"] = [pack["constraints"][1]]
        result = self._call("pcb_rules_validate", {"rule_pack": pack,
                                                    "facts": {"trace": [{"id": "track-1", "width": 0.1}]}})
        self.assertEqual(result["counts"]["unknown"], 1)
        self.assertEqual(result["hard_constraint_status"], "unknown")


if __name__ == "__main__":
    unittest.main()
