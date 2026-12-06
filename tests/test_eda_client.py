import io
import json
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from eda_client import EdaClient, EdaClientError, MAX_OUTPUT_BYTES


def encoded(value):
    return json.dumps(value, ensure_ascii=False).encode("utf-8")


class FakeProcess:
    def __init__(self, stdout=b"", stderr=b"", returncode=0, timeout=False):
        self.stdout = io.BytesIO(stdout)
        self.stderr = io.BytesIO(stderr)
        self.returncode = returncode
        self.timeout = timeout
        self.killed = False
        self.wait_timeout = None

    def wait(self, timeout):
        self.wait_timeout = timeout
        if self.timeout and not self.killed:
            raise subprocess.TimeoutExpired("fixture-command", timeout)
        return self.returncode

    def kill(self):
        self.killed = True


class FakeResponse:
    def __init__(self, body, status=200):
        self.stream = io.BytesIO(body)
        self.status = status

    def read(self, n):
        return self.stream.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.stream.close()


class EdaTransportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.actions = Path(self.temp.name) / "eda_actions"
        self.actions.mkdir()
        self.body = "const args=__CLI__.args||{}; return {ok:true,status:'observed',received:args};"
        for action in ("inspect_environment", "inspect_import_diagnostics", "inspect_project", "inspect_copper", "inspect_component_physical_pads", "open_project_by_uuid", "export_connectivity", "inspect_drc", "start_auto_route", "apply_drawing_batch", "rebuild_copper_regions", "rebuild_one_copper_pour", "verify_component_library_bindings", "capture_pcb_component_snapshot", "capture_schematic_pin_snapshot",
                       "import_reference_project", "create_board_from_schematic", "verify_imported_board", "capture_device_library_sources", "probe_device_package_by_uuid", "search_device_library_exact_names",
                       "create_exact_project_device", "import_local_kicad_zip", "focus_working_copy",
                       "create_empty_pcb_for_schematic_only_board",
                       "mark_rp2040_source_no_connect",
                       "capture_native_netlist", "capture_pcb_live_model", "capture_schematic_live_pins", "capture_library_mapping_sources",
                       "verify_board_outline"):
            (self.actions / (action + ".js")).write_text(self.body, encoding="utf-8")
        reviewed_rebuild = Path(__file__).resolve().parents[1] / "tools" / "eda_actions" / "rebuild_copper_regions.js"
        (self.actions / "rebuild_copper_regions.js").write_text(reviewed_rebuild.read_text(encoding="utf-8"), encoding="utf-8")
        reviewed_copper = Path(__file__).resolve().parents[1] / "tools" / "eda_actions" / "inspect_copper.js"
        (self.actions / "inspect_copper.js").write_text(reviewed_copper.read_text(encoding="utf-8"), encoding="utf-8")
        (self.actions / "drawing_common.js").write_text("const args=__CLI__.args||{};",encoding="utf-8")
        reviewed_import_validator=Path(__file__).resolve().parents[1]/"tools"/"eda_actions"/"schematic_import_validation.js"
        (self.actions/"schematic_import_validation.js").write_text(reviewed_import_validator.read_text(encoding="utf-8"),encoding="utf-8")
        for action in ("capture_native_netlist","capture_pcb_live_model","capture_schematic_live_pins","capture_library_mapping_sources"):
            reviewed=Path(__file__).resolve().parents[1]/"tools"/"eda_actions"/(action+".js")
            (self.actions/(action+".js")).write_text(reviewed.read_text(encoding="utf-8"),encoding="utf-8")
        reviewed_import_diagnostics=Path(__file__).resolve().parents[1]/"tools"/"eda_actions"/"inspect_import_diagnostics.js"
        (self.actions/"inspect_import_diagnostics.js").write_text(reviewed_import_diagnostics.read_text(encoding="utf-8"),encoding="utf-8")
        reviewed_local_kicad=Path(__file__).resolve().parents[1]/"tools"/"eda_actions"/"import_local_kicad_zip.js"
        (self.actions/"import_local_kicad_zip.js").write_text(reviewed_local_kicad.read_text(encoding="utf-8"),encoding="utf-8")

    def client(self, **kwargs):
        return EdaClient(executable="fixture-eda.exe", action_dir=self.actions, **kwargs)

    def test_discovery_only_uses_two_documented_path_commands(self):
        seen = []

        def which(command):
            seen.append(command)
            return None

        with patch("eda_client.shutil.which", side_effect=which):
            client = EdaClient(action_dir=self.actions)
        self.assertIsNone(client.executable)
        self.assertEqual(seen, ["lceda-pro", "easyeda-pro"])
        with patch("eda_client.subprocess.Popen") as popen:
            self.assertEqual(client._run_cli(["doctor"], "doctor")["status"], "unavailable")
            popen.assert_not_called()

    def test_native_library_binding_verification_requires_exact_bounded_uuid_pairs(self):
        client=self.client()
        args={"expected_project_uuid":"a"*32,"expected_document_uuid":"b"*16,
              "pcb_uuid":"b"*16,"pairs":[{"device_uuid":"c"*32,"footprint_uuid":"d"*32}]}
        code,normalized,digest=client._action_script("verify_component_library_bindings",args)
        self.assertEqual(normalized,args)
        self.assertEqual(digest,__import__("hashlib").sha256(code.encode("utf-8")).hexdigest())
        symbol_args={**args,"pairs":[{"device_uuid":"c"*32,"footprint_uuid":"d"*32,"symbol_uuid":"e"*32,
            "symbol_library_uuid":"f"*32,"footprint_library_uuid":"1"*32}]}
        _,normalized_symbol,_=client._action_script("verify_component_library_bindings",symbol_args)
        self.assertEqual(normalized_symbol,symbol_args)
        for invalid in (
            {**args,"expected_document_uuid":"e"*16},
            {**args,"pairs":[{"device_uuid":"not-a-uuid","footprint_uuid":"d"*32}]},
            {**args,"pairs":[{"device_uuid":"c"*32,"footprint_uuid":"d"*32,"name":"guess"}]},
            {**args,"pairs":[{"device_uuid":"c"*32,"footprint_uuid":"d"*32,"symbol_uuid":"bad"}]},
            {**args,"pairs":[]},
        ):
            with self.subTest(invalid=invalid),self.assertRaises(EdaClientError):
                client._action_script("verify_component_library_bindings",invalid)

    def test_library_actions_preserve_exact_owners_and_the_project_selector(self):
        client=self.client()
        target={"expected_project_uuid":"a"*32,"expected_document_uuid":"b"*16,"pcb_uuid":"b"*16}
        for action,fields in (
            ("verify_component_library_bindings",("device_library_uuid","symbol_library_uuid","footprint_library_uuid")),
            ("capture_library_mapping_sources",("symbol_library_uuid","footprint_library_uuid")),
        ):
            for selector in ("project","e"*32):
                with self.subTest(action=action,selector=selector):
                    pair={"device_uuid":"c"*32,"footprint_uuid":"d"*32,"symbol_uuid":"f"*32,
                          **{field:selector for field in fields}}
                    args={**target,"pairs":[pair]}
                    _code,normalized,_digest=client._action_script(action,args)
                    self.assertEqual(normalized,args)

    def test_library_actions_reject_unbounded_or_non_library_selectors(self):
        client=self.client()
        target={"expected_project_uuid":"a"*32,"expected_document_uuid":"b"*16,"pcb_uuid":"b"*16}
        for action,fields in (
            ("verify_component_library_bindings",("device_library_uuid","symbol_library_uuid","footprint_library_uuid")),
            ("capture_library_mapping_sources",("symbol_library_uuid","footprint_library_uuid")),
        ):
            for field in fields:
                for selector in (None,True,{},[],"", "personal", "system", "project\n", "not-a-library", "a"*65):
                    with self.subTest(action=action,field=field,selector=selector):
                        pair={"device_uuid":"c"*32,"footprint_uuid":"d"*32,field:selector}
                        with self.assertRaises(EdaClientError):
                            client._action_script(action,{**target,"pairs":[pair]})
        for action in ("verify_component_library_bindings","capture_library_mapping_sources"):
            with self.subTest(action=action),self.assertRaises(EdaClientError):
                client._action_script(action,{**target,"pairs":[{
                    "device_uuid":"c"*32,"footprint_uuid":"d"*32,"symbol_uuid":"project"}]})

    def test_local_kicad_import_action_is_limited_to_hash_pinned_source_and_empty_destination(self):
        root=Path(self.temp.name)/"repository"
        source=root/"local"/"board-challenges"/"sources"/"rp2040-minimal-pro-global-label-compat-v3.zip"
        source.parent.mkdir(parents=True)
        with zipfile.ZipFile(source,"w") as archive:
            archive.writestr("fixture.kicad_pro","{}")
        source_sha=hashlib.sha256(source.read_bytes()).hexdigest()
        target=root/"local"/"board-challenges"/"native-projects"/source_sha
        args={"source_path":source.as_posix(),"project_directory":target.as_posix(),
              "expected_source_sha256":source_sha}
        client=self.client(allow_drawing=True)

        with patch("eda_client.ROOT",root), \
             patch("eda_client.RP2040_LOCAL_KICAD_ARCHIVE_SHA256",source_sha):
            code,normalized,_=client._action_script("import_local_kicad_zip",args)
            self.assertEqual(normalized,args)
            self.assertIn("Offline Client Local Path",code)

            invalid_args=(
                {**args,"source_path":str(root/"private.zip")},
                {**args,"project_directory":str(root/"elsewhere")},
                {**args,"expected_source_sha256":"0"*64},
            )
            for invalid in invalid_args:
                with self.subTest(invalid=invalid),self.assertRaises(EdaClientError):
                    client._action_script("import_local_kicad_zip",invalid)

            target.mkdir(parents=True)
            with self.assertRaises(EdaClientError):
                client._action_script("import_local_kicad_zip",args)

    def test_component_physical_pad_semantics_requires_exact_focus_and_literal_unique_refs(self):
        client=self.client()
        reviewed=Path(__file__).resolve().parents[1]/"tools"/"eda_actions"/"inspect_component_physical_pads.js"
        (self.actions/"inspect_component_physical_pads.js").write_text(reviewed.read_text(encoding="utf-8"),encoding="utf-8")
        args={"expected_project_uuid":"a"*32,"expected_document_uuid":"b"*32,"pcb_uuid":"b"*32,
            "designators":["M1","M2"]}
        code,normalized,_=client._action_script("inspect_component_physical_pads",args)
        self.assertEqual(normalized,args)
        self.assertIn("getState_Hole",code);self.assertIn("getState_Metallization",code)
        for invalid in ({**args,"expected_document_uuid":"c"*32},
                        {**args,"designators":["M1","M1"]},
                        {**args,"designators":["M1;anything"]},
                        {**args,"designators":["M1"]*17}):
            with self.subTest(invalid=invalid),self.assertRaises(EdaClientError):
                client._action_script("inspect_component_physical_pads",invalid)

    def test_device_library_package_capture_is_exact_target_and_small_uuid_batch_bound(self):
        client=EdaClient(executable="fixture-eda.exe",allow_drawing=True,
            action_dir=Path(__file__).resolve().parents[1]/"tools"/"eda_actions")
        args={"expected_project_uuid":"a"*32,"expected_document_uuid":"b"*16,"pcb_uuid":"b"*16,
            "artifact_directory":"D:/PCB/local/eda-snapshots/g0-device-libraries/attempt/batch-01",
            "device_uuids":["c"*32,"d"*32]}
        code,normalized,_=client._action_script("capture_device_library_sources",args)
        self.assertEqual(normalized,args)
        self.assertIn("getDeviceFileByDeviceUuid",code)
        self.assertIn("elibz2",code)
        for invalid in ({**args,"expected_document_uuid":"e"*16},
                        {**args,"device_uuids":["bad"]},
                        {**args,"device_uuids":["c"*32]*9}):
            with self.subTest(invalid=invalid),self.assertRaises(EdaClientError):
                client._action_script("capture_device_library_sources",invalid)

    def test_device_package_uuid_probe_is_read_only_and_exactly_targeted(self):
        client=self.client()
        reviewed=Path(__file__).resolve().parents[1]/"tools"/"eda_actions"/"probe_device_package_by_uuid.js"
        (self.actions/"probe_device_package_by_uuid.js").write_text(reviewed.read_text(encoding="utf-8"),encoding="utf-8")
        args={"expected_project_uuid":"a"*32,"expected_document_uuid":"b"*16,
            "pcb_uuid":"b"*16,"device_uuid":"c"*16}
        code,normalized,_=client._action_script("probe_device_package_by_uuid",args)
        self.assertEqual(normalized,args)
        self.assertIn("getDeviceFileByDeviceUuid",code)
        self.assertNotIn("saveFileToFileSystem",code)
        project_only={**args,"scope":"project_only"}
        _code,normalized_project_only,_=client._action_script("probe_device_package_by_uuid",project_only)
        self.assertEqual(normalized_project_only,project_only)
        for invalid in ({**args,"expected_document_uuid":"d"*16},
                        {**args,"device_uuid":"invalid"},
                        {**args,"scope":"system"},
                        {**args,"unexpected":"value"}):
            with self.subTest(invalid=invalid),self.assertRaises(EdaClientError):
                client._action_script("probe_device_package_by_uuid",invalid)

    def test_outline_readback_requires_exact_closed_geometry_and_target(self):
        client=self.client()
        reviewed=Path(__file__).resolve().parents[1]/"tools"/"eda_actions"/"verify_board_outline.js"
        (self.actions/"verify_board_outline.js").write_text(reviewed.read_text(encoding="utf-8"),encoding="utf-8")
        args={"expected_project_uuid":"a"*32,"expected_document_uuid":"b"*16,"pcb_uuid":"b"*16,
            "outline_primitive_id":"c"*16,"outline_points_mil":[[0.0,0.0],[400.0,0.0],
                [400.0,600.0],[0.0,600.0],[0.0,0.0]],"outline_width_mil":0.1}
        code,normalized,_=client._action_script("verify_board_outline",args)
        self.assertEqual(normalized,args)
        self.assertIn("pcb_PrimitivePolyline.getAll",code)
        self.assertIn("source_document_sha256",code)
        for invalid in ({**args,"outline_points_mil":[[0,0],[1,0],[1,1],[0,1]]},
                        {**args,"expected_document_uuid":"d"*16},
                        {**args,"outline_primitive_id":"bad"},
                        {**args,"outline_width_mil":0.0}):
            with self.subTest(invalid=invalid),self.assertRaises(EdaClientError):
                client._action_script("verify_board_outline",invalid)

    def test_exact_device_library_name_search_is_bounded_and_requires_source_identities(self):
        client=self.client()
        reviewed=Path(__file__).resolve().parents[1]/"tools"/"eda_actions"/"search_device_library_exact_names.js"
        (self.actions/"search_device_library_exact_names.js").write_text(reviewed.read_text(encoding="utf-8"),encoding="utf-8")
        args={"expected_project_uuid":"a"*32,"expected_document_uuid":"b"*16,"pcb_uuid":"b"*16,
            "library_uuid":"c"*32,"queries":[{"device_uuid":"d"*32,"device_name":"Source Device",
                "symbol_uuid":"e"*32,"footprint_uuids":["f"*32],
                "search_properties":[{"key":"supplierId","value":"C1523"}]}]}
        code,normalized,_=client._action_script("search_device_library_exact_names",args)
        self.assertEqual(normalized,args)
        self.assertIn("lib_Device.search",code)
        for invalid in ({**args,"expected_document_uuid":"1"*16},
                        {**args,"queries":[{**args["queries"][0],"device_name":""}]},
                        {**args,"queries":[{**args["queries"][0],"search_properties":[{"key":"bad","value":"value"}]}]},
                        {**args,"queries":[{**args["queries"][0],"unexpected":"value"}]}):
            with self.subTest(invalid=invalid),self.assertRaises(EdaClientError):
                client._action_script("search_device_library_exact_names",invalid)
        project_library_args={**args,"library_uuid":"project"}
        _,normalized,_=client._action_script("search_device_library_exact_names",project_library_args)
        self.assertEqual(normalized,project_library_args)

    def test_exact_project_device_creation_requires_source_associations_and_reserved_name(self):
        client=self.client(allow_drawing=True)
        reviewed=Path(__file__).resolve().parents[1]/"tools"/"eda_actions"/"create_exact_project_device.js"
        (self.actions/"create_exact_project_device.js").write_text(reviewed.read_text(encoding="utf-8"),encoding="utf-8")
        args={"expected_project_uuid":"a"*32,"pcb_uuid":"b"*16,"source_device_uuid":"c"*16,
            "device_name":"G1_SOURCE_U3_RP2040","symbol_uuid":"d"*16,"symbol_library_uuid":"e"*32,
            "symbol_lookup_library_uuid":"e"*32,"symbol_type":2,
            "footprints":[{"uuid":"f"*16,"library_uuid":"1"*32,"lookup_library_uuid":"1"*32,"is_primary":True}]}
        code,normalized,_=client._action_script("create_exact_project_device",args)
        self.assertEqual(normalized,args)
        self.assertIn("lib_Device.create",code)
        self.assertIn("getProjectLibraryUuid",code)
        for invalid in ({**args,"device_name":"RP2040"},
                        {**args,"footprints":[{"uuid":"f"*16,"library_uuid":"1"*32,"is_primary":False}]},
                        {**args,"source_device_uuid":"invalid"}):
            with self.subTest(invalid=invalid),self.assertRaises(EdaClientError):
                client._action_script("create_exact_project_device",invalid)

    def test_local_epro2_import_is_fixed_to_hash_pinned_g0_paths(self):
        client=EdaClient(executable="fixture-eda.exe",allow_drawing=True,
            action_dir=Path(__file__).resolve().parents[1]/"tools"/"eda_actions")
        root=Path(__file__).resolve().parents[1]
        args={"source_path":(root/"local"/"g0"/"source-project.epro2").as_posix(),
            "project_directory":(root/"local"/"g0"/"native-project").as_posix(),
            "expected_source_sha256":"a"*64}
        code,normalized,_=client._action_script("import_local_epro2",args)
        self.assertEqual(normalized,args)
        self.assertIn('"Offline Client Local Path"',code)
        self.assertIn('"JLCEDA Pro"',code)
        self.assertIn('fileFormat:"eprj3"',code)
        for invalid in ({**args,"source_path":(root/"ProPrj_立创·黄山派SF32LB52开发板_copy_2026-11-21.epro2").as_posix()},
                        {**args,"project_directory":(root/"local"/"drawing").as_posix()},
                        {**args,"expected_source_sha256":"bad"}):
            with self.subTest(invalid=invalid),self.assertRaises(EdaClientError):
                client._action_script("import_local_epro2",invalid)

    def test_local_public_epro2_import_accepts_only_hash_named_local_destination(self):
        client=EdaClient(executable="fixture-eda.exe",allow_drawing=True,
            action_dir=Path(__file__).resolve().parents[1]/"tools"/"eda_actions")
        root=Path(__file__).resolve().parents[1]
        sources=root/"local"/"board-challenges"/"sources"
        sources.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=sources) as repo_directory:
            source_directory=Path(repo_directory)/("a"*40)
            source_directory.mkdir()
            source=source_directory/"sample.epro2"
            source.write_bytes(b"public epro2")
            source_hash=hashlib.sha256(source.read_bytes()).hexdigest()
            target=root/"local"/"drawing"/"public-projects"/source_hash
            args={"source_path":source.as_posix(),"project_directory":target.as_posix(),
                "expected_source_sha256":source_hash}

            code,normalized,_=client._action_script("import_local_epro2",args)

            self.assertEqual(normalized,args)
            self.assertIn("public-projects",code)
            with self.assertRaisesRegex(EdaClientError,"hash-named local project destination"):
                client._action_script("import_local_epro2",{**args,"project_directory":
                    (root/"local"/"drawing"/"public-projects"/"wrong").as_posix()})

    def test_cloud_epro2_import_is_fixed_to_the_isolated_hash_pinned_archive(self):
        client=EdaClient(executable="fixture-eda.exe",allow_drawing=True,
            action_dir=Path(__file__).resolve().parents[1]/"tools"/"eda_actions")
        root=Path(__file__).resolve().parents[1]
        args={"source_path":(root/"local"/"g0"/"source-project.epro2").as_posix(),
            "expected_source_sha256":"a"*64,"project_slug":"pcb-g0-epro2-20261126",
            "project_friendly_name":"PCB G0 EPRO2 test 2026-11-26"}
        code,normalized,_=client._action_script("import_cloud_epro2",args)
        self.assertEqual(normalized,args)
        self.assertIn('"New Project"',code)
        self.assertIn('"JLCEDA Pro"',code)
        self.assertIn("newProjectOwnerTeamUuid",code)
        self.assertIn('importOption:"ImportDocument"',code)
        for invalid in ({**args,"source_path":(root/"raw/private.epro2").as_posix()},
                        {**args,"project_slug":"BadSlug"},
                        {**args,"project_friendly_name":"x"}):
            with self.subTest(invalid=invalid),self.assertRaises(EdaClientError):
                client._action_script("import_cloud_epro2",invalid)

    def test_cli_empty_stdout_is_unsupported_even_at_exit_zero(self):
        process = FakeProcess(stdout=b"", stderr=b"app wrote an unrelated line", returncode=0)
        with patch("eda_client.subprocess.Popen", return_value=process):
            result = self.client()._run_cli(["doctor"], "doctor")
        self.assertEqual(result["status"], "unsupported")
        self.assertFalse(result["transport_ok"])
        self.assertEqual(result["business_status"], "unknown")

    def test_cli_nonzero_exit_cannot_be_overridden_by_ok_json(self):
        process = FakeProcess(stdout=encoded({"ok": True, "value": {"connected": True}}), returncode=2)
        with patch("eda_client.subprocess.Popen", return_value=process):
            result = self.client()._run_cli(["doctor"], "doctor")
        self.assertEqual(result["status"], "error")
        self.assertFalse(result["transport_ok"])

    def test_cli_requires_one_complete_json_envelope(self):
        for raw in (b'{"ok":true', b'hello\n{"ok":true,"value":{}}', b'{"ok":true}{}',
                    b'{"success":true}', b'{"ok":1,"value":{}}', b'{"ok":true,"value":NaN}'):
            with self.subTest(raw=raw), patch("eda_client.subprocess.Popen", return_value=FakeProcess(raw)):
                result = self.client()._run_cli(["doctor"], "doctor")
                self.assertEqual(result["status"], "unsupported")

    def test_cli_timeout_kills_bounded_process(self):
        process = FakeProcess(timeout=True)
        with patch("eda_client.subprocess.Popen", return_value=process):
            result = self.client(timeout=0.05)._run_cli(["doctor"], "doctor")
        self.assertTrue(process.killed)
        self.assertEqual(result["status"], "timeout")

    def test_cli_reader_does_not_wait_for_descendant_pipe_eof(self):
        envelope = json.dumps({"ok": True, "value": {"connected": True}})
        source = (
            "import subprocess,sys; "
            f"sys.stdout.write({envelope!r}); sys.stdout.flush(); "
            "subprocess.Popen([sys.executable,'-c','import time; time.sleep(0.5)'])"
        )
        real_popen = subprocess.Popen
        def launch_fixture(_arguments, **kwargs):
            return real_popen([sys.executable, "-c", source], **kwargs)

        with patch("eda_client.subprocess.Popen", side_effect=launch_fixture):
            result = self.client(timeout=2)._run_cli(["doctor"], "doctor")

        self.assertEqual(result["status"], "ok")
        self.assertTrue(result["transport_ok"])
        self.assertEqual(result["value"], {"connected": True})

    def test_fixed_action_can_request_a_bounded_longer_timeout(self):
        process=FakeProcess(stdout=encoded({"ok":True,"value":{"ok":True}}))
        with patch("eda_client.subprocess.Popen",return_value=process) as popen:
            result=self.client(timeout=25).invoke_script("inspect_environment","session-1",{},timeout_seconds=120)
        self.assertEqual(result["status"],"ok")
        self.assertEqual(process.wait_timeout,120)
        self.assertEqual(popen.call_args.args[0][-1],"120000")
        with self.assertRaises(EdaClientError):self.client().invoke_script("inspect_environment","session-1",{},timeout_seconds=601)

    def test_cli_oversized_stdout_and_stderr_are_rejected(self):
        for stream in ("stdout", "stderr"):
            process = FakeProcess(**{stream: b"x" * (MAX_OUTPUT_BYTES + 1)})
            with self.subTest(stream=stream), patch("eda_client.subprocess.Popen", return_value=process):
                result = self.client()._run_cli(["doctor"], "doctor")
                self.assertEqual(result["status"], "rejected")
                self.assertTrue(process.killed)

    def test_cli_passes_code_and_args_as_separate_no_shell_arguments(self):
        uuid = 'a"; globalThis.payloadWasExecuted=true; //'
        args = {"expected_document_uuid": uuid}
        process = FakeProcess(encoded({"ok": True, "value": {"ok": True, "status": "observed"}}))
        with patch("eda_client.subprocess.Popen", return_value=process) as popen:
            result = self.client().invoke_script("inspect_environment", "session-1", args)
        command = popen.call_args.args[0]
        self.assertEqual(command[0], "fixture-eda.exe")
        self.assertFalse(popen.call_args.kwargs["shell"])
        self.assertEqual(command[command.index("--code") + 1], self.body)
        self.assertNotIn(uuid, self.body)
        self.assertEqual(json.loads(command[command.index("--args") + 1]), args)
        self.assertEqual(result["status"], "observed")
        self.assertEqual(result["business_status"], "observed")

    def test_outer_ok_does_not_infer_board_pass_or_unknown_business_success(self):
        for value in (None, True, {}, {"unexpected": []}, {"status": {"unexpected": "shape"}},
                      {"ok": True, "status": {"unexpected": "shape"}}, {"ok": True, "status": "unrecognized"}):
            with self.subTest(value=value), patch("eda_client.subprocess.Popen", return_value=FakeProcess(encoded({"ok": True, "value": value}))):
                result = self.client().invoke_script("inspect_environment", "s1", {})
                self.assertEqual(result["status"], "unknown")
                self.assertEqual(result["business_status"], "unknown")
        for value, expected in (({"ok": False, "status": "unsupported"}, "unsupported"),
                                ({"ok": False, "status": "target_mismatch"}, "target_mismatch"),
                                ({"success": False}, "error")):
            with self.subTest(value=value), patch("eda_client.subprocess.Popen", return_value=FakeProcess(encoded({"ok": True, "value": value}))):
                self.assertEqual(self.client().invoke_script("inspect_environment", "s1", {})["status"], expected)
        with patch("eda_client.subprocess.Popen", return_value=FakeProcess(encoded({"ok": True, "value": {"ok": True, "status": "started", "job_id": "job"}}))):
            result=self.client(allow_drawing=True).invoke_script(
                "start_auto_route","s1",{"pcb_uuid":"p","expected_project_uuid":"j","expected_source_sha256":"a"*64,"routing_nets":["GND"],"layers":[15]})
        self.assertEqual(result["status"],"started")
        self.assertEqual(result["business_status"],"in_progress")

    def test_schema_limits_fixed_action_target_identity_and_drc_default(self):
        client = self.client()
        for action, args in (
            ("../arbitrary", {}), ("inspect_environment", {"code": "return true"}),
            ("export_connectivity", {}),
            ("export_connectivity", {"pcb_uuid": "p", "expected_project_uuid": "j", "expected_document_uuid": "d", "limit": 9}),
            ("export_connectivity", {"pcb_uuid": "p", "expected_project_uuid": "j", "expected_document_uuid": "d", "pad_offset": True}),
            ("inspect_drc", {"pcb_uuid": "p", "expected_project_uuid": "j", "expected_document_uuid": "d", "run": True}),
        ):
            with self.subTest(action=action, args=args), self.assertRaises(EdaClientError):
                client.invoke_script(action, "s1", args)
        process = FakeProcess(encoded({"ok": True, "value": {"ok": True, "status": "observed", "passed": False}}))
        with patch("eda_client.subprocess.Popen", return_value=process) as popen:
            result = client.invoke_script("inspect_drc", "s1", {"pcb_uuid": "p", "expected_project_uuid": "j", "expected_document_uuid": "d"})
        command = popen.call_args.args[0]
        self.assertIs(json.loads(command[command.index("--args") + 1])["run"], False)
        self.assertIs(result["value"]["passed"], False)
        self.assertNotIn("passed", result)

    def test_working_copy_focus_supports_project_identity_without_a_pcb(self):
        reviewed = Path(__file__).resolve().parents[1] / "tools" / "eda_actions" / "focus_working_copy.js"
        (self.actions / "focus_working_copy.js").write_text(
            reviewed.read_text(encoding="utf-8"), encoding="utf-8"
        )
        client = self.client(allow_drawing=True)

        code, normalized, _ = client._action_script("focus_working_copy", {})

        self.assertEqual(normalized, {})
        self.assertIn("getCurrentProjectInfo", code)
        self.assertIn("if (!a.pcb_uuid)", code)

        target = {"expected_project_uuid": "a" * 32, "pcb_uuid": "b" * 16}
        _, normalized_target, _ = client._action_script("focus_working_copy", target)
        self.assertEqual(normalized_target, target)

        for incomplete in (
            {"expected_project_uuid": "a" * 32},
            {"pcb_uuid": "b" * 16},
        ):
            with self.subTest(incomplete=incomplete), self.assertRaises(EdaClientError):
                client._action_script("focus_working_copy", incomplete)

    def test_schematic_only_pcb_creation_requires_exact_copy_and_one_attempt_id(self):
        reviewed = Path(__file__).resolve().parents[1] / "tools" / "eda_actions" / \
            "create_empty_pcb_for_schematic_only_board.js"
        (self.actions / reviewed.name).write_text(reviewed.read_text(encoding="utf-8"), encoding="utf-8")
        client = self.client(allow_drawing=True)
        args = {"expected_project_uuid":"a"*64,"board_name":"Board1",
            "schematic_uuid":"b"*16,"page_uuid":"c"*16,"attempt_id":"d"*32}

        code, normalized, _ = client._action_script("create_empty_pcb_for_schematic_only_board", args)

        self.assertEqual(normalized, args)
        self.assertIn("dmt_Pcb.createPcb(a.board_name)", code)
        self.assertIn("retry_allowed:false", code)
        for invalid in (
            {**args,"attempt_id":"bad"},
            {**args,"page_uuid":"bad"},
            {**args,"raw_code":"return true"},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(EdaClientError):
                client._action_script("create_empty_pcb_for_schematic_only_board", invalid)

    def test_schematic_only_pcb_action_is_in_the_fixed_drawing_allowlist(self):
        reviewed = Path(__file__).resolve().parents[1] / "tools" / "eda_actions" / \
            "create_empty_pcb_for_schematic_only_board.js"
        (self.actions / reviewed.name).write_text(reviewed.read_text(encoding="utf-8"), encoding="utf-8")
        client = self.client(allow_drawing=True)
        args = {"expected_project_uuid":"a"*64,"board_name":"Board1",
            "schematic_uuid":"b"*16,"page_uuid":"c"*16,"attempt_id":"d"*32}
        code, normalized, _ = client._action_script("create_empty_pcb_for_schematic_only_board", args)
        self.assertEqual(normalized,args)
        self.assertIn("dmt_Pcb.createPcb(a.board_name)",code)
        with self.assertRaises(EdaClientError):
            self.client()._action_script("create_empty_pcb_for_schematic_only_board",args)

    def test_source_no_connect_action_is_fixed_to_the_pinned_rp2040_pin(self):
        reviewed = Path(__file__).resolve().parents[1] / "tools" / "eda_actions" / \
            "mark_rp2040_source_no_connect.js"
        (self.actions / reviewed.name).write_text(reviewed.read_text(encoding="utf-8"), encoding="utf-8")
        client = self.client(allow_drawing=True)
        args = {"expected_project_uuid":"a"*64,"board_name":"Board1","pcb_uuid":"b"*16,
            "schematic_uuid":"c"*16,"page_uuid":"d"*16,
            "source_sha256":"b72204fe19d41573968c9c9178403c5ad20262923d339846dd24dffdd6306c25",
            "attempt_id":"e"*32}

        code, normalized, _ = client._action_script("mark_rp2040_source_no_connect", args)

        self.assertEqual(normalized,args)
        self.assertIn('"J1"',code)
        self.assertIn('"4"',code)
        self.assertIn("setState_NoConnected",code)
        self.assertIn("sch_Document.save",code)
        with self.assertRaises(EdaClientError):
            self.client()._action_script("mark_rp2040_source_no_connect",args)
        for invalid in (
            {**args,"source_sha256":"0"*64},
            {**args,"attempt_id":"bad"},
            {**args,"raw_code":"return true"},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(EdaClientError):
                client._action_script("mark_rp2040_source_no_connect",invalid)

    def test_apply_drawing_action_accepts_the_validated_layer_region_contract(self):
        client=self.client(allow_drawing=True)
        args={"pcb_uuid":"p","expected_project_uuid":"j","expected_source_sha256":"a"*64,
              "plan_id":"b"*32,"operations":[{"kind":"place_on_layer","component_id":"c","x":10,"y":20,"rotation":90,"layer":2}],
              "constraints":{"units":"mil","source":"fixture source","region":[0,0,100,100],
                "min_trace_width":4,"min_hole":10,"min_annular_ring":4}}
        _,normalized,_=client._action_script("apply_drawing_batch",args)
        self.assertEqual(normalized["constraints"],args["constraints"])
        with self.assertRaises(EdaClientError):client._action_script("apply_drawing_batch",{**args,"raw_code":"return true"})

    def test_placement_candidate_profile_is_bounded_and_placement_only(self):
        client=self.client(allow_drawing=True)
        base={"pcb_uuid":"p","expected_project_uuid":"j","expected_source_sha256":"a"*64,
              "plan_id":"b"*32,"operation_profile":"placement_candidate","placement_candidate_id":"c"*20,
              "expected_component_ids":["c"],
              "operations":[{"kind":"place_on_layer","component_id":"c","x":10,"y":20,"rotation":90,"layer":2}],
              "constraints":{"units":"mil","source":"fixture source","region":[0,0,100,100],
                "min_trace_width":4,"min_hole":10,"min_annular_ring":4}}
        normalized=client._action_script("apply_drawing_batch",base)[1]
        self.assertEqual(normalized["operation_profile"],"placement_candidate")
        with self.assertRaises(EdaClientError):
            client._action_script("apply_drawing_batch",{**base,"operations":[{"kind":"move","component_id":"c","x":10,"y":20}]})
        with self.assertRaises(EdaClientError):
            client._action_script("apply_drawing_batch",{**base,"operation_profile":"other"})
        with self.assertRaises(EdaClientError):
            client._action_script("apply_drawing_batch",{**base,"expected_component_ids":["another"]})
        operations=[{"kind":"place_on_layer","component_id":f"c{index}","x":10,"y":20,"rotation":90,"layer":2}
                    for index in range(21)]
        component_ids=[operation["component_id"] for operation in operations]
        client._action_script("apply_drawing_batch",{**base,"operations":operations,
            "expected_component_ids":component_ids})
        with self.assertRaisesRegex(EdaClientError,"20 operations"):
            client._action_script("apply_drawing_batch",{key:value for key,value in base.items()
                if key not in {"operation_profile","placement_candidate_id","expected_component_ids"}}
                | {"operations":operations})
        too_many=[{"kind":"place_on_layer","component_id":f"c{index}","x":10,"y":20,"rotation":90,"layer":2}
                  for index in range(65)]
        with self.assertRaisesRegex(EdaClientError,"64 operations"):
            client._action_script("apply_drawing_batch",{**base,"operations":too_many,
                "expected_component_ids":[f"c{index}" for index in range(65)]})

    def test_auto_router_and_export_actions_have_strict_arguments(self):
        client=self.client(allow_drawing=True)
        base={"pcb_uuid":"p","expected_project_uuid":"j","expected_source_sha256":"a"*64}
        invalid=[{"routing_nets":[],"layers":[15]},
                 {"routing_nets":["GND"],"layers":[True]},
                 {"routing_nets":[3],"layers":[15]},
                 {"routing_nets":["GND"],"layers":[15,15]}]
        for values in invalid:
            with self.subTest(values=values),self.assertRaises(EdaClientError):client._action_script("start_auto_route",{**base,**values})
        with self.assertRaises(EdaClientError):
            client._action_script("rebuild_copper_regions",{**base,"attempt_id":"bad"})
        rebuild,_,_=client._action_script("rebuild_copper_regions",{**base,"attempt_id":"b"*32})
        self.assertIn("rebuildAllCopperRegions",rebuild)
        one_pour={**base,"expected_non_pour_sha256":"c"*64,"pour_id":"pour-1","expected_layer":1,"expected_net":"GND","attempt_id":"d"*32}
        self.assertTrue(client._action_script("rebuild_one_copper_pour",one_pour)[0])
        for invalid_one in ({**one_pour,"expected_layer":True},{**one_pour,"pour_id":""},
                            {**one_pour,"expected_non_pour_sha256":"bad"}):
            with self.assertRaises(EdaClientError):client._action_script("rebuild_one_copper_pour",invalid_one)
        with self.assertRaises(EdaClientError):client._action_script("export_drawing_copy",{**base,"artifact_path":"..\\outside.epro2"})
        writer=EdaClient(action_dir=Path(__file__).resolve().parents[1]/"tools"/"eda_actions",allow_drawing=True)
        manufacturing={"pcb_uuid":"p","expected_project_uuid":"j","expected_source_sha256":"a"*64,
                        "artifact_directory":str(Path(__file__).resolve().parents[1]/"local"/"drawing"/"exports"/("pcb-"+"a"*32+"-"+"a"*16+"-"+"b"*16))}
        with self.assertRaises(EdaClientError):writer._action_script("export_manufacturing",manufacturing)
        output=Path(manufacturing["artifact_directory"]);output.mkdir(parents=True,exist_ok=True)
        self.addCleanup(output.rmdir)
        code,_,_=writer._action_script("export_manufacturing",manufacturing)
        self.assertIn("getGerberFile",code);self.assertIn("getPickAndPlaceFile",code)

    def test_reference_import_requires_public_source_and_explicit_new_project_destination(self):
        writer=EdaClient(action_dir=Path(__file__).resolve().parents[1]/"tools"/"eda_actions",allow_drawing=True)
        source=Path(__file__).resolve().parents[1]/"local"/"board-challenges"/"sources"/"rp2040-minimal"/"rp2040-minimal.zip"
        args={"source_path":str(source),"project_slug":"rp2040-minimal","project_friendly_name":"PCB visual reference - rp2040-minimal",
              "file_type":"KiCad","destination":"new_user_project"}
        code,_,_=writer._action_script("import_reference_project",args)
        self.assertIn("importProjectByProjectFile",code)
        self.assertIn("New Project",code)
        self.assertIn('importOption:"ImportDocument"',code)
        self.assertIn('"outcome_unknown"',code)
        for invalid in ({**args,"destination":"local"},{**args,"file_type":"unknown"},
                        {**args,"source_path":str(Path(__file__).resolve().parents[1]/"README.md")}):
            with self.subTest(invalid=invalid),self.assertRaises(EdaClientError):writer._action_script("import_reference_project",invalid)

    def test_fresh_board_action_requires_exact_source_pcb_and_schematic(self):
        writer=EdaClient(action_dir=Path(__file__).resolve().parents[1]/"tools"/"eda_actions",allow_drawing=True)
        args={"expected_project_uuid":"a"*32,"source_board_name":"reference","source_pcb_uuid":"a"*16,
              "schematic_uuid":"b"*32,"expected_component_count":10,
              "expected_schematic_component_count":37,"expected_pin_count":20,
              "expected_connectivity_signature_sha256":"c"*64}
        code,_,_=writer._action_script("create_board_from_schematic",args)
        self.assertIn("createBoard(layoutSchematicUuid)",code);self.assertIn("createPcb(layoutBoardName)",code)
        self.assertIn("importChanges(layoutSchematicUuid,true)",code);self.assertIn("layout_copied:false",code)
        self.assertIn("imported_pending_validation",code);self.assertIn("expected_connectivity_signature_sha256",code)
        with self.assertRaises(EdaClientError):writer._action_script("create_board_from_schematic",{**args,"source_pcb_uuid":"x"})

    def test_large_fixed_action_uses_temporary_code_file_and_removes_it_after_cli_returns(self):
        client=self.client(allow_drawing=True)
        args={"expected_project_uuid":"a"*32,"expected_document_uuid":"b"*16,"pcb_uuid":"b"*16,
              "source_board_name":"reference","source_pcb_uuid":"c"*16,"source_schematic_uuid":"d"*32,
              "layout_board_name":"layout","layout_schematic_uuid":"e"*32}
        observed={}
        def invoke(arguments,operation,timeout_seconds=None):
            observed["arguments"]=arguments
            code_file=Path(arguments[arguments.index("--code-file")+1])
            observed["path"]=code_file
            observed["source_bytes"]=code_file.stat().st_size
            observed["source_text"]=code_file.read_text(encoding="utf-8")
            self.assertNotIn("--code",arguments)
            return {"status":"ok","backend":"cli","value":{"ok":True,"status":"reopen_verified"},
                    "evidence":{"operation":operation}}
        with patch.object(client,"_run_cli",side_effect=invoke):
            result=client.invoke_script("verify_imported_board","session-1",args,backend="cli",timeout_seconds=120)
        self.assertEqual(result["status"],"reopen_verified")
        self.assertGreater(observed["source_bytes"],12*1024)
        self.assertIn("validateImportedBoard",observed["source_text"])
        self.assertFalse(observed["path"].exists())
        self.assertTrue(result["evidence"]["code_file_used"])

    def test_reopen_verification_action_is_fixed_and_exact_target_bound(self):
        writer=EdaClient(action_dir=Path(__file__).resolve().parents[1]/"tools"/"eda_actions",allow_drawing=True)
        args={"expected_project_uuid":"a"*32,"expected_document_uuid":"b"*16,"pcb_uuid":"b"*16,
              "source_board_name":"source","source_pcb_uuid":"c"*16,"source_schematic_uuid":"d"*16,
              "layout_board_name":"layout","layout_schematic_uuid":"e"*16}
        code,normalized,_=writer._action_script("verify_imported_board",args)
        self.assertEqual(normalized,args)
        self.assertIn("validateImportedBoard",code)
        self.assertIn("reopen_verified",code)
        with self.assertRaises(EdaClientError):
            writer._action_script("verify_imported_board",{**args,"expected_document_uuid":"f"*16})
        layered={**args,"expected_enabled_signal_layer_ids":[1,2,15,16]}
        layered_code,layered_args,_=writer._action_script("verify_imported_board",layered)
        self.assertEqual(layered_args,layered)
        self.assertIn("expected_enabled_signal_layer_ids",layered_code)
        for invalid in ([],[1],[1,1],[True,2],[1,2.5],[1,2,15,16,17,18,19,20,21]):
            with self.subTest(invalid=invalid),self.assertRaises(EdaClientError):
                writer._action_script("verify_imported_board",{**args,"expected_enabled_signal_layer_ids":invalid})

    def test_layout_recovery_accepts_missing_target_pcb_only_as_an_omitted_argument(self):
        writer=EdaClient(action_dir=Path(__file__).resolve().parents[1]/"tools"/"eda_actions",allow_drawing=True)
        args={"expected_project_uuid":"project","source_board_name":"reference","source_pcb_uuid":"a"*16,
              "source_schematic_uuid":"source-sch","layout_board_name":"layout","layout_schematic_uuid":"layout-sch"}
        code,normalized,_=writer._action_script("initialize_layout_board",args)
        self.assertNotIn("layout_pcb_uuid",normalized)
        self.assertIn("createPcb(a.layout_board_name)",code)
        self.assertIn("importChanges(a.layout_schematic_uuid,true)",code)
        with self.assertRaises(EdaClientError):
            writer._action_script("initialize_layout_board",{**args,"layout_pcb_uuid":""})

    def test_project_lookup_is_fixed_and_returns_only_exact_slug_matches(self):
        writer=EdaClient(action_dir=Path(__file__).resolve().parents[1]/"tools"/"eda_actions",allow_drawing=True)
        code,_,_=writer._action_script("inspect_project_by_slug",{"project_slug":"rp2040-minimal"})
        self.assertIn("getAllProjectsUuid",code)
        with self.assertRaises(EdaClientError):writer._action_script("inspect_project_by_slug",{"project_slug":"../other"})

    def test_g0_live_captures_are_read_only_and_require_exact_pcb_identity(self):
        writer=EdaClient(action_dir=Path(__file__).resolve().parents[1]/"tools"/"eda_actions")
        args={"expected_project_uuid":"a"*32,"expected_document_uuid":"b"*32,"pcb_uuid":"b"*32}
        for action in ("capture_native_netlist","capture_pcb_live_model","capture_schematic_live_pins","capture_library_mapping_sources"):
            action_args={**args}
            if action=="capture_schematic_live_pins":action_args.update({'expected_document_uuid':'c'*32,'board_name':'Board','schematic_uuid':'d'*32,'page_uuid':'c'*32})
            if action=="capture_library_mapping_sources":action_args['pairs']=[{'device_uuid':'d'*32,'footprint_uuid':'e'*32}]
            code,normalized,_=writer._action_script(action,action_args)
            self.assertEqual(normalized,action_args)
            self.assertIn("expected_project_uuid",code)
            if action=="capture_pcb_live_model":
                with self.assertRaises(EdaClientError):writer._action_script(action,{**args,"pcb_uuid":"c"*32})
            if action=="capture_schematic_live_pins":
                with self.assertRaises(EdaClientError):writer._action_script(action,{**action_args,"expected_document_uuid":"f"*32})
            if action=="capture_library_mapping_sources":
                with self.assertRaises(EdaClientError):writer._action_script(action,{**action_args,'pairs':[{'device_uuid':'../bad','footprint_uuid':'e'*32}]})
            with self.assertRaises(EdaClientError):writer._action_script(action,{**action_args,"unexpected":"raw code"})

    def test_open_project_by_uuid_uses_a_fixed_exact_project_action(self):
        writer=EdaClient(action_dir=Path(__file__).resolve().parents[1]/"tools"/"eda_actions")
        code,normalized,_=writer._action_script("open_project_by_uuid",{"expected_project_uuid":"project"})
        self.assertEqual(normalized,{"expected_project_uuid":"project"})
        self.assertIn("dmt_Project.openProject",code)
        self.assertIn("waitForReady",code)
        with self.assertRaises(EdaClientError):
            writer._action_script("open_project_by_uuid",{})

    def test_windows_batch_wrappers_are_not_shell_false_executables(self):
        for executable in ("lceda-pro.cmd", "easyeda-pro.bat", "runner.ps1"):
            with self.subTest(executable=executable), self.assertRaises(EdaClientError):
                EdaClient(executable=executable)

    def test_nonloopback_credentials_paths_queries_and_redirects_are_rejected(self):
        for origin in ("https://example.com", "http://192.168.1.2:49620", "http://user:password@127.0.0.1:49620",
                       "http://127.0.0.1:49620/path", "http://127.0.0.1:49620?token=secret", "file:///tmp/server"):
            with self.subTest(origin=origin), self.assertRaises(EdaClientError):
                self.client(bridge_url=origin)
        client = self.client(bridge_url="http://localhost:49620")
        self.assertEqual(client.bridge_url, "http://127.0.0.1:49620")
        redirect = HTTPError("http://127.0.0.1:49620/health", 302, "redirect", {}, None)
        with patch.object(client._opener, "open", side_effect=redirect):
            self.assertEqual(client._bridge_probe(client.bridge_url)["status"], "rejected")

    def test_http_identity_schema_size_and_timeout_fail_closed(self):
        client = self.client(bridge_url="http://127.0.0.1:49620")
        cases = [
            ({"service": "other", "edaConnected": True}, "unsupported"),
            ({"service": "easyeda-bridge", "edaConnected": False}, "unavailable"),
            ({"service": "easyeda-bridge"}, "unknown"),
            ({"service": "easyeda-bridge", "edaConnected": True}, "available"),
        ]
        for value, status in cases:
            with self.subTest(value=value), patch.object(client._opener, "open", return_value=FakeResponse(encoded(value))):
                self.assertEqual(client._bridge_probe(client.bridge_url)["status"], status)
        with patch.object(client._opener, "open", return_value=FakeResponse(b"x" * (MAX_OUTPUT_BYTES + 1))):
            self.assertEqual(client._bridge_probe(client.bridge_url)["status"], "rejected")
        with patch.object(client._opener, "open", side_effect=TimeoutError()):
            self.assertEqual(client._bridge_probe(client.bridge_url)["status"], "unavailable")

    def test_bridge_fixed_wrapper_has_json_literal_not_user_code(self):
        client = self.client(bridge_url="http://127.0.0.1:49620")
        dangerous_data = 'doc"};globalThis.evil=true;//\u2028tail'
        seen = []

        def opening(request, **_kwargs):
            seen.append(request)
            if request.full_url.endswith("/health"):
                return FakeResponse(encoded({"service": "easyeda-bridge", "edaConnected": True}))
            return FakeResponse(encoded({"success": True, "result": {"ok": True, "status": "observed"}, "windowId": "w1"}))

        with patch.object(client._opener, "open", side_effect=opening):
            result = client.invoke_script("inspect_environment", "w1", {"expected_document_uuid": dangerous_data}, backend="bridge")
        self.assertEqual(result["status"], "observed")
        execute = next(r for r in seen if r.full_url.endswith("/execute"))
        payload = json.loads(execute.data)
        self.assertEqual(payload["windowId"], "w1")
        self.assertIn(self.body, payload["code"])
        self.assertIn(json.dumps({"expected_document_uuid": dangerous_data}, ensure_ascii=True, separators=(",", ":")), payload["code"])
        self.assertNotIn(dangerous_data, payload["code"])
        self.assertNotIn("\u2028", payload["code"])

    def test_cli_and_bridge_return_values_do_not_expose_credentials(self):
        body = {"ok": True, "status": "observed", "api_key": "secretvalue", "nested": {"Authorization": "Bearer abc"},
                "logs": ["password=leak"], "note": "token=abcd", "source": "https://u:passwd@site.invalid/"}
        with patch("eda_client.subprocess.Popen", return_value=FakeProcess(encoded({"ok": True, "value": body}))):
            result = self.client().invoke_script("inspect_environment", "s1", {})
        text = json.dumps(result)
        for credential in ("secretvalue", "Bearer abc", "password=leak", "token=abcd", "u:passwd"):
            self.assertNotIn(credential, text)
        self.assertEqual(result["value"]["api_key"], "[redacted]")

    def test_probe_scans_only_known_ports_without_mutating_routes(self):
        client = self.client()
        routes = []

        def http(origin, path, **_kwargs):
            routes.append((origin, path))
            return {"status": "ok", "backend": "bridge", "transport_ok": True, "business_status": "unknown",
                    "value": {"service": "easyeda-bridge", "edaConnected": origin.endswith(":49625")},
                    "evidence": {"route": path, "origin": origin}}

        with patch("eda_client.subprocess.Popen", return_value=FakeProcess(b"")), patch.object(client, "_http_json", side_effect=http):
            result = client.probe()
        self.assertEqual(result["status"], "available")
        self.assertEqual(len(routes), 10)
        self.assertEqual({int(o.rsplit(":", 1)[1]) for o, _p in routes}, set(range(49620, 49630)))
        self.assertEqual({p for _o, p in routes}, {"/health"})
        self.assertFalse(result["capabilities"]["writes"])
        self.assertFalse(result["capabilities"]["runtime_apis_verified"])

    def test_native_cli_sessions_and_bridge_windows_are_read_without_selection(self):
        client = self.client(bridge_url="http://127.0.0.1:49620")
        seen = []

        def opening(request, **_kwargs):
            seen.append((request.method, request.full_url))
            if request.full_url.endswith("/health"):
                return FakeResponse(encoded({"service": "easyeda-bridge", "edaConnected": True}))
            return FakeResponse(encoded({"windows": [{"windowId": "w1", "connected": True, "active": False}], "count": 1}))

        process = FakeProcess(encoded({"ok": True, "value": [{"sessionId": "s1", "title": "Board", "status": "alive"}]}))
        with patch("eda_client.subprocess.Popen", return_value=process) as popen, patch.object(client._opener, "open", side_effect=opening):
            result = client.list_sessions()
        self.assertEqual(popen.call_args.args[0], ["fixture-eda.exe", "session", "list"])
        self.assertEqual([(s["session_id"], s["backend"]) for s in result["sessions"]], [("s1", "cli"), ("w1", "bridge")])
        self.assertEqual({m for m, _u in seen}, {"GET"})
        self.assertTrue(all("/eda-windows/select" not in u for _m, u in seen))

    def test_native_cli_session_list_retries_one_explicit_output_timeout(self):
        client=self.client()
        responses=[
            {"status":"unsupported","backend":"cli","transport_ok":False,
             "reason":"CLI output streams did not close within the local limit."},
            {"status":"ok","backend":"cli","transport_ok":True,
             "value":[{"sessionId":"s1","status":"alive","path":"D:/copy.eprj3","origin":"cli","headless":True}]},
        ]

        def run_cli(*_args,**_kwargs):
            return responses.pop(0)
        with patch.object(client,"_run_cli",side_effect=run_cli) as run:
            result=client.list_sessions()

        self.assertEqual(result["status"],"ok")
        self.assertEqual([item["session_id"] for item in result["sessions"]], ["s1"])
        self.assertEqual(run.call_count,2)
        self.assertEqual(run.call_args_list[0].args[0], ["session","list"])
        self.assertEqual(run.call_args_list[1].args[0], ["session","list"])


if __name__ == "__main__":
    unittest.main()
