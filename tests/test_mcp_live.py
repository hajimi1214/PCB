"""Runtime MCP boundary tests with a fake EDA transport, no application calls."""
import importlib.util
import base64
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("pcb_live_test", ROOT / "tools" / "pcb_mcp.py")
pcb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pcb)


class LiveMcpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.server = pcb.PcbMcpServer(self.root)
        self.client = Mock()
        self.server._eda_client = self.client

    def call(self, name, args):
        return self.server.call_tool({"name": name, "arguments": args})["structuredContent"]

    def target(self):
        return {"session_id": "s", "expected_project_uuid": "p", "expected_document_uuid": "d", "pcb_uuid": "b"}

    def test_status_does_not_open_or_invoke(self):
        self.client.probe.return_value = {"status": "unavailable"}
        self.assertEqual(self.call("pcb_eda_status", {}), {"status": "unavailable"})
        self.client.invoke_script.assert_not_called()
        self.client.list_sessions.assert_not_called()

    def test_invalid_identity_and_unknown_code_rejected_before_transport(self):
        for args in ({"session_id": "s", "code": "return 1"}, {"session_id": "s\n"}, {"session_id": "s", "backend": "other"}):
            with self.assertRaises(pcb.ToolError):
                self.call("pcb_eda_inspect", args)
        for args in ({"session_id": "s"}, {**self.target(), "limit": True}, {**self.target(), "limit": 0}):
            with self.assertRaises(pcb.ToolError):
                self.call("pcb_eda_connectivity", args)
        self.client.invoke_script.assert_not_called()

    def test_inspect_stops_on_mismatch(self):
        self.client.invoke_script.return_value = {"status": "target_mismatch", "value": {"ok": False}}
        result = self.call("pcb_eda_inspect", {"session_id": "s", "expected_document_uuid": "d"})
        self.assertEqual(result["project"]["status"], "not_attempted")
        self.assertEqual(self.client.invoke_script.call_count, 1)

    def test_inspect_environment_and_project_binding(self):
        self.client.invoke_script.return_value = {"status": "observed", "value": {"ok": True}}
        self.call("pcb_eda_inspect", {"session_id": "s", "expected_document_uuid": "d", "expected_project_uuid": "p"})
        calls = self.client.invoke_script.call_args_list
        self.assertEqual(calls[0].args, ("inspect_environment", "s", {"expected_document_uuid": "d"}))
        self.assertEqual(calls[1].args, ("inspect_project", "s", {"expected_document_uuid": "d", "expected_project_uuid": "p"}))

    def test_netlist_saved_locally_and_not_in_context(self):
        text="secret-board-net-data"
        def fake_export(_action,_session,args,**_kwargs):
            target=Path(args["artifact_path"]);target.write_bytes(text.encode())
            return {"status":"observed","evidence":{"script_sha256":"b"*64},"value":{"ok":True,"kind":"pcb","units":"mil","project_uuid":"p",
                "document_uuid":"b","pcb_uuid":"b","schematic_uuid":"sch","editor_version":"4.1.100",
                "captured_at_utc":"2026-11-23T00:00:00.000Z","source_document_sha256":"a"*64,
                "native_netlist":{"format":"JLCEDA","artifact_path":str(target),
                    "sha256":pcb.hashlib.sha256(text.encode()).hexdigest(),"bytes":len(text.encode())},"pads":[]}}
        self.client.invoke_script.side_effect=fake_export
        result = self.call("pcb_eda_connectivity", self.target())
        evidence = result["value"]["native_netlist"]
        self.assertNotIn("text", evidence)
        self.assertNotIn(text, json.dumps(result))
        self.assertEqual((self.root / evidence["local_path"]).read_bytes(), text.encode())
        capture = evidence["capture_receipt"]
        receipt_raw = (self.root / capture["local_path"]).read_bytes()
        self.assertEqual(pcb.hashlib.sha256(receipt_raw).hexdigest(), capture["sha256"])
        self.assertEqual(json.loads(receipt_raw)["kind"], "pcb")
        self.assertEqual(json.loads(receipt_raw)["action_script_sha256"], "b"*64)
        # A repeat references the same immutable snapshot.
        self.call("pcb_eda_connectivity", self.target())
        self.assertEqual(len(list((self.root / "local" / "eda-snapshots").iterdir())), 2)
        self.assertFalse(evidence["comparison_performed"])

    def test_linked_evidence_directory_rejected(self):
        self.client.invoke_script.side_effect=lambda *_a,**_k:self.fail("EDA must not be called when evidence paths are linked")
        with patch.object(self.server, "_is_link", return_value=True):
            with self.assertRaises(pcb.ToolError):
                self.call("pcb_eda_connectivity", self.target())

    def test_native_drc_run_is_explicit_and_typed(self):
        self.client.invoke_script.return_value = {"status": "observed", "value": {"native_check_passed": False}}
        self.call("pcb_eda_drc", {**self.target(), "run": True})
        self.assertEqual(self.client.invoke_script.call_args.args[0], "inspect_drc")
        self.assertTrue(self.client.invoke_script.call_args.args[2]["run"])
        with self.assertRaises(pcb.ToolError):
            self.call("pcb_eda_drc", {**self.target(), "run": "true"})

    def test_discovered_bridge_session_uses_client_backend_inference(self):
        self.client._known_sessions = {"s": "bridge"}
        self.client.invoke_script.return_value = {"status": "observed", "value": {"ok": True}}
        self.call("pcb_eda_drc", self.target())
        self.assertEqual(self.client.invoke_script.call_args.kwargs, {})
        self.assertEqual(self.client._known_sessions["s"], "bridge")

    def test_open_pcb_requires_exact_project_and_native_backend(self):
        self.client.invoke_script.return_value={"status":"observed","value":{"ok":True,"read_only":True}}
        result=self.call("pcb_eda_open_pcb",{"session_id":"s","expected_project_uuid":"p","pcb_uuid":"b"})
        self.assertTrue(result["value"]["read_only"])
        self.assertEqual(self.client.invoke_script.call_args.args[:3],("open_project_pcb","s",{"expected_project_uuid":"p","pcb_uuid":"b"}))
        with self.assertRaises(pcb.ToolError):
            self.call("pcb_eda_open_pcb",{"session_id":"s","expected_project_uuid":"p","pcb_uuid":"b","backend":"bridge"})

    def test_device_package_probe_saves_hash_verified_bytes_and_returns_compact_metadata(self):
        raw=b"exact native device package bytes"
        digest=hashlib.sha256(raw).hexdigest()
        self.client.invoke_script.return_value={"status":"observed","value":{"ok":True,"status":"observed",
            "read_only_design":True,"project_uuid":"p","pcb_uuid":"b","device_uuid":"c"*32,
            "library_uuid_candidates":["d"*32,None],"lookups":[{"library_uuid":None,"status":"observed"}],
            "artifact":{"device_uuid":"c"*32,"library_uuid":"d"*32,"file_type":"elibz2",
                "bytes":len(raw),"sha256":digest,"file_name":"device.elibz2",
                "bytes_base64":base64.b64encode(raw).decode("ascii")}},
            "evidence":{"script_sha256":"e"*64}}

        args={"session_id":"session-1","expected_project_uuid":"a"*32,
            "expected_document_uuid":"b"*32,"pcb_uuid":"b"*32,"device_uuid":"c"*32}
        result=self.call("pcb_eda_probe_device_package",args)

        artifact=result["value"]["artifact"]
        stored=self.root/artifact["local_path"]
        self.assertEqual(stored.read_bytes(),raw)
        self.assertEqual(hashlib.sha256(stored.read_bytes()).hexdigest(),digest)
        self.assertNotIn(base64.b64encode(raw).decode("ascii"),json.dumps(result))
        receipt=json.loads((self.root/artifact["receipt_path"]).read_text(encoding="utf-8"))
        self.assertEqual(receipt["action_script_sha256"],"e"*64)
        self.assertEqual(receipt["device_uuid"],"c"*32)
        self.assertEqual(self.client.invoke_script.call_args.args[2],{
            "expected_project_uuid":"a"*32,"expected_document_uuid":"b"*32,
            "pcb_uuid":"b"*32,"device_uuid":"c"*32})

    def test_device_package_project_only_records_selector_and_exact_embedded_uuid(self):
        device_uuid="c"*32
        selector_uuid="d"*32
        raw_buffer=io.BytesIO()
        with zipfile.ZipFile(raw_buffer,"w",compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("device2.json",json.dumps({"devices":{device_uuid:{"uuid":device_uuid}}}))
        raw=raw_buffer.getvalue()
        digest=hashlib.sha256(raw).hexdigest()
        returned_identity={"uuid":device_uuid,"library_uuid":selector_uuid,"name":"device.elibz2"}
        self.client.invoke_script.return_value={"status":"observed","value":{"ok":True,"status":"observed",
            "read_only_design":True,"scope":"project_only","project_uuid":"a"*32,"pcb_uuid":"b"*32,
            "device_uuid":device_uuid,"library_uuid_candidates":[selector_uuid],
            "lookups":[{"library_uuid":selector_uuid,"status":"observed"}],
            "artifact":{"device_uuid":device_uuid,"library_uuid":selector_uuid,
                "selector_library_uuid":selector_uuid,"returned_file_identity":returned_identity,
                "file_type":"elibz2","bytes":len(raw),"sha256":digest,"file_name":"device.elibz2",
                "bytes_base64":base64.b64encode(raw).decode("ascii")}},
            "evidence":{"script_sha256":"e"*64}}

        result=self.call("pcb_eda_probe_device_package",{**self.target(),"expected_project_uuid":"a"*32,
            "expected_document_uuid":"b"*32,"pcb_uuid":"b"*32,
            "device_uuid":device_uuid,"scope":"project_only"})

        artifact=result["value"]["artifact"]
        receipt=json.loads((self.root/artifact["receipt_path"]).read_text(encoding="utf-8"))
        self.assertEqual(self.client.invoke_script.call_args.args[2]["scope"],"project_only")
        self.assertEqual(artifact["selector_library_uuid"],selector_uuid)
        self.assertEqual(artifact["returned_file_identity"],returned_identity)
        self.assertEqual(artifact["package_identity_audit"]["exact_package_device_uuid_match"],True)
        self.assertIn("attempt_receipt",artifact)
        self.assertEqual(receipt["scope"],"project_only")
        self.assertEqual(receipt["selector_library_uuid"],selector_uuid)
        with self.assertRaisesRegex(pcb.ToolError,"already has a persisted attempt receipt"):
            self.call("pcb_eda_probe_device_package",{**self.target(),"expected_project_uuid":"a"*32,
                "expected_document_uuid":"b"*32,"pcb_uuid":"b"*32,
                "device_uuid":device_uuid,"scope":"project_only"})
        self.assertEqual(self.client.invoke_script.call_count,1)

    def test_device_package_project_only_unavailable_persists_safe_attempt_receipt_and_blocks_retry(self):
        args={**self.target(),"expected_project_uuid":"a"*32,"expected_document_uuid":"b"*32,
            "pcb_uuid":"b"*32,"device_uuid":"c"*32,"scope":"project_only"}
        unavailable={"status":"unavailable","business_status":"unknown",
            "value":{"ok":True,"status":"unavailable","scope":"project_only",
                "project_uuid":"a"*32,"pcb_uuid":"b"*32,"device_uuid":"c"*32,
                "library_uuid_candidates":[],"lookups":[],"error_name":"Error",
                "error_code":"PROJECT_LIBRARY_SELECTOR_UNAVAILABLE",
                "error_message":"access_token=do-not-save D:\\private\\path"}}
        def observe_attempt_before_dispatch(*_args, **_kwargs):
            attempt_paths=list((self.root/"local"/"eda-snapshots"/"device-package-probes").glob("*.attempt.json"))
            self.assertEqual(len(attempt_paths),1)
            attempt=json.loads(attempt_paths[0].read_text(encoding="utf-8"))
            self.assertEqual(attempt["outcome_status"],"started")
            self.assertEqual(attempt["scope"],"project_only")
            return unavailable
        self.client.invoke_script.side_effect=observe_attempt_before_dispatch

        result=self.call("pcb_eda_probe_device_package",args)

        self.assertEqual(result["observation"]["stage"],"selector_unavailable")
        receipt_ref=result["attempt_receipt"]
        receipt_path=self.root/receipt_ref["path"]
        encoded=receipt_path.read_bytes()
        self.assertEqual(hashlib.sha256(encoded).hexdigest(),receipt_ref["sha256"])
        receipt=json.loads(encoded)
        self.assertEqual(receipt["outcome_status"],"unavailable_or_failed")
        self.assertEqual(receipt["native_status"],"unavailable")
        self.assertEqual(receipt["selector_candidate_count"],0)
        self.assertEqual(receipt["error_code"],"PROJECT_LIBRARY_SELECTOR_UNAVAILABLE")
        self.assertNotIn("error_message",receipt)
        self.assertNotIn("do-not-save",encoded.decode("utf-8"))
        with self.assertRaisesRegex(pcb.ToolError,"already has a persisted attempt receipt"):
            self.call("pcb_eda_probe_device_package",args)
        self.assertEqual(self.client.invoke_script.call_count,1)

    def test_device_package_project_only_package_getter_error_persists_one_scope(self):
        args={**self.target(),"expected_project_uuid":"a"*32,"expected_document_uuid":"b"*32,
            "pcb_uuid":"b"*32,"device_uuid":"c"*32,"scope":"project_only"}
        selector="d"*32
        self.client.invoke_script.return_value={"status":"unavailable","business_status":"unknown",
            "value":{"ok":True,"status":"unavailable","scope":"project_only",
                "project_uuid":"a"*32,"pcb_uuid":"b"*32,"device_uuid":"c"*32,
                "library_uuid_candidates":[selector],"lookups":[{"library_uuid":selector,
                    "status":"rejected","error_name":"Error","error_code":"TEAM_LIBRARY_DOWNLOAD_DENIED",
                    "error_message":"private data"}]}}

        result=self.call("pcb_eda_probe_device_package",args)

        self.assertEqual(result["observation"]["stage"],"project_package_getter_error")
        self.assertEqual(result["observation"]["selector_candidate_count"],1)
        receipt=json.loads((self.root/result["attempt_receipt"]["path"]).read_text(encoding="utf-8"))
        self.assertEqual(receipt["lookups"],[{"library_uuid":selector,"status":"rejected",
            "error_name":"Error","error_code":"TEAM_LIBRARY_DOWNLOAD_DENIED"}])

    def test_device_package_identity_audit_keeps_invalid_or_ambiguous_ids_unknown(self):
        device_uuid="c"*32
        packages=[]
        for devices in (
            {"d"*32:{"uuid":"d"*32}},
            {device_uuid:{"uuid":"d"*32}},
            {device_uuid:{"uuid":17}},
            {device_uuid:{"uuid":device_uuid},"d"*32:{"uuid":device_uuid}},
        ):
            buffer=io.BytesIO()
            with zipfile.ZipFile(buffer,"w") as archive:
                archive.writestr("device2.json",json.dumps({"devices":devices}))
            packages.append(buffer.getvalue())

        duplicate_json=io.BytesIO()
        with zipfile.ZipFile(duplicate_json,"w") as archive:
            archive.writestr("device2.json",f'{{"devices":{{"{device_uuid}":{{"uuid":"{device_uuid}"}}}},"devices":{{}}}}')
        packages.append(duplicate_json.getvalue())

        duplicate_member=io.BytesIO()
        with zipfile.ZipFile(duplicate_member,"w") as archive:
            archive.writestr("device2.json",json.dumps({"devices":{device_uuid:{"uuid":device_uuid}}}))
            with self.assertWarns(UserWarning):
                archive.writestr("device2.json",json.dumps({"devices":{device_uuid:{"uuid":device_uuid}}}))
        packages.append(duplicate_member.getvalue())

        for raw in packages:
            with self.subTest(sha256=hashlib.sha256(raw).hexdigest()):
                audit=pcb._audit_device_package_uuid(raw,device_uuid)
                self.assertIsNone(audit["exact_package_device_uuid_match"])
                self.assertEqual(audit["status"],"unknown")

    def test_device_package_probe_rejects_a_mismatched_native_digest(self):
        raw=b"native package"
        self.client.invoke_script.return_value={"status":"observed","value":{"ok":True,"status":"observed",
            "project_uuid":"p","pcb_uuid":"b","device_uuid":"c"*32,
            "artifact":{"device_uuid":"c"*32,"file_type":"elibz2","bytes":len(raw),"sha256":"0"*64,
                "bytes_base64":base64.b64encode(raw).decode("ascii")}}}
        with self.assertRaisesRegex(pcb.ToolError,"byte count or SHA-256"):
            self.call("pcb_eda_probe_device_package",{"session_id":"session-1","expected_project_uuid":"a"*32,
                "expected_document_uuid":"b"*32,"pcb_uuid":"b"*32,"device_uuid":"c"*32})

    def test_device_package_probe_rejects_unknown_scope_before_transport(self):
        with self.assertRaisesRegex(pcb.ToolError,"Unsupported scope"):
            self.call("pcb_eda_probe_device_package",{**self.target(),"expected_project_uuid":"a"*32,
                "expected_document_uuid":"b"*32,"pcb_uuid":"b"*32,"device_uuid":"c"*32,
                "scope":"personal"})
        self.client.invoke_script.assert_not_called()

    def test_exact_device_library_search_uses_fixed_read_only_action(self):
        self.client.invoke_script.return_value={"status":"observed","value":{"ok":True,"status":"observed",
            "read_only":True,"results":[{"source_device_uuid":"d"*32,"exact_name_match_count":1}]}}
        args={"session_id":"session-1","expected_project_uuid":"a"*32,"expected_document_uuid":"b"*32,
            "pcb_uuid":"b"*32,"library_uuid":"c"*32,"queries":[{"device_uuid":"d"*32,
                "device_name":"Source Device","symbol_uuid":"e"*32,"footprint_uuids":["f"*32],
                "search_properties":[{"key":"supplierId","value":"C1523"}]}]}

        result=self.call("pcb_eda_search_device_library_exact_names",args)

        self.assertTrue(result["value"]["read_only"])
        self.assertEqual(self.client.invoke_script.call_args.args[0],"search_device_library_exact_names")
        self.assertEqual(self.client.invoke_script.call_args.args[2],{key:value for key,value in args.items() if key not in {"session_id"}})

    def test_physical_pad_semantic_inspection_is_exact_and_read_only(self):
        args={"session_id":"s","expected_project_uuid":"p","expected_document_uuid":"b","pcb_uuid":"b",
            "designators":["M1","M2"]}
        self.client.invoke_script.return_value={"status":"observed","value":{"ok":True,"read_only":True,
            "components":[{"designator":"M1","pads":[{"primitive_id":"p1","pad_number":"1","net":"GND",
                "hole":["ROUND",32],"metallization":False}]}]}}
        result=self.call("pcb_eda_component_physical_pads",args)
        self.assertTrue(result["value"]["read_only"])
        self.assertEqual(self.client.invoke_script.call_args.args,
            ("inspect_component_physical_pads","s",{"expected_project_uuid":"p","expected_document_uuid":"b",
             "pcb_uuid":"b","designators":["M1","M2"]}))
        for invalid in ({**args,"expected_document_uuid":"other"},
                        {**args,"designators":["M1","M1"]},
                        {**args,"designators":["M1;raw"]}):
            with self.assertRaises(pcb.ToolError):self.call("pcb_eda_component_physical_pads",invalid)

    def test_mounting_hole_capture_uses_fixed_action_and_persists_hash_bound_receipt(self):
        project="a"*32;pcb_uuid="b"*32;schematic="c"*32
        args={"session_id":"session-1","expected_project_uuid":project,"expected_document_uuid":pcb_uuid,
            "pcb_uuid":pcb_uuid,"board_name":"Layout Board","schematic_uuid":schematic}
        features=[{"designator":f"MH{index}","component_primitive_id":f"component-{index}",
            "pad_primitive_id":f"pad-{index}","pad_number":"","x":1000+index,"y":2000+index,
            "units":"mil","hole":["ROUND",108,108],"hole_units":"mil",
            "api_hole_getter_scale_to_native":10,"pad_type":0,"metallization":False,
            "layer":1,"net":None} for index in range(1,5)]
        self.client.invoke_script.return_value={"status":"observed","evidence":{"script_sha256":"d"*64},
            "value":{"ok":True,"status":"observed","read_only":True,"project_uuid":project,
                "pcb_uuid":pcb_uuid,"board_name":"Layout Board","schematic_uuid":schematic,
                "source_document_sha256":"e"*64,"footprint_uuid":"f"*32,
                "footprint_library_uuid":"project","footprint_source_sha256":"1"*64,"units":"mil",
                "coordinate_semantics":"observed_current_native_pad_centers",
                "mechanical_features":features,"source_positions_compared":False,
                "component_pose_data_returned":False,"ordinary_component_positions_read":False,
                "route_geometry_read":False,"limitation":"Four source-identified mounting-hole pads only."}}

        result=self.call("pcb_eda_capture_target_mounting_holes",args)

        self.assertEqual(self.client.invoke_script.call_args.args,
            ("capture_target_mounting_holes","session-1",{key:value for key,value in args.items() if key!="session_id"}))
        receipt=result["value"]["receipt"]
        receipt_path=self.root/receipt["local_path"]
        raw=receipt_path.read_bytes()
        self.assertEqual(pcb.hashlib.sha256(raw).hexdigest(),receipt["sha256"])
        saved=json.loads(raw)
        self.assertEqual(saved["format"],"PCB target mounting-hole capture receipt v1")
        self.assertEqual([row["designator"] for row in saved["mechanical_features"]],
                         ["MH1","MH2","MH3","MH4"])
        self.assertEqual([row["x"] for row in result["value"]["mechanical_features"]],
                         [1001,1002,1003,1004])

    def test_mounting_hole_capture_rejects_focus_drift_before_transport(self):
        args={"session_id":"s","expected_project_uuid":"a"*32,"expected_document_uuid":"b"*32,
            "pcb_uuid":"c"*32,"board_name":"Layout Board","schematic_uuid":"d"*32}
        with self.assertRaises(pcb.ToolError):
            self.call("pcb_eda_capture_target_mounting_holes",args)
        self.client.invoke_script.assert_not_called()

    def test_g0_capture_tool_uses_fixed_actions_and_persists_incomplete_receipt(self):
        args={"session_id":"s","expected_project_uuid":"p","expected_document_uuid":"b","pcb_uuid":"b",
            "board_name":"Exact Board","schematic_uuid":"sch","page_uuid":"page"}
        self.client.invoke_script.return_value={"status":"unavailable","value":{"ok":False,"reason":"fixture"}}
        result=self.call("pcb_eda_capture_g0",args)
        self.assertEqual(result["status"],"incomplete")
        self.assertEqual(result["failed_stage"],"open_exact_pcb")
        receipt_path=self.root/result["receipt_path"]
        receipt=json.loads(receipt_path.read_text(encoding="utf-8"))
        self.assertEqual(receipt["status"],"incomplete")
        self.assertEqual(self.client.invoke_script.call_args.args[0],"open_project_pcb")
        self.assertFalse(any("code" in call.args[0] for call in self.client.invoke_script.call_args_list))

    def test_g0_capture_complete_run_persists_snapshots_and_compares_every_declared_pad(self):
        compare_directory=self.root/"tools";compare_directory.mkdir()
        (compare_directory/"schematic_pcb_compare.py").write_bytes(
            (ROOT/"tools"/"schematic_pcb_compare.py").read_bytes())
        project="a"*32;pcb="b"*32;schematic="c"*32;page="d"*32
        device="e"*32;footprint="f"*32;uid="uid-1";component_id="component-1"
        schematic_netlist={"projectId":project,"components":{"U1":{"props":{
            "Designator":"U1","Device":device,"Footprint":footprint,"Convert to PCB":"yes"},
            "pinInfoMap":{"1":{"number":"1","net":"GND"}}}}}
        pcb_netlist=json.loads(json.dumps(schematic_netlist))
        model={"format":"JLCEDA live PCB component-pad model v1","project_uuid":project,"board_name":"Test",
            "pcb_uuid":pcb,"schematic_uuid":schematic,"editor_version":"4.1.100",
            "components":[{"primitive_id":component_id,"unique_id":uid,"designator":"U1",
                "device":{"uuid":device},"footprint":{"uuid":footprint},"physical_pad_count":1}],
            "pads":[{"component_id":component_id,"parent_component_id":component_id,"primitive_id":"pad-1",
                "pad_number":"1","net":"GND","pad_type":0,"hole":None,"metallization":True,"special_pad":None}]}
        pins=[{"component_id":"sch-1","unique_id":uid,"designator":"U1","primitive_id":"pin-1",
            "number":"1","name":"GND","no_connected":False}]
        def netlist_value(kind,document,netlist,units):
            raw=json.dumps(netlist,separators=(",",":")).encode()
            return {"ok":True,"status":"observed","kind":kind,"project_uuid":project,"board_name":"Test",
                "pcb_uuid":pcb,"schematic_uuid":schematic,"document_uuid":document,"units":units,
                "captured_at_utc":"2026-11-27T00:00:00.000Z","source_document_sha256":"1"*64,
                "editor_version":"4.1.100","native_netlist":{"format":"JLCEDA","bytes":len(raw),
                    "sha256":hashlib.sha256(raw).hexdigest(),"bytes_base64":base64.b64encode(raw).decode()}}
        model_raw=json.dumps(model,ensure_ascii=False,separators=(",",":")).encode()
        netlist_values=[
            netlist_value("pcb",pcb,pcb_netlist,"mil"),
            netlist_value("schematic",page,schematic_netlist,"10mil")
        ]
        actions={
            "open_project_pcb":{"ok":True,"status":"observed","project_uuid":project,"pcb_uuid":pcb},
            "capture_pcb_live_model":{"ok":True,"status":"observed","snapshot":model,
                "snapshot_bytes":len(model_raw),"snapshot_sha256":hashlib.sha256(model_raw).hexdigest(),
                "editor_version":"4.1.100"},
            "verify_component_library_bindings":{"ok":True,"status":"observed","resolved_pairs":[{
                "device_uuid":device,"footprint_uuid":footprint,"device_found":True,"footprint_found":True,
                "requested_footprint_is_device_bound":True}]},
            "open_project_schematic_page":{"ok":True,"status":"observed","page_uuid":page},
            "capture_schematic_live_pins":{"ok":True,"status":"observed","pins":pins},
            "restore_exact_pcb_focus":{"ok":True,"status":"observed","pcb_uuid":pcb},
        }
        native_index=0
        def fixed_action(action,session,args,**kwargs):
            nonlocal native_index
            if action=="capture_native_netlist":
                value=netlist_values[native_index]
                native_index+=1
            else:
                value=actions[action]
            return {"status":"observed","business_status":"observed","evidence":{"script_sha256":"a"*64},
                "value":value}
        self.client.invoke_script.side_effect=fixed_action
        args={"session_id":"s","expected_project_uuid":project,"expected_document_uuid":pcb,"pcb_uuid":pcb,
            "board_name":"Test","schematic_uuid":schematic,"page_uuid":page}
        result=self.call("pcb_eda_capture_g0",args)
        self.assertEqual(result["comparison_status"],"pass")
        self.assertEqual(result["g0_acceptance_status"],"not_pass")
        self.assertEqual(result["difference_counts"]["net_mismatches"],0)
        receipt_path=self.root/result["receipt"]["local_path"]
        receipt=json.loads(receipt_path.read_text(encoding="utf-8"))
        self.assertEqual(receipt["status"],"comparison_complete")
        self.assertEqual(receipt["comparison_status"],"pass")
        self.assertEqual(len(receipt["artifacts"]),6)
        for artifact in receipt["artifacts"].values():
            path=self.root/artifact["path"]
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),artifact["sha256"])
        self.assertEqual([call.args[0] for call in self.client.invoke_script.call_args_list],
            ["open_project_pcb","capture_pcb_live_model","capture_native_netlist","verify_component_library_bindings",
             "open_project_schematic_page","capture_schematic_live_pins","capture_native_netlist","open_project_pcb"])

    def _capture_g0_until_library_query(self,components):
        target={"session_id":"s","expected_project_uuid":"a"*32,"expected_document_uuid":"b"*16,
            "pcb_uuid":"b"*16,"board_name":"Exact Board","schematic_uuid":"c"*16,"page_uuid":"d"*16}
        model={"components":components,"pads":[]}
        native_raw=json.dumps({"projectId":target["expected_project_uuid"],"components":{}}).encode()
        def invoke(action,_session,_args,**_kwargs):
            if action=="capture_pcb_live_model":
                value={"ok":True,"snapshot":model,"snapshot_bytes":len(json.dumps(model))}
            elif action=="capture_native_netlist":
                value={"ok":True,"kind":"pcb","native_netlist":{"format":"JLCEDA",
                    "bytes":len(native_raw),"sha256":hashlib.sha256(native_raw).hexdigest(),
                    "bytes_base64":base64.b64encode(native_raw).decode()}}
            elif action=="verify_component_library_bindings":
                return {"status":"unavailable","value":{"ok":False,"reason":"Stop after exact pair request"}}
            else:
                value={"ok":True}
            return {"status":"observed","value":value}
        self.client.invoke_script.reset_mock()
        self.client.invoke_script.side_effect=invoke
        return self.call("pcb_eda_capture_g0",target)

    def test_g0_capture_preserves_instance_library_owners_for_nested_device_id(self):
        pair={"device_uuid":"e"*32,"footprint_uuid":"f"*32,
            "device_library_uuid":"1"*32,"footprint_library_uuid":"2"*32}
        component={"device":{"uuid":{"uuid":pair["device_uuid"],"name":"Exact Device"},
            "libraryUuid":pair["device_library_uuid"]},
            "footprint":{"uuid":pair["footprint_uuid"],"libraryUuid":pair["footprint_library_uuid"]}}
        result=self._capture_g0_until_library_query([component,component])
        self.assertEqual(result["status"],"incomplete")
        self.assertEqual(result["failed_stage"],"verify_exact_device_footprint_pairs")
        calls=[call for call in self.client.invoke_script.call_args_list
               if call.args[0]=="verify_component_library_bindings"]
        self.assertEqual(len(calls),1)
        self.assertEqual(calls[0].args[2]["pairs"],[pair])
        receipt=json.loads((self.root/result["receipt_path"]).read_text(encoding="utf-8"))
        self.assertEqual(receipt["status"],"incomplete")

    def test_g0_capture_refuses_to_merge_conflicting_library_namespaces(self):
        first={"device":{"uuid":"e"*32,"libraryUuid":"1"*32},
            "footprint":{"uuid":"f"*32,"libraryUuid":"2"*32}}
        for kind in ("device","footprint"):
            with self.subTest(kind=kind):
                second=json.loads(json.dumps(first))
                second[kind]["libraryUuid"]="3"*32
                result=self._capture_g0_until_library_query([first,second])
                self.assertEqual(result["status"],"incomplete")
                self.assertEqual(result["failed_stage"],"normalize_library_namespaces")
                raw=(self.root/result["receipt_path"]).read_bytes()
                self.assertEqual(hashlib.sha256(raw).hexdigest(),result["receipt"]["sha256"])
                self.assertEqual(len(raw),result["receipt"]["bytes"])
                receipt=json.loads(raw)
                self.assertEqual(receipt["status"],"incomplete")
                self.assertEqual(receipt["failure"]["code"],"conflicting_library_namespaces")
                self.assertEqual(receipt["failure"]["status"],"rejected")
                self.assertEqual(receipt["failure"]["conflicting_namespace"][kind+"_library_uuid"],"3"*32)
                for key,expected in (("session_id","s"),("project_uuid","a"*32),("pcb_uuid","b"*16),
                                     ("board_name","Exact Board"),("schematic_uuid","c"*16),("page_uuid","d"*16)):
                    self.assertEqual(receipt[key],expected)
                self.assertFalse(receipt["library_query_dispatched"])
                self.assertFalse(receipt["comparison_performed"])
                self.assertNotIn("comparison_status",receipt)
                self.assertEqual(set(receipt["artifacts"]),{"pcb_model","pcb_native_netlist"})
                for artifact in receipt["artifacts"].values():
                    artifact_raw=(self.root/artifact["path"]).read_bytes()
                    self.assertEqual(len(artifact_raw),artifact["bytes"])
                    self.assertEqual(hashlib.sha256(artifact_raw).hexdigest(),artifact["sha256"])
                self.assertEqual([row["stage"] for row in receipt["stages"]],
                    ["open_exact_pcb","capture_live_pcb_model","capture_pcb_native_netlist"])
                self.assertEqual([call.args[0] for call in self.client.invoke_script.call_args_list],
                    ["open_project_pcb","capture_pcb_live_model","capture_native_netlist"])

    def test_g0_capture_keeps_zero_component_target_evidence_and_compares_the_source(self):
        compare_directory=self.root/"tools";compare_directory.mkdir()
        (compare_directory/"schematic_pcb_compare.py").write_bytes(
            (ROOT/"tools"/"schematic_pcb_compare.py").read_bytes())
        project="a"*32;pcb_uuid="b"*32;schematic="c"*32;page="d"*32
        source_netlist={"projectId":project,"components":{"UID1":{"props":{
            "Designator":"U1","Device":"device","Convert to PCB":"yes"},
            "pinInfoMap":{"1":{"number":"1","net":"GND"}}}}}
        empty_pcb_netlist={"projectId":project,"components":{}}
        model={"format":"JLCEDA live PCB component-pad model v1","project_uuid":project,
            "board_name":"Test","pcb_uuid":pcb_uuid,"schematic_uuid":schematic,
            "components":[],"pads":[]}
        pins=[{"component_id":"sch-1","unique_id":"UID1","designator":"U1",
            "primitive_id":"pin-1","number":"1","name":"GND","no_connected":False}]
        def netlist_value(kind,document,netlist,units):
            raw=json.dumps(netlist,separators=(",",":")).encode()
            return {"ok":True,"status":"observed","kind":kind,"project_uuid":project,
                "board_name":"Test","pcb_uuid":pcb_uuid,"schematic_uuid":schematic,
                "document_uuid":document,"units":units,"source_document_sha256":"1"*64,
                "native_netlist":{"format":"JLCEDA","bytes":len(raw),
                    "sha256":hashlib.sha256(raw).hexdigest(),"bytes_base64":base64.b64encode(raw).decode()}}
        model_raw=json.dumps(model,separators=(",",":")).encode()
        native_values=[netlist_value("pcb",pcb_uuid,empty_pcb_netlist,"mil"),
            netlist_value("schematic",page,source_netlist,"10mil")]
        actions={
            "open_project_pcb":{"ok":True,"status":"observed","project_uuid":project,"pcb_uuid":pcb_uuid},
            "capture_pcb_live_model":{"ok":True,"status":"observed","snapshot":model,
                "snapshot_bytes":len(model_raw),"snapshot_sha256":hashlib.sha256(model_raw).hexdigest()},
            "open_project_schematic_page":{"ok":True,"status":"observed","page_uuid":page},
            "capture_schematic_live_pins":{"ok":True,"status":"observed","pins":pins},
            "restore_exact_pcb_focus":{"ok":True,"status":"observed","pcb_uuid":pcb_uuid}}
        index=0
        def action(name,session,args,**kwargs):
            nonlocal index
            if name=="capture_native_netlist":
                value=native_values[index];index+=1
            else:value=actions[name]
            return {"status":"observed","evidence":{"script_sha256":"f"*64},"value":value}
        self.client.invoke_script.side_effect=action
        result=self.call("pcb_eda_capture_g0",{"session_id":"s","expected_project_uuid":project,
            "expected_document_uuid":pcb_uuid,"pcb_uuid":pcb_uuid,"board_name":"Test",
            "schematic_uuid":schematic,"page_uuid":page})
        self.assertEqual(result["status"],"observed")
        self.assertEqual(result["comparison_status"],"fail")
        self.assertEqual(result["counts"]["live_pcb_components"],0)
        self.assertEqual(result["difference_counts"]["missing_components"],1)
        self.assertFalse(any(call.args[0]=="verify_component_library_bindings"
            for call in self.client.invoke_script.call_args_list))
        receipt=json.loads((self.root/result["receipt"]["local_path"]).read_text(encoding="utf-8"))
        self.assertEqual(receipt["status"],"comparison_complete")
        self.assertEqual(receipt["artifacts"]["library_bindings"]["bytes"],2)
        self.assertEqual(receipt["actions"][3]["result_status"],"no_components")

    def test_connectivity_falls_back_to_hash_checked_byte_capture_when_eda_save_is_unconfirmed(self):
        raw=b'{"projectId":"p","components":{}}'
        encoded=base64.b64encode(raw).decode("ascii")
        self.client.invoke_script.side_effect=[
            {"status":"observed","value":{"ok":True,"kind":"pcb","units":"mil","project_uuid":"p",
                "document_uuid":"b","pcb_uuid":"b","schematic_uuid":"sch","editor_version":"4.1.100",
                "captured_at_utc":"2026-11-27T00:00:00.000Z","source_document_sha256":"c"*64,
                "native_netlist":{"format":"JLCEDA","artifact_path":"missing.net",
                    "sha256":hashlib.sha256(raw).hexdigest(),"bytes":len(raw)},"components":[],"pads":[]}},
            {"status":"observed","evidence":{"script_sha256":"a"*64},"value":{"ok":True,"status":"observed",
                "kind":"pcb","project_uuid":"p","document_uuid":"b","pcb_uuid":"b","schematic_uuid":"s",
                "source_document_sha256":"c"*64,"units":"mil","captured_at_utc":"2026-11-27T00:00:00.000Z","editor_version":"4.1.100",
                "native_netlist":{"format":"JLCEDA","bytes":len(raw),"sha256":hashlib.sha256(raw).hexdigest(),"bytes_base64":encoded}}}
        ]
        args={"session_id":"s","expected_project_uuid":"p","expected_document_uuid":"b","pcb_uuid":"b"}
        result=self.call("pcb_eda_connectivity",args)
        metadata=result["value"]["native_netlist"]
        self.assertNotIn(encoded,json.dumps(result))
        self.assertEqual((self.root/metadata["local_path"]).read_bytes(),raw)
        receipt=json.loads((self.root/metadata["capture_receipt"]["local_path"]).read_text(encoding="utf-8"))
        self.assertEqual(receipt["native_netlist"]["sha256"],hashlib.sha256(raw).hexdigest())
        self.assertEqual(receipt["capture_format"],"jlceda-native-netlist-capture")
        self.assertEqual(receipt["units"],"mil")
        self.assertEqual(receipt["captured_at_utc"],"2026-11-27T00:00:00.000Z")
        self.assertEqual(self.client.invoke_script.call_args_list[1].args[0],"capture_native_netlist")

    def test_drawing_tools_reject_unknown_arguments_before_service_creation(self):
        for name,args in (("pcb_eda_copy",{"path":"board.eprj2","code":"return 1"}),
                          ("pcb_draw_preview",{"copy_id":"x","pcb_uuid":"p","operations":[],"constraints":{},"backend":"cli"}),
                          ("pcb_draw_apply",{"plan_id":"a","operations":[]})):
            with self.assertRaises(pcb.ToolError):self.call(name,args)
        self.assertIsNone(self.server._drawing_service)

    def test_auto_layout_status_dispatches_only_record_identity(self):
        service=Mock()
        service.auto_layout_status.return_value={"status":"running","attempt_id":"b"*32}
        self.server._drawing_service=service
        result=self.call("pcb_draw_auto_layout_status",{"copy_id":"a"*32,"attempt_id":"b"*32})
        self.assertEqual(result,{"status":"running","attempt_id":"b"*32})
        service.auto_layout_status.assert_called_once_with("a"*32,"b"*32)


if __name__ == "__main__":
    unittest.main()
