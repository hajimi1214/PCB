import hashlib
import base64
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
import zipfile
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import drawing
from drawing import DrawingService,DrawingError,copper_readback_signature,validate_operations,digest,native_schematic_connectivity_signature
from eda_client import EdaClient,EdaClientError
from tests.test_placement_eda_adapter import adapter_inputs

LIMITS={'units':'mil','source':'test fixture constraints only','region':[0,0,1000,1000],
        'min_trace_width':6,'min_hole':12,'min_annular_ring':6}
MOVE={'kind':'move','component_id':'c1','x':200,'y':300}
LINE={'kind':'line','net':'GND','layer':15,'x1':100,'y1':100,'x2':200,'y2':100,'width':6}
VIA={'kind':'via','net':'GND','x':200,'y':100,'hole':12,'diameter':24}
TEST_PAD_GEOMETRY={"shape":"RECT","size_mil":[10,10],"hole_diameter_mil":None,"metallization":True}

def placement_pad(source_id,native_id,number_value,x,y,geometry=None):
    return {"source_pad_id":source_id,"native_pad_id":native_id,"number":number_value,
            "x":x,"y":y,"geometry":dict(geometry or TEST_PAD_GEOMETRY)}

def snapshot():
    return {'ok':True,'source':'fixture PCB source','source_sha256':digest(b'fixture PCB source'),
            'semantic_source_sha256':digest(b'fixture semantic PCB source'),
            'non_pour_semantic_source_sha256':digest(b'fixture non-pour PCB source'),
            'components':[{'id':'c1','x':100,'y':100,'layer':1,'rotation':0,'locked':False,
                           'pads':[{'id':'pad1','number':None,'net':None,'x':95,'y':100,'layer':1,
                                    'pad_shape':['RECT',10,10],'hole':None,'metallization':True},
                                   {'id':'pad2','number':None,'net':None,'x':105,'y':100,'layer':1,
                                    'pad_shape':['RECT',10,10],'hole':None,'metallization':True}]}],
            'nets':['GND'],'layers':[{'id':1,'type':'SIGNAL','layerStatus':1,'locked':False},
                                     {'id':15,'type':'SIGNAL','layerStatus':1,'locked':False}],
            'outline_layer':{'id':11,'type':'OTHER','layerStatus':1,'locked':False},
            'outline_primitive_ids':[]}

def manufacturing_state():
    value=snapshot()
    value['layers'].extend([
        {'id':2,'type':'SIGNAL','layerStatus':1,'locked':False},
        {'id':3,'type':'SIGNAL','layerStatus':1,'locked':False},
    ])
    return value

def manufacturing_copper_state():
    return {'ok':True,'read_only':True,'non_pour_source_sha256':digest(b'fixture non-pour PCB source'),
            'pour_outline_count':1,'inspected_pour_count':1,'all_pours_fill_readback_supported':True,
            'pours':[{'primitive_id':'pour-1','layer':1,'net':'GND','name':'GND',
                      'poured_object_present':True,'fill_readback_supported':True,
                      'current_fill_count':1,'currently_filled_count':1,'unknown_fill_count':0}]}

def manufacturing_export_receipt(args,paths,source_sha256_after=None):
    copper=manufacturing_copper_state()['pours']
    source_sha256_after=source_sha256_after or args['expected_source_sha256']
    return {'ok':True,'pcb_uuid':args['pcb_uuid'],'project_uuid':args['expected_project_uuid'],
            'source_sha256':args['expected_source_sha256'],'source_sha256_before':args['expected_source_sha256'],
            'source_sha256_after':source_sha256_after,
            'non_pour_source_sha256_before':digest(b'fixture non-pour PCB source'),
            'non_pour_source_sha256_after':digest(b'fixture non-pour PCB source'),'design_records_stable':True,
            'copper_fill_snapshot_before':copper,'copper_fill_snapshot_after':copper,
            'gerber_profile':'JLCEDA one-click defaults',
            'files':[{'kind':kind,'name':path.name,'bytes':path.stat().st_size,'sha256':digest(path.read_bytes())}
                     for kind,path in paths.items()]}

def write_manufacturing_fixtures(directory):
    directory.mkdir(parents=True,exist_ok=True)
    gerber=directory/'Gerber.zip'
    with zipfile.ZipFile(gerber,'w') as archive:
        for name in ('Top.GTL','Bottom.GBL','Inner1.G1','Inner2.G2'):
            archive.writestr(name,'%TF.FileFunction,Copper,L1,Top*%\nM02*\n')
        archive.writestr('Outline.GKO','%TF.FileFunction,Profile*%\nM02*\n')
        archive.writestr('Drill.PTH.DRL','M48\nM30\n')
    bom=directory/'BOM.xlsx'
    with zipfile.ZipFile(bom,'w') as archive:
        archive.writestr('[Content_Types].xml','<Types/>')
        archive.writestr('xl/workbook.xml','<workbook/>')
        archive.writestr('xl/worksheets/sheet1.xml','<worksheet><sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>Designator</t></is></c><c r="B1" t="inlineStr"><is><t>Quantity</t></is></c></row><row r="2"><c r="A2" t="inlineStr"><is><t>U1</t></is></c><c r="B2"><v>1</v></c></row></sheetData></worksheet>')
    pnp=directory/'PickAndPlace.tsv'
    pnp.write_bytes(b'\xff\xfe'+ 'Reference\tX\tY\tRotation\tLayer\nU1\t1.0mm\t2.0mm\t0\tT\n'.encode('utf-16le'))
    return {'gerber':gerber,'bom':bom,'pick_and_place':pnp}

class DrawingTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.client=Mock();self.service=DrawingService(self.root,self.client)
        self.opened=None
        def cli(args,_operation,**_kwargs):
            if args[0]=='open':
                if '--path' in args:
                    self.opened=args[args.index('--path')+1]
                    return {'status':'ok','value':{'sessionId':'session','path':self.opened}}
                return {'status':'ok','value':{'sessionId':'verify-session','path':'','origin':'cli','headless':True}}
            if args[0]=='session' and len(args)>1 and args[1]=='close':
                return {'status':'ok','value':True}
            return {'status':'ok','value':[{'sessionId':'session','path':self.opened,'origin':'cli','status':'alive'}]}
        self.client._run_cli.side_effect=cli
        def invoke(action,_sid,args,**_):
            if action=='inspect_environment':v={'ok':True,'capabilities':{
                'pcb_Document.startAutoRouting':True,'pcb_Document.getAutoJobStatus':True,'pcb_Document.cancelAutoJob':True,
                'pcb_Document.getAutoJobLog':True,'pcb_Document.getRatlines':True,'sys_FileManager.getDocumentSource':True,
                'pcb_Document.beginCommandGroup':True,'pcb_Document.commitCommandGroup':True,'pcb_Document.rollbackCommandGroup':True,
                'pcb_PrimitiveComponent.modify':True,'pcb_PrimitiveComponent.get':True,
                'pcb_PrimitiveLine.create':True,'pcb_PrimitiveLine.get':True,'pcb_PrimitiveVia.create':True,'pcb_PrimitiveVia.get':True}}
            elif action=='focus_working_copy':v={'ok':True,'project_uuid':'project'}
            elif action=='drawing_state':v=snapshot()
            else:v={'ok':True,'status':'completed','source':'after','source_sha256':digest(b'after'),'drc_required':True}
            return {'status':'observed','value':v}
        self.client.invoke_script.side_effect=invoke

    def test_native_copy_session_binding_retries_one_pipe_close_race(self):
        copy_id="a"*32
        project_path=self.root/"local"/"drawing"/"copies"/copy_id/"project.eprj3"
        project_path.parent.mkdir(parents=True)
        project_path.write_text("native project index",encoding="utf-8")
        record={"copy_id":copy_id,"path":str(project_path),"session_id":"session",
                "workspace_kind":"native_copy"}
        self.client._run_cli.side_effect=[
            {"status":"unsupported","reason":"CLI output streams did not close within the local limit."},
            {"status":"ok","value":[{"sessionId":"session","status":"alive","origin":"cli",
                                          "path":str(project_path)}]},
        ]

        self.service.bound(record)

        self.assertEqual(self.client._run_cli.call_count,2)
        self.assertEqual(self.client._run_cli.call_args_list[0].args,
                         (["session","list"],"verify_copy_session"))
        self.assertEqual(self.client._run_cli.call_args_list[1].args,
                         (["session","list"],"verify_copy_session_retry"))

    def _register_rp2040_local_kicad_source(self):
        source=self.root/drawing.RP2040_LOCAL_KICAD_ARCHIVE_PATH
        source.parent.mkdir(parents=True)
        with zipfile.ZipFile(source,"w") as archive:
            prefix="RPI-RP2040-MINIMAL_R3-S1_public/"
            archive.writestr(prefix+"LICENSE.txt","MIT License\nPermission is hereby granted\n")
            archive.writestr(prefix+"RPI-RP2040-MINIMAL_R3-S1.kicad_pcb","(kicad_pcb)\n")
            archive.writestr(prefix+"RPI-RP2040-MINIMAL_R3-S1.kicad_sch","(kicad_sch)\n")
            archive.writestr(prefix+"RPI-RP2040-MINIMAL_R3-S1.kicad_pro","{}\n")
        archive_sha=digest(source.read_bytes())
        license_path=self.root/"research/cases/snapshots/rp2040-LICENSE.txt"
        license_path.parent.mkdir(parents=True,exist_ok=True)
        license_bytes=b"MIT License\nCopyright (c) 2026 Raspberry Pi Ltd\nPermission is hereby granted\n"
        license_path.write_bytes(license_bytes)
        license_row={
            "id":drawing.RP2040_LOCAL_KICAD_LICENSE_ID,
            "title":"Raspberry Pi RP2040 Minimal Design Example — MIT License",
            "url":"https://datasheets.raspberrypi.com/rp2040/Minimal-KiCAD.zip",
            "local_path":"research/cases/snapshots/rp2040-LICENSE.txt",
            "sha256":digest(license_bytes),"retrieved_at":"2026-11-21T08:15:18Z",
            "authority":"Raspberry Pi official public hardware package",
            "license_or_terms":"MIT; upstream package license snapshot.",
            "claims":["The package contains the upstream MIT license."],
            "limitations":["The license does not verify PCB design correctness."],
        }
        receipt_path=self.root/drawing.RP2040_LOCAL_KICAD_RECEIPT_PATH
        receipt_path.parent.mkdir(parents=True,exist_ok=True)
        receipt={
            "format":"RP2040 Pro-compatible KiCad archive receipt v1",
            "source_license_id":drawing.RP2040_LOCAL_KICAD_LICENSE_ID,
            "public_archive_url":"https://datasheets.raspberrypi.com/rp2040/Minimal-KiCAD.zip",
            "ignored_local_artifact":drawing.RP2040_LOCAL_KICAD_ARCHIVE_PATH,
            "sha256":archive_sha,"bytes":source.stat().st_size,
            "file_type":"KiCad","native_output_format":"EPRJ3",
        }
        receipt_path.write_text(json.dumps(receipt),encoding="utf-8")
        archive_row={
            "id":drawing.RP2040_LOCAL_KICAD_SOURCE_ID,
            "title":"Raspberry Pi RP2040 Minimal Example — pinned Pro-compatible KiCad archive",
            "url":"https://datasheets.raspberrypi.com/rp2040/Minimal-KiCAD.zip",
            "local_path":drawing.RP2040_LOCAL_KICAD_RECEIPT_PATH,
            "sha256":digest(receipt_path.read_bytes()),"retrieved_at":"2026-12-01T00:00:00Z",
            "authority":"Raspberry Pi official MIT-licensed hardware package",
            "license_or_terms":"MIT, as bound by the registered package license record.",
            "claims":["Hash-pinned KiCad archive approved for isolated local EPRJ3 import."],
            "limitations":["Local EPRJ3 import does not verify Device, Footprint or Pin-to-Pad mappings."],
        }
        registry=self.root/"research/cases/sources.json"
        registry.parent.mkdir(parents=True,exist_ok=True)
        registry.write_text(json.dumps([license_row,archive_row]),encoding="utf-8")
        return source,archive_sha

    def _prepare_rp2040_no_connect_resume_fixture(self, creation_id="a"*32, copy_id="b"*32, binding_v2=False):
        import shutil
        project_relative=Path("local/board-challenges/native-projects/rp2040-schematic-only-eprj3-20261203")
        source_root=Path(__file__).resolve().parents[1]/project_relative
        project_directory=("RP2040-Minimal-Schematic-Bound-Physical-34-v2-20261203.eprj3" if binding_v2 else
            "RP2040-Minimal-Schematic-Bound-Physical-34-20261203.eprj3")
        binding_receipt_name=("physical-board-34-binding-v2-receipt-20261203.json" if binding_v2 else
            "physical-board-34-binding-receipt-20261203.json")
        for relative in (drawing.RP2040_SOURCE_SCHEMATIC_PATH.replace("local/board-challenges/native-projects/rp2040-schematic-only-eprj3-20261203/",""),
                         "conversion-receipt.json",binding_receipt_name):
            source=source_root/relative
            target=self.root/project_relative/relative
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(source,target)
        binding_relative=(drawing.RP2040_PHYSICAL_34_BINDING_V2_RECEIPT_PATH if binding_v2 else
            drawing.RP2040_PHYSICAL_34_BINDING_RECEIPT_PATH)
        binding=json.loads((self.root/binding_relative).read_text(encoding="utf-8"))
        binding_output=self.root/project_relative/project_directory
        shutil.copytree(source_root/project_directory,binding_output)
        binding["output_project"]=str(binding_output)
        (self.root/binding_relative).write_text(json.dumps(binding),encoding="utf-8")
        copy_dir=self.service.base/"copies"/copy_id;copy_dir.mkdir(parents=True)
        native_index=copy_dir/"RPI-RP2040-MINIMAL_R3-S1.eprj3"
        native_index.write_text("{}",encoding="utf-8")
        self.opened=str(native_index)
        record={"copy_id":copy_id,"path":str(native_index),"session_id":"session","original_hashes":{},
            "original_path":(self.root/project_relative/project_directory/
                "RPI-RP2040-MINIMAL_R3-S1.eprj3").relative_to(self.root).as_posix(),
            "workspace_kind":"native_copy","project_uuid":"c"*64,
            "source_board_name":"Board1","source_pcb_uuid":"1"*16,
            "source_schematic_uuid":"2"*16,"source_page_uuid":"3"*16}
        record["original_hashes"]={item["path"]:item["sha256"] for item in binding["output_files"]}
        self.service.write(self.service.base/"copies"/f"{copy_id}.json",record)
        page_source=self.root/"local/source/rp2040.sch"
        page_source.parent.mkdir(parents=True,exist_ok=True)
        page_source.write_text("source",encoding="utf-8")
        components={}
        for component_index in range(37):
            reference="J1" if component_index==0 else f"C{component_index}"
            pin_count=11 if reference=="J1" else (16 if component_index==1 else 5)
            pins={}
            for pin_index in range(1,pin_count+1):
                number=str(pin_index)
                pins[number]={"number":number,"name":("ID" if reference=="J1" and number=="4" else f"P{number}"),
                    "net":"" if reference=="J1" and number=="4" else "GND","pinClass":"","pinDifferentialPairClass":""}
            components[reference]={"props":{"Designator":reference,"Unique ID":reference,
                "Device":f"device-{reference}","Footprint":f"footprint-{reference}","Convert to PCB":"yes"},
                "pinInfoMap":pins}
        source_netlist={"projectId":"c"*64,"components":components}
        netlist_path=self.root/"local/eda-snapshots/source.sch.netlist.json"
        netlist_path.parent.mkdir(parents=True,exist_ok=True)
        netlist_bytes=json.dumps(source_netlist,separators=(",",":")).encode("utf-8")
        netlist_path.write_bytes(netlist_bytes)
        signature=native_schematic_connectivity_signature(source_netlist)
        baseline_path=self.service.base/"board-creations"/f"{creation_id}.baseline.json"
        baseline_path.parent.mkdir(parents=True,exist_ok=True)
        baseline={"sha256":"d"*64,"source_schematic_native_netlist":{
            "path":netlist_path.relative_to(self.root).as_posix(),"sha256":digest(netlist_bytes),
            "bytes":len(netlist_bytes),"connectivity_signature":signature}}
        baseline_path.write_text(json.dumps(baseline),encoding="utf-8")
        result_path=self.service.base/"board-creations"/f"{creation_id}.result.json"
        imported={"ok":True,"status":"imported_pending_validation","project_uuid":"c"*64,
            "source_board_name":"Board1","source_pcb_uuid":"1"*16,"source_schematic_uuid":"2"*16,
            "board_name":"Board1_1","pcb_uuid":"4"*16,"schematic_uuid":"5"*16,
            "expected_component_count":34,"component_count":34,"expected_schematic_component_count":37,
            "expected_pin_count":202,"imported_schematic_connectivity_signature_sha256":signature["sha256"],
            "copied_schematic_native_netlist_sha256":"e"*64,"import_returned":True,
            "layout_ready_for_placement":False}
        result_path.write_text(json.dumps({"creation_id":creation_id,"copy_id":copy_id,"project_uuid":"c"*64,
            "status":"validation_failed","baseline_path":baseline_path.relative_to(self.root).as_posix(),
            "import_checkpoint":imported}),encoding="utf-8")
        return {"creation_id":creation_id,"copy_id":copy_id,"record":record,"source_netlist":source_netlist,
            "source_signature":signature,"imported":imported,"binding":binding}

    def test_rp2040_no_connect_transfer_is_source_bound_and_non_replayable(self):
        fixture=self._prepare_rp2040_no_connect_resume_fixture()
        calls=[]
        signature=fixture["source_signature"]
        def invoke(action,session_id,args,**kwargs):
            calls.append(action)
            if action=="inspect_project":
                return {"status":"observed","value":{"ok":True,"project":{"uuid":"c"*64},"boards":[{
                    "name":"Board1_1","project_uuid":"c"*64,"pcb":{"uuid":"4"*16},
                    "schematic":{"uuid":"5"*16,"pages":[{"uuid":"6"*16,"name":"P1"}]}}]}}
            if action=="mark_rp2040_source_no_connect":
                self.assertEqual(args["source_sha256"],drawing.RP2040_SOURCE_SCHEMATIC_SHA256)
                self.assertEqual(args["page_uuid"],"6"*16)
                return {"status":"observed","evidence":{"script_sha256":"f"*64},"value":{
                    "ok":True,"status":"source_verified_no_connect_marked","attempt_id":args["attempt_id"],
                    "source_sha256":drawing.RP2040_SOURCE_SCHEMATIC_SHA256,"project_uuid":"c"*64,
                    "board_name":"Board1_1","pcb_uuid":"4"*16,"schematic_uuid":"5"*16,
                    "page_uuid":"6"*16,"designator":"J1","pin_number":"4","pin_primitive_id":"pin-j1-4",
                    "before_no_connected":False,"after_no_connected":True,"save_returned_true":True,
                    "source_page_sha256_before":"a"*64,"source_page_sha256_after":"b"*64,
                    "native_netlist_sha256_before":"e"*64,"native_netlist_sha256_after":"9"*64,
                    "connectivity_signature_sha256_before":signature["sha256"],
                    "connectivity_signature_sha256_after":signature["sha256"],
                    "schematic_component_count":37,"schematic_pin_count":202,"retry_allowed":False}}
            raise AssertionError(action)
        self.client.invoke_script.side_effect=invoke

        result=self.service.apply_rp2040_source_no_connect(fixture["copy_id"],fixture["creation_id"])

        self.assertEqual(result["status"],"source_no_connect_marked")
        self.assertEqual(result["page_uuid"],"6"*16)
        self.assertEqual(result["connectivity_signature_sha256"],signature["sha256"])
        self.assertEqual(calls,["inspect_project","mark_rp2040_source_no_connect"])
        with self.assertRaisesRegex(DrawingError,"already has a No-Connect attempt"):
            self.service.apply_rp2040_source_no_connect(fixture["copy_id"],fixture["creation_id"])
        self.assertEqual(calls,["inspect_project","mark_rp2040_source_no_connect"])

    def test_rp2040_no_connect_transfer_refuses_forged_import_checkpoint(self):
        fixture=self._prepare_rp2040_no_connect_resume_fixture(binding_v2=True)
        path=self.service.base/"board-creations"/f"{fixture['creation_id']}.result.json"
        value=json.loads(path.read_text(encoding="utf-8"));value["import_checkpoint"]["component_count"]=33
        path.write_text(json.dumps(value),encoding="utf-8")

        with self.assertRaisesRegex(DrawingError,"34-component RP2040 target"):
            self.service.apply_rp2040_source_no_connect(fixture["copy_id"],fixture["creation_id"])

        self.client.invoke_script.assert_not_called()

    def test_rp2040_no_connect_transfer_accepts_only_hash_verified_v2_copy_before_action(self):
        fixture=self._prepare_rp2040_no_connect_resume_fixture(binding_v2=True)
        calls=[]
        def invoke(action,_session,args,**_kwargs):
            calls.append(action)
            if action=="inspect_project":
                return {"status":"observed","value":{"ok":True,"project":{"uuid":"c"*64},"boards":[{
                    "name":"Board1_1","project_uuid":"c"*64,"pcb":{"uuid":"4"*16},
                    "schematic":{"uuid":"5"*16,"pages":[{"uuid":"6"*16,"name":"P1"}]}}]}}
            if action=="mark_rp2040_source_no_connect":
                return {"status":"unsupported","value":{"ok":False,"status":"unsupported",
                    "write_started":False,"retry_allowed":True,"reason":"simulated action preflight stop"}}
            raise AssertionError(action)
        self.client.invoke_script.side_effect=invoke

        result=self.service.apply_rp2040_source_no_connect(fixture["copy_id"],fixture["creation_id"])

        self.assertEqual(result["status"],"precondition_failed_no_write")
        self.assertEqual(calls,["inspect_project","mark_rp2040_source_no_connect"])
        attempt=list((self.service.base/"board-creations").glob(f"{fixture['creation_id']}.no-connect-*.attempt.json"))
        self.assertEqual(len(attempt),1)

    def test_rp2040_import_validation_resume_never_replays_import_changes(self):
        fixture=self._prepare_rp2040_no_connect_resume_fixture()
        creation_id=fixture["creation_id"];copy_id=fixture["copy_id"];signature=fixture["source_signature"]
        creations=self.service.base/"board-creations"
        transfer={"ok":True,"status":"source_verified_no_connect_marked",
            "source_sha256":drawing.RP2040_SOURCE_SCHEMATIC_SHA256,"designator":"J1","pin_number":"4",
            "before_no_connected":False,"after_no_connected":True,"save_returned_true":True,
            "native_netlist_sha256_before":"e"*64,"native_netlist_sha256_after":"9"*64,
            "connectivity_signature_sha256_before":signature["sha256"],
            "connectivity_signature_sha256_after":signature["sha256"],
            "source_page_sha256_before":"a"*64,"source_page_sha256_after":"b"*64}
        no_connect_result={"status":"source_no_connect_marked","copy_id":copy_id,"creation_id":creation_id,
            "write_started":True,"retry_allowed":False,"result_path":f"local/drawing/board-creations/{creation_id}.no-connect-1.result.json",
            "eda_result":transfer}
        (creations/f"{creation_id}.no-connect-1.result.json").write_text(json.dumps(no_connect_result),encoding="utf-8")
        self.service.bound=Mock()
        def validate(_record,_creation_id,_value,_source_netlist,_source_signature,_baseline_sha,evidence_path):
            evidence={"creation_id":creation_id,"copy_id":copy_id,"layout_pcb_uuid":fixture["imported"]["pcb_uuid"],
                "g0_acceptance_status":"pending_independent_reopen","validation":{"comparison_status":"pass"}}
            evidence_path.write_text(json.dumps(evidence),encoding="utf-8")
            return {"validation":{"comparison_status":"pass","counts":{"expected_components":34}},
                "library_validation":{"status":"pass","pair_count":19},
                "evidence_path":evidence_path.relative_to(self.root).as_posix()}
        def reopen(_record,_creation_id,_board_name,_pcb_uuid,_schematic_uuid,_library):
            report=self.service.base/"board-creations"/f"{creation_id}.resume-reopen.json"
            report.write_text("{}",encoding="utf-8")
            return {"reopen_validation":{"comparison_status":"pass"},
                "final_report_path":report.relative_to(self.root).as_posix(),
                "final_report_sha256":digest(report.read_bytes())}
        self.service._validate_created_import=Mock(side_effect=validate)
        self.service._verify_saved_board_in_fresh_session=Mock(side_effect=reopen)

        result=self.service.resume_rp2040_schematic_import_validation(copy_id,creation_id)

        self.assertEqual(result["status"],"g0_complete")
        self.assertEqual(result["same_session_comparison"],"pass")
        self.assertEqual(result["independent_reopen_comparison"],"pass")
        self.assertEqual(self.service._validate_created_import.call_count,1)
        self.assertEqual(self.service._verify_saved_board_in_fresh_session.call_count,1)
        self.client.invoke_script.assert_not_called()
        updated=json.loads((self.service.base/"copies"/f"{copy_id}.json").read_text(encoding="utf-8"))
        self.assertEqual(updated["layout_pcb_uuid"],fixture["imported"]["pcb_uuid"])
        self.assertFalse(updated["layout_ready_for_placement"])
        cleanup=json.loads((creations/f"{copy_id}.cleanup-documents.json").read_text(encoding="utf-8"))
        self.assertEqual(len(cleanup["documents"]),1)

    def test_fresh_reopen_recovers_one_explicit_project_open_rejection(self):
        project_uuid="project-uuid"
        self.client.invoke_script.side_effect=[
            {"status":"rejected","transport_ok":True,"business_status":"failed",
             "value":{"ok":False,"status":"rejected","read_only":True}},
            {"status":"unavailable","transport_ok":True,"business_status":"unavailable",
             "value":{"ok":False,"status":"unavailable","reason":"No current project is selected in EDA."}},
            {"status":"observed","transport_ok":True,"business_status":"observed",
             "value":{"ok":True,"status":"observed","read_only":True,"project_uuid":project_uuid,
                      "already_open":False}},
        ]

        result=self.service._open_project_for_fresh_verification("verify-session",project_uuid)

        self.assertEqual(result["value"]["project_uuid"],project_uuid)
        self.assertTrue(result["recovered_after_rejection"])
        self.assertEqual(len(result["open_attempts"]),2)
        self.assertEqual(result["recovery_inspection"]["value"]["status"],"unavailable")
        self.assertEqual([call.args[0] for call in self.client.invoke_script.call_args_list],
                         ["open_project_by_uuid","inspect_project","open_project_by_uuid"])

    def test_fresh_reopen_accepts_exact_project_confirmed_by_read_only_inspection(self):
        project_uuid="project-uuid"
        self.client.invoke_script.side_effect=[
            {"status":"rejected","transport_ok":True,"business_status":"failed",
             "value":{"ok":False,"status":"rejected","read_only":True}},
            {"status":"observed","transport_ok":True,"business_status":"observed",
             "value":{"ok":True,"status":"observed","read_only":True,
                      "project":{"uuid":project_uuid,"name":"fixture"}}},
        ]

        result=self.service._open_project_for_fresh_verification("verify-session",project_uuid)

        self.assertEqual(result["value"]["project_uuid"],project_uuid)
        self.assertEqual(result["value"]["confirmed_by"],"inspect_project")
        self.assertTrue(result["recovered_after_rejection"])
        self.assertEqual(len(result["open_attempts"]),1)
        self.assertEqual([call.args[0] for call in self.client.invoke_script.call_args_list],
                         ["open_project_by_uuid","inspect_project"])

    def test_fresh_reopen_does_not_retry_unknown_project_open_outcome(self):
        self.client.invoke_script.return_value={"status":"error","transport_ok":False,
            "business_status":"unknown","value":None}

        result=self.service._open_project_for_fresh_verification("verify-session","project-uuid")

        self.assertFalse(result["recovered_after_rejection"])
        self.assertEqual(len(result["open_attempts"]),1)
        self.client.invoke_script.assert_called_once()

    def test_g0_fresh_reopen_rejects_reused_session_before_project_actions(self):
        copy_id="a"*32;creation_id="b"*32
        record={"copy_id":copy_id,"workspace_kind":"native_copy","project_uuid":"project-uuid",
            "session_id":"old-session","source_board_name":"Source","source_pcb_uuid":"source-pcb",
            "source_schematic_uuid":"source-sch"}
        copy_path=self.service.base/"copies"/f"{copy_id}.json"
        self.service.write(copy_path,record)
        self.client._run_cli.side_effect=None
        self.client._run_cli.return_value={"status":"ok","value":{"sessionId":"old-session"}}

        with self.assertRaisesRegex(DrawingError,"reused the pre-save EDA session"):
            self.service._verify_saved_board_in_fresh_session(
                record,creation_id,"Layout","layout-pcb","layout-sch",{})

        self.client.invoke_script.assert_not_called()
        self.client.list_sessions.assert_not_called()
        self.client._run_cli.assert_called_once()
        receipt=json.loads((self.service.base/"board-creations"/f"{creation_id}.reopen.result.json").read_text())
        self.assertEqual(receipt["status"],"verification_session_reused")
        self.assertEqual(json.loads(copy_path.read_text()),record)
        self.assertFalse((self.service.base/"board-creations"/f"{creation_id}.g0.complete.json").exists())

    def test_rp2040_import_validation_resume_requires_marker_receipt(self):
        fixture=self._prepare_rp2040_no_connect_resume_fixture()
        self.service.bound=Mock()
        validator=Mock()
        self.service._validate_created_import=validator

        with self.assertRaisesRegex(DrawingError,"source-verified J1 pin 4 No-Connect evidence is absent"):
            self.service.resume_rp2040_schematic_import_validation(fixture["copy_id"],fixture["creation_id"])

        validator.assert_not_called()
        self.client.invoke_script.assert_not_called()

    def test_project_device_create_failure_is_not_reported_as_created_unverified(self):
        copy_id="a"*32
        source_device="db25167b46abc30d"
        source_symbol="736c256724265401"
        source_footprint="60f63300c7161e95"
        library_uuid="a18e1a0b37c44619bd26a7728eb1e879"
        project="bf058480fdf24a9bbdf389068938dced"
        pcb="3b14d09b65e3938d"
        references=self.root/"local"/"drawing"/"references"
        references.mkdir(parents=True)
        (references/f"{copy_id}.json").write_text(json.dumps({
            "copy_id":copy_id,"workspace_kind":"imported_reference_project",
            "session_id":"session","project_uuid":project,"status":"reference_project_imported"
        }),encoding="utf-8")
        netlist_path=self.root/"local"/"eda-snapshots"/"g0-source-d34ea3b798be434dbda232d0cabb4240.netlist.json"
        netlist_path.parent.mkdir(parents=True)
        netlist_path.write_text(json.dumps({"components":{"U3":{"props":{
            "Convert to PCB":"yes","Designator":"U3","Device":source_device,
            "Symbol":source_symbol,"Footprint":source_footprint
        }}}}),encoding="utf-8")
        self.service.bound=Mock()
        self.client.invoke_script.side_effect=lambda action,*_args,**_kwargs: (
            {"status":"observed","evidence":{"script_sha256":"1"*64},
             "value":{"ok":True,"project_library_uuid":"project"}}
            if action=="verify_component_library_bindings" else
            {"status":"error","evidence":{"script_sha256":"2"*64},
             "value":{"ok":False,"status":"create_failed","create_api_invoked":True,
                      "reason":"The native API call failed","created_device_uuid":None}}
        )

        result=self.service.create_project_device_from_source(
            copy_id=copy_id,pcb_uuid=pcb,source_device_uuid=source_device,
            source_symbol_uuid=source_symbol,source_symbol_library_uuid=library_uuid,
            source_symbol_type=2,device_name="G1_SOURCE_U3_FAILURE_FIXTURE",
            source_footprints=[{"footprint_uuid":source_footprint,"footprint_library_uuid":library_uuid}])

        self.assertEqual(result["status"],"create_failed")
        self.assertIsNone(result["created_device_uuid"])
        self.assertFalse(self.service.load(result["result_path"])["retry_allowed"])
        self.assertEqual(self.service.load(result["result_path"])["status"],"create_failed")

    def test_reference_import_checks_absence_and_registers_exact_project(self):
        source=self.root/'local/board-challenges/sources/fixture/reference.zip'
        source.parent.mkdir(parents=True);source.write_bytes(b'public reference fixture')
        session='reference-session';slug='rp2040-reference-test'
        self.client.list_sessions.return_value={'sessions':[{'session_id':session,'backend':'cli','status':'alive'}]}
        project_uuid='a'*32
        board={'board_name':'Reference','pcb_uuid':'b'*32,'schematic_uuid':'c'*32}
        calls=[]
        def invoke(action,session_id,args,**kwargs):
            calls.append((action,session_id,args,kwargs))
            if action=='inspect_project':
                return {'status':'unavailable','value':{'status':'unavailable','reason':'No current project is selected in EDA.'}}
            if action=='inspect_project_by_slug':
                return {'status':'observed','value':{'ok':True,'absence_confirmed':True,'exact_match_count':0},
                    'evidence':{'script_sha256':'d'*64}}
            if action=='import_reference_project':
                return {'status':'new_user_project_created','value':{'ok':True,'project_uuid':project_uuid,
                    'friendly_name':'Reference','boards':[board]},'evidence':{'script_sha256':'e'*64}}
            raise AssertionError(action)
        self.client.invoke_script.side_effect=invoke

        imported=self.service.import_reference_project(session,source.relative_to(self.root).as_posix(),slug,'KiCad')

        self.assertEqual(imported['project_uuid'],project_uuid)
        self.assertEqual(imported['source_board_name'],'Reference')
        self.assertEqual([call[0] for call in calls],['inspect_project','inspect_project_by_slug','import_reference_project'])
        self.assertEqual(calls[-1][2]['destination'],'new_user_project')
        self.assertEqual(calls[-1][3]['timeout_seconds'],600)
        record=json.loads((self.root/'local/drawing/references'/f"{imported['copy_id']}.result.json").read_text())
        self.assertEqual(record['source_sha256'],hashlib.sha256(source.read_bytes()).hexdigest())
        self.assertEqual(record['action_sha256'],'e'*64)

    def test_reference_import_persists_unknown_submission_and_requires_lookup_before_replay(self):
        source=self.root/'local/board-challenges/sources/fixture/reference.zip'
        source.parent.mkdir(parents=True);source.write_bytes(b'public reference fixture')
        session='reference-session';slug='rp2040-reference-test'
        self.client.list_sessions.return_value={'sessions':[{'session_id':session,'backend':'cli','status':'alive'}]}
        lookups=0;submissions=0
        def invoke(action,session_id,args,**kwargs):
            nonlocal lookups,submissions
            if action=='inspect_project':
                return {'status':'unavailable','value':{'status':'unavailable','reason':'No current project is selected in EDA.'}}
            if action=='inspect_project_by_slug':
                lookups+=1
                return {'status':'observed','value':{'ok':True,'absence_confirmed':True,'exact_match_count':0}}
            if action=='import_reference_project':
                submissions+=1
                if submissions==1:
                    return {'status':'error','value':{'ok':False,'status':'outcome_unknown',
                        'import_submitted':True,'source_project_may_exist':True,
                        'reason':'EDA returned no project UUID after import submission'}}
                return {'status':'new_user_project_created','value':{'ok':True,'project_uuid':'c'*32,
                    'friendly_name':'Reference','boards':[{'board_name':'Reference','pcb_uuid':'d'*32,
                    'schematic_uuid':'e'*32}]}}
            raise AssertionError(action)
        self.client.invoke_script.side_effect=invoke

        with self.assertRaisesRegex(DrawingError,'EDA reference import failed'):
            self.service.import_reference_project(session,source.relative_to(self.root).as_posix(),slug,'KiCad')
        failed_path=next((self.root/'local/drawing/references').glob('*.result.json'))
        failed=json.loads(failed_path.read_text())
        self.assertTrue(failed['source_project_may_exist'])
        self.assertTrue(failed['outcome_unknown'])
        self.assertTrue(failed['import_submitted'])

        imported=self.service.import_reference_project(session,source.relative_to(self.root).as_posix(),slug,'KiCad')

        self.assertEqual(imported['project_uuid'],'c'*32)
        self.assertEqual(lookups,3)
        self.assertEqual(submissions,2)

    def test_reference_import_recovers_legacy_unknown_attempt_only_after_two_absence_lookups(self):
        source=self.root/'local/board-challenges/sources/fixture/reference.zip'
        source.parent.mkdir(parents=True);source.write_bytes(b'public reference fixture')
        session='reference-session';slug='rp2040-reference-test'
        source_hash=hashlib.sha256(source.read_bytes()).hexdigest()
        self.client.list_sessions.return_value={'sessions':[{'session_id':session,'backend':'cli','status':'alive'}]}
        references=self.root/'local/drawing/references';references.mkdir(parents=True)
        for attempt_id in ('a'*32,'b'*32):
            (references/f'{attempt_id}.attempt.json').write_text(json.dumps({'project_slug':slug,
                'source_sha256':source_hash}),encoding='utf-8')
            (references/f'{attempt_id}.result.json').write_text(json.dumps({'status':'recovery_required',
                'project_slug':slug,'source_project_may_exist':False,
                'reason':'EDA reference import failed: EDA did not confirm the new reference project'}),encoding='utf-8')
        lookups=0;submissions=0
        def invoke(action,session_id,args,**kwargs):
            nonlocal lookups,submissions
            if action=='inspect_project':
                return {'status':'unavailable','value':{'status':'unavailable','reason':'No current project is selected in EDA.'}}
            if action=='inspect_project_by_slug':
                lookups+=1
                return {'status':'observed','value':{'ok':True,'absence_confirmed':True,'exact_match_count':0},
                    'evidence':{'script_sha256':'d'*64}}
            if action=='import_reference_project':
                submissions+=1
                return {'status':'new_user_project_created','value':{'ok':True,'project_uuid':'c'*32,
                    'friendly_name':'Reference','boards':[{'board_name':'Reference','pcb_uuid':'d'*32,
                    'schematic_uuid':'e'*32}]},'evidence':{'script_sha256':'f'*64}}
            raise AssertionError(action)
        self.client.invoke_script.side_effect=invoke

        imported=self.service.import_reference_project(session,source.relative_to(self.root).as_posix(),slug,'KiCad')

        self.assertEqual(imported['project_uuid'],'c'*32)
        self.assertEqual(lookups,2)
        self.assertEqual(submissions,1)
        recovery_files=list((references/'import-recovery'/slug).glob('*.json'))
        self.assertEqual(len(recovery_files),1)
        recovery=json.loads(recovery_files[0].read_text())
        self.assertEqual(len(recovery['absence_lookups']),2)
        self.assertEqual(len(recovery['previous_attempts']),2)

    def prepare(self):
        p=self.root/'raw'/'source.eprj2';p.parent.mkdir(exist_ok=True);p.write_bytes(b'fixture-native-file')
        copied=self.service.copy_project('raw/source.eprj2')
        return self.service.prepare(copied['copy_id'],'pcb',[MOVE,LINE,VIA],LIMITS)

    def test_atomic_placement_candidate_is_optimizer_verified_and_prepared_as_one_plan(self):
        arguments=adapter_inputs(c1_side="bottom",asymmetric_outline=True)
        problem,candidate,geometry,native_target,crosswalk,frame,constraints,config=arguments
        frame["axis_basis"]=[
            {"name":"caller-fabricated-a","source_point_mm":[1,1],"target_point_mil":[10000,10000]},
            {"name":"caller-fabricated-b","source_point_mm":[2,1],"target_point_mil":[12000,10000]},
            {"name":"caller-fabricated-c","source_point_mm":[1,2],"target_point_mil":[10000,12000]},
        ]
        copy_id="c"*32
        native_target={**native_target,"copy_id":copy_id}
        copies=self.service.base/"copies"/copy_id
        copies.mkdir(parents=True)
        native_path=copies/"target.eprj2"
        native_path.write_bytes(b"isolated native placement copy")
        record={"copy_id":copy_id,"path":str(native_path),"session_id":"placement-session",
            "project_uuid":native_target["project_uuid"],"source_pcb_uuid":native_target["source_pcb_uuid"],
            "workspace_kind":"native_placement_copy"}
        self.service.write(self.service.base/"copies"/f"{copy_id}.json",record)
        target_components=[]
        for row in native_target["components"]:
            target_components.append({"id":row["id"],"designator":row["designator"],
                "device":{"uuid":row["device_uuid"],"libraryUuid":"device-library"},
                "footprint":{"uuid":row["footprint_uuid"],"libraryUuid":"footprint-library"},
                "x":row["x"],"y":row["y"],"rotation":row["rotation"],"layer":row["layer"],"locked":False,
                "pads":[{"id":pad["id"],"number":pad["number"],"net":pad["net"],
                    "x":pad["x"],"y":pad["y"],"layer":pad["layer"],
                    "pad_shape":pad["pad_shape"],"hole":pad["hole"],
                    "metallization":pad["metallization"]} for pad in row["pads"]]})
        outline=native_target["board_outline_geometry"]
        closed_outline=outline if outline[-1]==outline[0] else (*outline,outline[0])
        polygon_source=[closed_outline[0][0],closed_outline[0][1],"L"]
        polygon_source.extend(value for point in closed_outline[1:] for value in point)
        live_source="observed target source"
        live_snapshot={"ok":True,"source":live_source,"source_sha256":digest(live_source.encode()),
            "components":target_components,"layers":native_target["layers"],"nets":[],
            "footprint_geometry_sources":native_target["footprint_geometry_sources"],
            "board_outline_geometry":[{"primitive_id":"outline","layer":11,"line_width":2,
                "polygon_source":polygon_source}]}
        native_target={**native_target,"source_sha256":live_snapshot["source_sha256"]}
        crosswalk={**crosswalk,"project_uuid":native_target["project_uuid"],"pcb_uuid":native_target["pcb_uuid"]}
        self.client._run_cli.side_effect=lambda args,*_a,**_k: {"status":"ok","value":[{
            "sessionId":"placement-session","status":"alive","origin":"cli","path":str(native_path)}]}
        def observe(action,session,args,**_kwargs):
            if action=="focus_working_copy":value={"ok":True,"project_uuid":native_target["project_uuid"]}
            elif action=="drawing_state":value=live_snapshot
            else:raise AssertionError(action)
            return {"status":"observed","value":value}
        self.client.invoke_script.side_effect=observe
        captured={}
        def prepare(copy_id,pcb_uuid,operations,received_constraints,**kwargs):
            captured.update({"copy_id":copy_id,"pcb_uuid":pcb_uuid,"operations":operations,
                             "constraints":received_constraints,**kwargs})
            return {"status":"prepared","plan_id":"a"*32,"design_writes":False}
        self.service._prepare=prepare

        result=self.service.prepare_placement_candidate(
            native_target["copy_id"],native_target["pcb_uuid"],problem,candidate,geometry,
            native_target,crosswalk,frame,constraints,config)

        self.assertEqual(result["status"],"prepared")
        self.assertTrue(result["atomic_placement_candidate"])
        self.assertEqual(result["component_count"],len(problem.components))
        self.assertEqual(captured["placement_candidate_id"],candidate["candidate_id"])
        self.assertEqual(captured["expected_native_source_sha256"],native_target["source_sha256"])
        self.assertEqual(len(captured["operations"]),len(problem.components))
        self.assertTrue(all(operation["kind"]=="place_on_layer" for operation in captured["operations"]))
        live_snapshot["board_outline_geometry"][0]["polygon_source"] = polygon_source[:-2]
        with self.assertRaisesRegex(DrawingError, "explicitly closed"):
            self.service.prepare_placement_candidate(
                copy_id,native_target["pcb_uuid"],problem,candidate,geometry,
                native_target,crosswalk,frame,constraints,config)

    def test_axis_basis_comes_from_exact_live_source_bound_npth_pads(self):
        references = ("MH1", "MH2", "MH3")
        centers = ((10.0, 10.0), (30.0, 10.0), (10.0, 25.0))
        source_components = tuple(
            SimpleNamespace(component_id=f"source-{index}", reference=reference)
            for index, reference in enumerate(references)
        )
        holes = tuple(
            SimpleNamespace(
                component_id=f"source-{index}",
                pad_primitive_id=f"source-pad-{index}",
                hole_id=f"mounting-hole-{index}",
                center=SimpleNamespace(x_mm=center[0], y_mm=center[1]),
                drill_diameter_mm=2.75,
            )
            for index, center in enumerate(centers)
        )
        problem = SimpleNamespace(components=source_components, fixed_mechanical_holes=holes)
        native_components = []
        expected_basis = []
        for index, (reference, center) in enumerate(zip(references, centers)):
            target_x, target_y = 500 + center[0] / 0.0254, 600 + center[1] / 0.0254
            native_components.append({
                "designator": reference, "x": target_x, "y": target_y,
                "pads": [{
                    "id": f"native-pad-{index}", "number": None, "net": None,
                    "x": target_x, "y": target_y, "metallization": False,
                    "hole": ["ROUND", 2.75 / 0.0254],
                }],
            })
            expected_basis.append({
                "name": f"mounting-hole-{index}",
                "source_point_mm": list(center),
                "target_point_mil": [target_x, target_y],
            })

        self.assertEqual(
            DrawingService._derive_mechanical_axis_basis(problem, native_components),
            expected_basis,
        )
        native_components[2]["pads"][0]["x"] += 100
        with self.assertRaisesRegex(DrawingError, "not centered"):
            DrawingService._derive_mechanical_axis_basis(problem, native_components)

    def test_saved_placement_readback_checks_all_component_and_pad_identities(self):
        baseline=snapshot()
        baseline["components"][0]["pads"]=[{"id":"pad1","number":"1","net":"N1","x":95,"y":100,"layer":1,
                                               "pad_shape":["RECT",10,10],"hole":None,"metallization":True},
                                               {"id":"pad2","number":"2","net":"N2","x":105,"y":100,"layer":1,
                                                "pad_shape":["RECT",10,10],"hole":None,"metallization":True},
                                               {"id":"pad3","number":"3","net":"N3","x":102,"y":103,"layer":1,
                                                "pad_shape":["RECT",10,10],"hole":None,"metallization":True}]
        expected_pad_positions=[
            placement_pad("source-pad-1","pad1","1",200,295),
            placement_pad("source-pad-2","pad2","2",200,305),
            placement_pad("source-pad-3","pad3","3",203,302),
        ]
        operation={"kind":"place_on_layer","component_id":"c1","x":200,"y":300,"rotation":90,
                   "layer":2,"expected_pad_positions":expected_pad_positions}
        plan={"plan_id":"a"*32,"placement_candidate_id":"b"*20,"baseline":baseline,"operations":[operation]}
        readback=[{"id":"c1","designator":None,"device_uuid":None,"device_library_uuid":None,
            "footprint_uuid":None,"footprint_library_uuid":None,
            "x":200,"y":300,"rotation":90,"layer":2,"locked":False,
            "pads":[{"id":"pad1","number":"1","net":"N1","x":200,"y":295,"layer":2,
                     "pad_shape":["RECT",10,10],"hole":None,"metallization":True},
                    {"id":"pad2","number":"2","net":"N2","x":200,"y":305,"layer":2,
                     "pad_shape":["RECT",10,10],"hole":None,"metallization":True},
                    {"id":"pad3","number":"3","net":"N3","x":203,"y":302,"layer":2,
                     "pad_shape":["RECT",10,10],"hole":None,"metallization":True}]}]

        counts=DrawingService._validate_saved_placement_readback(plan,readback)
        self.assertEqual(counts,{"component_count":1,"physical_pad_count":3})
        bad=[{**readback[0],"pads":[{**readback[0]["pads"][0],"id":"wrong"},
            readback[0]["pads"][1],readback[0]["pads"][2]]}]
        with self.assertRaisesRegex(DrawingError,"Pad identities"):
            DrawingService._validate_saved_placement_readback(plan,bad)
        bad_coordinates=[{**readback[0],"pads":[*readback[0]["pads"][:2],
            {**readback[0]["pads"][2],"x":200,"y":300}]}]
        with self.assertRaisesRegex(DrawingError,"coordinates differ from source geometry"):
            DrawingService._validate_saved_placement_readback(plan,bad_coordinates)
        bad_geometry=[{**readback[0],"pads":[{**readback[0]["pads"][0],"pad_shape":["RECT",197,157]},
            readback[0]["pads"][1],readback[0]["pads"][2]]}]
        with self.assertRaisesRegex(DrawingError,"coordinates differ from source geometry"):
            DrawingService._validate_saved_placement_readback(plan,bad_geometry)
        changed_metallization=[{**readback[0],"pads":[{**readback[0]["pads"][0],"metallization":False},
            *readback[0]["pads"][1:]]}]
        with self.assertRaisesRegex(DrawingError,"native Pad geometry changed"):
            DrawingService._validate_saved_placement_readback(plan,changed_metallization)
        changed_pad_encoding=[{**readback[0],"pads":[{**readback[0]["pads"][0],"pad_shape":["RECT",10,10,0]},
            *readback[0]["pads"][1:]]}]
        with self.assertRaisesRegex(DrawingError,"native Pad geometry changed"):
            DrawingService._validate_saved_placement_readback(plan,changed_pad_encoding)

    def test_atomic_placement_validator_accepts_full_sourced_constraints_without_using_trace_limits(self):
        operations=[{"kind":"place_on_layer","component_id":"c1","x":200,"y":300,"rotation":0,"layer":1,
            "expected_pad_positions":[
                placement_pad("source-pad-1","pad1",None,195,300),
                placement_pad("source-pad-2","pad2",None,205,300)]}]
        accepted=validate_operations(operations,LIMITS,snapshot(),maximum_operations=64)
        self.assertEqual(accepted,operations)
        with self.assertRaisesRegex(DrawingError,"explicit mil geometry limits"):
            validate_operations(operations,{**LIMITS,"unreviewed":"extra"},snapshot(),maximum_operations=64)

    def test_atomic_placement_rejects_native_pad_geometry_mismatch_before_apply(self):
        operation={"kind":"place_on_layer","component_id":"c1","x":200,"y":300,"rotation":0,"layer":1,
            "expected_pad_positions":[
                placement_pad("source-pad-1","pad1",None,195,300),
                placement_pad("source-pad-2","pad2",None,205,300)]}
        baseline=snapshot()
        baseline["components"][0]["pads"][1]["pad_shape"]=["RECT",197,157]
        with self.assertRaisesRegex(DrawingError,"shape, size, hole, or plating differs"):
            validate_operations([operation],LIMITS,baseline,maximum_operations=64)

    def test_source_bound_oval_drill_uses_its_major_axis_for_conservative_geometry(self):
        expected={"shape":"OVAL","size_mil":[41.3,57.1],"hole_diameter_mil":41.3386,"metallization":True}
        observed={"pad_shape":["OVAL",41.3,57.1],"hole":["OVAL",41.3386,25.5906],"metallization":True}

        self.assertTrue(drawing._placement_pad_geometry_matches(expected,observed))
        self.assertFalse(drawing._placement_pad_geometry_matches(expected,
            {**observed,"hole":["OVAL",25.5906,25.5906]}))

    def test_independent_placement_reopen_verifies_saved_poses_and_keeps_user_session(self):
        baseline=snapshot()
        baseline["components"][0]["pads"]=[{"id":"pad1","number":None,"net":None,"x":95,"y":100,"layer":1,
                                               "pad_shape":["RECT",10,10],"hole":None,"metallization":True},
                                               {"id":"pad2","number":None,"net":None,"x":105,"y":100,"layer":1,
                                                "pad_shape":["RECT",10,10],"hole":None,"metallization":True}]
        expected_pad_positions=[
            placement_pad("source-pad-1","pad1",None,195,300),
            placement_pad("source-pad-2","pad2",None,205,300),
        ]
        operation={"kind":"place_on_layer","component_id":"c1","x":200,"y":300,"rotation":0,"layer":1,
                   "expected_pad_positions":expected_pad_positions}
        plan={"plan_id":"a"*32,"copy_id":"copy","placement_candidate_id":"b"*20,
            "target":{"expected_project_uuid":"project","pcb_uuid":"pcb"},"board_name":"layout",
            "baseline":baseline,"operations":[operation]}
        expected=[{"id":"c1","designator":None,"device_uuid":None,"device_library_uuid":None,
            "footprint_uuid":None,"footprint_library_uuid":None,
            "x":200,"y":300,"rotation":0,"layer":1,"locked":False,
            "pads":[{"id":"pad1","number":None,"net":None,"x":195,"y":300,"layer":1,
                     "pad_shape":["RECT",10,10],"hole":None,"metallization":True},
                    {"id":"pad2","number":None,"net":None,"x":205,"y":300,"layer":1,
                     "pad_shape":["RECT",10,10],"hole":None,"metallization":True}]}]
        state={"ok":True,"source_sha256":"c"*64,"semantic_source_sha256":"d"*64,
            "nets":baseline["nets"],"layers":baseline["layers"],
            "outline_primitive_ids":baseline["outline_primitive_ids"],"visual_geometry":baseline.get("visual_geometry"),
            "components":[{"id":"c1","designator":None,
            "device":None,"footprint":None,"x":200,"y":300,"rotation":0,"layer":1,"locked":False,
            "pads":[{"id":"pad1","number":None,"net":None,"x":195,"y":300,"layer":1,
                     "pad_shape":["RECT",10,10],"hole":None,"metallization":True},
                    {"id":"pad2","number":None,"net":None,"x":205,"y":300,"layer":1,
                     "pad_shape":["RECT",10,10],"hole":None,"metallization":True}]}]}
        self.client._run_cli.side_effect=lambda args,*_a,**_k: (
            {"status":"ok","value":{"sessionId":"fresh"}} if args[0]=="open" else
            {"status":"ok","value":True})
        def invoke(action,session,args,**_kwargs):
            if action=="open_project_by_uuid":value={"ok":True,"project_uuid":"project"}
            elif action=="open_project_pcb":value={"ok":True,"project_uuid":"project","pcb_uuid":"pcb","board_name":"layout"}
            elif action=="drawing_state":value=state
            else:raise AssertionError(action)
            return {"status":"observed","value":value}
        self.client.invoke_script.side_effect=invoke
        self.client.list_sessions.return_value={"sessions":[
            {"session_id":"old","origin":"user","status":"alive"},
            {"session_id":"fresh","origin":"cli","status":"alive"}]}
        record={"copy_id":"copy","project_uuid":"project","session_id":"old","session_origin":"user"}

        result=self.service._verify_placement_candidate_in_fresh_session(record,plan,expected,"c"*64,"d"*64)

        self.assertEqual(result["status"],"placement_reopen_verified")
        self.assertEqual(result["component_count"],1)
        self.assertEqual(result["physical_pad_count"],2)
        receipt=json.loads((self.service.base/"plans"/f"{plan['plan_id']}.reopen.result.json").read_text())
        self.assertEqual(receipt["expected_saved_semantic_source_sha256"],"d"*64)
        self.assertEqual(receipt["reopened_semantic_source_sha256"],"d"*64)
        self.client._run_cli.assert_called_once()
        self.assertEqual(self.client._run_cli.call_args.args[0],["open","--headless"])

        plan["plan_id"]="e"*32
        state["components"][0]["pads"][0]["x"]=200
        state["components"][0]["pads"][0]["y"]=300
        with self.assertRaisesRegex(DrawingError,"did not verify"):
            self.service._verify_placement_candidate_in_fresh_session(record,plan,expected,"c"*64,"d"*64)
        geometry_failed=json.loads((self.service.base/"plans"/f"{plan['plan_id']}.reopen.result.json").read_text())
        self.assertEqual(geometry_failed["status"],"recovery_required")

        state["components"][0]["pads"][0]["x"]=195
        state["components"][0]["pads"][0]["y"]=300
        state["components"][0]["pads"][0]["pad_shape"]=["RECT",197,157]
        plan["plan_id"]="f"*32
        with self.assertRaisesRegex(DrawingError,"did not verify"):
            self.service._verify_placement_candidate_in_fresh_session(record,plan,expected,"c"*64,"d"*64)
        failed=json.loads((self.service.base/"plans"/f"{plan['plan_id']}.reopen.result.json").read_text())
        self.assertEqual(failed["status"],"recovery_required")

    def test_apply_placement_candidate_is_saved_reopened_and_never_replayed(self):
        baseline=snapshot()
        baseline["components"][0]["pads"]=[{"id":"pad1","number":None,"net":None,"x":95,"y":100,"layer":1,
                                               "pad_shape":["RECT",10,10],"hole":None,"metallization":True},
                                               {"id":"pad2","number":None,"net":None,"x":105,"y":100,"layer":1,
                                                "pad_shape":["RECT",10,10],"hole":None,"metallization":True}]
        operation={"kind":"place_on_layer","component_id":"c1","x":200,"y":300,"rotation":0,"layer":1,
            "expected_pad_positions":[
                placement_pad("source-pad-1","pad1",None,195,300),
                placement_pad("source-pad-2","pad2",None,205,300)]}
        readback=[{"id":"c1","designator":None,"device_uuid":None,"device_library_uuid":None,
            "footprint_uuid":None,"footprint_library_uuid":None,
            "x":200,"y":300,"rotation":0,"layer":1,"locked":False,
            "pads":[{"id":"pad1","number":None,"net":None,"x":195,"y":300,"layer":1,
                     "pad_shape":["RECT",10,10],"hole":None,"metallization":True},
                    {"id":"pad2","number":None,"net":None,"x":205,"y":300,"layer":1,
                     "pad_shape":["RECT",10,10],"hole":None,"metallization":True}]}]
        source="saved placement PCB source"
        copy_id="c"*32
        pcb_uuid="d"*32
        native_path=self.service.base/"copies"/copy_id/"target.eprj3"
        native_path.parent.mkdir(parents=True)
        native_path.write_text("native project index",encoding="utf-8")
        record={"copy_id":copy_id,"workspace_kind":"native_copy","session_id":"old",
            "session_origin":"cli","session_headless":True,"project_uuid":"project",
            "path":str(native_path),"source_pcb_uuid":"e"*32,"layout_board_name":"layout",
            "layout_pcb_uuid":pcb_uuid}
        self.service.write(self.service.base/"copies"/f"{copy_id}.json",record)
        plan={"plan_id":"a"*32,"copy_id":copy_id,"target":{"pcb_uuid":pcb_uuid,"expected_project_uuid":"project"},
            "operations":[operation],"constraints":{"units":"mil","source":"placement target outline sha256:"+"d"*64,
                "region":[0,0,1000,1000]},"baseline":baseline,"operation_profile":"placement_candidate",
            "placement_candidate_id":"b"*20,"placement_evidence":{"problem_id":"problem"},
            "expected_component_ids":["c1"],"board_name":"layout"}
        plans_dir=self.service.base/"plans";plans_dir.mkdir(parents=True)
        plan_path=plans_dir/f"{plan['plan_id']}.json"
        plan_path.write_text(json.dumps(plan),encoding="utf-8")
        self.service.write(plans_dir/f"{plan['plan_id']}.sha256.json",
            {"sha256":digest(json.dumps(plan,ensure_ascii=False,sort_keys=True,allow_nan=False).encode())})
        reopen_state={"ok":True,"source_sha256":"e"*64,"semantic_source_sha256":"f"*64,
            "nets":baseline["nets"],"layers":baseline["layers"],
            "outline_primitive_ids":baseline["outline_primitive_ids"],"visual_geometry":baseline.get("visual_geometry"),
            "components":[{"id":"c1","designator":None,
            "device":None,"footprint":None,"x":200,"y":300,"rotation":0,"layer":1,"locked":False,
            "pads":[{"id":"pad1","number":None,"net":None,"x":195,"y":300,"layer":1,
                     "pad_shape":["RECT",10,10],"hole":None,"metallization":True},
                    {"id":"pad2","number":None,"net":None,"x":205,"y":300,"layer":1,
                     "pad_shape":["RECT",10,10],"hole":None,"metallization":True}]}]}
        calls=[]
        def invoke(action,session,args,**kwargs):
            calls.append((action,session,args))
            if action=="apply_drawing_batch":value={"ok":True,"status":"completed","source":source,
                "source_sha256":digest(source.encode()),"semantic_source_sha256":"f"*64,
                "saved_to_native_project":True,
                "placement_readback":readback,"candidate_id":"b"*20}
            elif action=="open_project_pcb":value={"ok":True,"project_uuid":"project","pcb_uuid":pcb_uuid,"board_name":"layout"}
            elif action=="drawing_state":value=reopen_state
            else:raise AssertionError(action)
            return {"status":"observed","value":value}
        self.client.invoke_script.side_effect=invoke
        active_session="old"
        duplicate_path=False
        def cli(args,operation,**_kwargs):
            nonlocal active_session
            if args==["session","list"]:
                sessions=[{"sessionId":active_session,"path":str(native_path),
                    "status":"alive","origin":"cli","headless":True}]
                if duplicate_path:
                    sessions.append({**sessions[0],"sessionId":"user-session","origin":"user","headless":False})
                return {"status":"ok","value":sessions}
            if operation=="placement_release_previous_session":
                self.assertEqual(args,["session","close","--session","old","--destroy","true"])
                self.assertEqual(active_session,"old")
                active_session=None
                return {"status":"ok","value":{"status":"closed"}}
            if operation=="placement_open_fresh_verification_session":
                self.assertEqual(args,["open","--path",str(native_path),"--headless","true"])
                self.assertIsNone(active_session)
                active_session="fresh"
                return {"status":"ok","value":{"sessionId":active_session}}
            raise AssertionError((args,operation))
        self.client._run_cli.side_effect=cli

        result=self.service.apply(plan["plan_id"])
        replay=self.service.apply(plan["plan_id"])

        self.assertEqual(result["status"],"completed")
        self.assertTrue(result["saved_to_native_project"])
        self.assertTrue(result["independent_reopen_verified"])
        self.assertEqual(replay,result)
        rebound=self.service._copy_record(copy_id)
        self.assertEqual(rebound["session_id"],"fresh")
        self.assertEqual(rebound["previous_session_id"],"old")
        self.assertEqual(rebound["path"],str(native_path))
        self.service.bound(rebound)
        self.assertEqual(sum(action=="apply_drawing_batch" for action,_,_ in calls),1)
        applied=next(args for action,_,args in calls if action=="apply_drawing_batch")
        self.assertEqual(applied["operation_profile"],"placement_candidate")
        self.assertEqual(applied["expected_component_ids"],["c1"])

        duplicate_path=True
        self.client._run_cli.reset_mock()
        second_plan={**plan,"plan_id":"b"*32}
        with self.assertRaisesRegex(DrawingError,"did not verify"):
            self.service._verify_placement_candidate_in_fresh_session(
                rebound,second_plan,readback,digest(source.encode()),"f"*64)
        self.client._run_cli.assert_called_once_with(
            ["session","list"],"placement_verify_previous_session_path",timeout_seconds=60)
        self.assertEqual(self.service._copy_record(copy_id),rebound)

    def register_layout_target(self,copy_id,target_pcb):
        record={'copy_id':copy_id,'workspace_kind':'gui_test_copy','session_id':'layout-session',
            'session_origin':'cli','session_headless':True,'project_uuid':'3'*32,
            'source_pcb_uuid':'1'*32,'source_schematic_uuid':'4'*32,'source_board_name':'source board',
            'copy_board_name':'copy board','pcb_uuid':'2'*32,'schematic_uuid':'5'*32,'status':'active'}
        gui=self.root/'local/drawing/gui-copies';gui.mkdir(parents=True,exist_ok=True)
        (gui/f'{copy_id}.json').write_text(json.dumps(record),encoding='utf-8')
        registry=self.root/'local/drawing/board-creations';registry.mkdir(parents=True,exist_ok=True)
        (registry/f'{copy_id}.cleanup-documents.json').write_text(json.dumps({
            'copy_id':copy_id,'project_uuid':record['project_uuid'],'documents':[
                {'board_name':'derived board','pcb_uuid':target_pcb,'schematic_uuid':'6'*32}]}),encoding='utf-8')
        self.client.list_sessions.return_value={'status':'ok','sessions':[{'session_id':'layout-session',
            'backend':'cli','origin':'cli','headless':True,'status':'alive'}]}
        return record

    def test_native_async_auto_layout_requires_capabilities_and_persists_job(self):
        copy_id='a'*32;target_pcb='7'*32
        self.register_layout_target(copy_id,target_pcb)
        source=snapshot()
        source['components'][0].update({'designator':'U1','device':'device-1','footprint':'footprint-1'})
        source['components'][0]['pads']=[{'id':'pad-1','number':'1','net':'GND','layer':1}]
        source['visual_geometry']={'track_count':0,'via_count':0,'pour_outline_count':0}
        actions=[]
        def action(name,_session,args,**_kwargs):
            actions.append(name)
            if name=='inspect_environment':value={'ok':True,'capabilities':{
                'pcb_Document.startAutoLayout':True,'pcb_Document.getAutoJobStatus':True,
                'pcb_Document.getAutoJobLog':True}}
            elif name=='drawing_state':value=source
            elif name=='start_native_auto_layout':value={'ok':True,'job_id':'layout-job',
                'attempt_id':args['attempt_id'],'pcb_uuid':target_pcb,'project_uuid':'3'*32}
            else:value={'ok':True,'project_uuid':'3'*32}
            return {'status':'observed','value':value}
        self.client.invoke_script.side_effect=action

        started=self.service.auto_layout_board(copy_id,target_pcb)

        self.assertEqual(started['status'],'started')
        self.assertEqual(started['job_id'],'layout-job')
        self.assertEqual(actions,['open_project_pcb','inspect_environment','drawing_state','start_native_auto_layout'])
        attempt=json.loads((self.root/'local/drawing/layouts'/f"{started['attempt_id']}.attempt.json").read_text())
        job=json.loads((self.root/'local/drawing/layouts'/f"{started['attempt_id']}.job.json").read_text())
        self.assertEqual(attempt['native_engine'],'JLCEDA pcb_Document.startAutoLayout')
        self.assertEqual(job['job_id'],'layout-job')

    def test_native_async_auto_layout_status_verifies_complete_pose_readback(self):
        copy_id='a'*32;target_pcb='7'*32;attempt_id='b'*32
        self.register_layout_target(copy_id,target_pcb)
        layers=[{'id':1,'type':'SIGNAL','layerStatus':1,'locked':False}]
        geometry={'track_count':0,'via_count':0,'pour_outline_count':0}
        pads=[{'id':'pad-1','number':'1','net':'GND','layer':1}]
        component={'id':'component-1','designator':'U1','x':100,'y':100,'rotation':0,'layer':1,
            'device':'device-1','footprint':'footprint-1','pads':pads}
        attempt={'attempt_id':attempt_id,'copy_id':copy_id,'pcb_uuid':target_pcb,'project_uuid':'3'*32,
            'baseline_semantic_source_sha256':'a'*64,'component_count':1,
            'native_engine':'JLCEDA pcb_Document.startAutoLayout','components':[component],
            'layers':layers,'nets':['GND'],'visual_geometry':geometry,'outline_ids':['outline-1']}
        layouts=self.root/'local/drawing/layouts';layouts.mkdir(parents=True)
        (layouts/f'{attempt_id}.attempt.json').write_text(json.dumps(attempt),encoding='utf-8')
        (layouts/f'{attempt_id}.job.json').write_text(json.dumps({'status':'started','attempt_id':attempt_id,
            'copy_id':copy_id,'job_id':'layout-job'}),encoding='utf-8')
        self.client.invoke_script.side_effect=None
        self.client.invoke_script.return_value={'status':'observed','value':{'ok':True,'job_id':'layout-job',
            'job_state':'completed','progress_percent':100,'partial':None,'error':None,
            'source_sha256':'c'*64,'source_changed':True,'component_count':1,'net_count':1,
            'layers':layers,'outline_primitive_ids':['outline-1'],'visual_geometry':geometry,
            'component_poses':[{**component,'x':200,'y':300}]}}

        result=self.service.auto_layout_status(copy_id,attempt_id)

        self.assertEqual(result['status'],'completed')
        self.assertEqual(result['moved_components'],1)
        self.assertTrue(result['component_identity_stable'])
        self.assertTrue(result['pad_device_footprint_stable'])
        self.assertTrue(result['preexisting_geometry_stable'])
        self.assertTrue(result['readback_verified'])
        self.assertEqual(self.client.invoke_script.call_args.args[0],'native_auto_layout_status')

    def test_native_copy_preview_apply_and_replay(self):
        plan=self.prepare();before=(self.root/'raw/source.eprj2').read_bytes()
        self.assertEqual(plan['status'],'prepared');self.assertFalse(plan['design_writes'])
        result=self.service.apply(plan['plan_id']);self.assertEqual(result['status'],'completed');self.assertNotIn('source',result)
        self.assertEqual(self.client.invoke_script.call_args.kwargs['timeout_seconds'],100)
        count=self.client.invoke_script.call_count
        self.assertEqual(self.service.apply(plan['plan_id']),result);self.assertEqual(self.client.invoke_script.call_count,count)
        self.assertEqual((self.root/'raw/source.eprj2').read_bytes(),before)

    def test_apply_saves_recovery_receipt_when_fixed_action_preflight_raises(self):
        plan=self.prepare()
        self.client.invoke_script.side_effect=EdaClientError('Action contains unsupported argument keys.')
        with self.assertRaisesRegex(DrawingError,'saved receipt'):
            self.service.apply(plan['plan_id'])
        receipt_path=self.root/'local/drawing/plans'/f"{plan['plan_id']}.result.json"
        receipt=json.loads(receipt_path.read_text(encoding='utf-8'))
        self.assertEqual(receipt['status'],'recovery_required')
        self.assertEqual(receipt['error_type'],'EdaClientError')
        calls=self.client.invoke_script.call_count
        self.assertEqual(self.service.apply(plan['plan_id']),receipt)
        self.assertEqual(self.client.invoke_script.call_count,calls)

    def test_archive_is_not_renamed_or_opened_as_native(self):
        (self.root/'source.epro2').write_bytes(b'archive')
        self.assertEqual(self.service.copy_project('source.epro2')['status'],'needs_native_project')
        self.client._run_cli.assert_not_called()

    def test_local_epro2_conversion_uses_one_exact_offline_native_import_attempt(self):
        source=self.root/'local/g0/source-project.epro2';source.parent.mkdir(parents=True);source.write_bytes(b'isolated EPRO2')
        self.client.list_sessions.return_value={'sessions':[{'session_id':'offline-session','backend':'cli','status':'alive'}]}
        target=self.root/'local/g0/native-project';project_uuid='a'*64
        def import_archive(action,session_id,args,**kwargs):
            self.assertEqual(action,'import_local_epro2');self.assertEqual(session_id,'offline-session')
            self.assertEqual(args['source_path'],source.as_posix())
            self.assertEqual(args['project_directory'],target.as_posix())
            self.assertEqual(args['expected_source_sha256'],hashlib.sha256(source.read_bytes()).hexdigest())
            self.assertEqual(kwargs['timeout_seconds'],600)
            target.mkdir()
            (target/'native.eprj3').write_text('{}',encoding='utf-8')
            return {'status':'local_project_imported','business_status':'ok','evidence':{'script_sha256':'b'*64},
                'value':{'ok':True,'status':'local_project_imported','local_only':True,'cloud_upload':False,
                    'project_uuid':project_uuid,'project_directory':target.as_posix(),
                    'source_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),
                    'boards':[{'board_name':'Core','pcb_uuid':'c'*32,'schematic_uuid':'d'*32}]}}
        self.client.invoke_script.side_effect=import_archive

        result=self.service.import_local_epro2('offline-session')

        self.assertEqual(result['status'],'local_project_imported')
        self.assertTrue(result['local_only']);self.assertFalse(result['cloud_upload'])
        self.assertEqual(result['project_uuid'],project_uuid)
        self.assertEqual(result['eprj3_index'],'local/g0/native-project/native.eprj3')
        self.assertEqual(self.client.invoke_script.call_count,1)
        attempt=next((self.root/'local/g0/native-import-attempts').glob('*.attempt.json'))
        receipt=json.loads(attempt.with_name(attempt.name.replace('.attempt.json','.result.json')).read_text())
        self.assertEqual(receipt['source_sha256'],hashlib.sha256(source.read_bytes()).hexdigest())
        with self.assertRaisesRegex(DrawingError,'destination already exists'):
            self.service.import_local_epro2('offline-session')
        self.assertEqual(self.client.invoke_script.call_count,1)

    def test_local_epro2_offline_mode_precondition_is_retryable_but_unknown_attempt_is_not(self):
        source=self.root/'local/g0/source-project.epro2';source.parent.mkdir(parents=True);source.write_bytes(b'isolated EPRO2')
        self.client.list_sessions.return_value={'sessions':[{'session_id':'offline-session','backend':'cli','status':'alive'}]}
        expected_hash=hashlib.sha256(source.read_bytes()).hexdigest()
        target=self.root/'local/g0/native-project'
        def precondition_then_import(action,session_id,args,**kwargs):
            if self.client.invoke_script.call_count==1:
                return {'status':'unsupported','value':{'ok':False,'status':'unsupported',
                    'reason':'Local EPRJ3 import requires JLCEDA half-offline or offline mode'}}
            target.mkdir();(target/'native.eprj3').write_text('{}',encoding='utf-8')
            return {'status':'local_project_imported','value':{'ok':True,'status':'local_project_imported',
                'local_only':True,'cloud_upload':False,'project_uuid':'a'*64,'project_directory':target.as_posix(),
                'source_sha256':expected_hash,'boards':[{'board_name':'Core','pcb_uuid':'c'*32,'schematic_uuid':'d'*32}]}}
        self.client.invoke_script.side_effect=precondition_then_import

        blocked=self.service.import_local_epro2('offline-session')
        self.assertEqual(blocked['status'],'precondition_failed_no_project_created')
        self.assertTrue(blocked['retry_allowed'])
        completed=self.service.import_local_epro2('offline-session')
        self.assertEqual(completed['status'],'local_project_imported')
        self.assertEqual(self.client.invoke_script.call_count,2)

        other_root=self.root/'unknown-attempt';other_root.mkdir()
        source=other_root/'local/g0/source-project.epro2';source.parent.mkdir(parents=True);source.write_bytes(b'isolated EPRO2')
        client=Mock();client.list_sessions.return_value={'sessions':[{'session_id':'offline-session','backend':'cli','status':'alive'}]}
        client.invoke_script.side_effect=TimeoutError('unknown import result')
        service=DrawingService(other_root,client)
        with self.assertRaisesRegex(DrawingError,'outcome is unknown'):
            service.import_local_epro2('offline-session')
        with self.assertRaisesRegex(DrawingError,'may have created project files'):
            service.import_local_epro2('offline-session')
        self.assertEqual(client.invoke_script.call_count,1)

    def _register_public_local_epro2_source(self,source_id='case-openemg-pro-epro2-artifact'):
        revision='a'*40
        source=self.root/'local/board-challenges/sources/openemg'/revision/'OpenEMG.epro2'
        source.parent.mkdir(parents=True)
        with zipfile.ZipFile(source,'w') as archive:
            archive.writestr('project2.json','{}')
            archive.writestr('OpenEMG-Review.epru','')
        snapshot=self.root/'research/cases/snapshots/openemg'/ 'epro2-artifact-receipt.json'
        snapshot.parent.mkdir(parents=True)
        sha=hashlib.sha256(source.read_bytes()).hexdigest()
        artifact_receipt={
            'format':'OpenEMG public EPRO2 source artifact receipt v1',
            'repository':'https://github.com/makoshan/OpenEMG',
            'commit':revision,
            'url':f'https://raw.githubusercontent.com/makoshan/OpenEMG/{revision}/hardware/16ch-afe-hirose-1mm-1nf/OpenEMG_v0.01_DualBoard.epro2',
            'git_blob_sha1':'b'*40,
            'sha256':sha,
            'bytes':source.stat().st_size,
            'ignored_local_artifact':source.relative_to(self.root).as_posix(),
            'hardware_license_id':'case-openemg-hardware-license',
            'license':'CERN-OHL-S-2.0',
        }
        snapshot.write_text(json.dumps(artifact_receipt,ensure_ascii=False,indent=2),encoding='utf-8')
        metadata={
            'id':source_id,'title':'OpenEMG AFE public EPRO2','url':artifact_receipt['url'],
            'local_path':snapshot.relative_to(self.root).as_posix(),
            'sha256':hashlib.sha256(snapshot.read_bytes()).hexdigest(),
            'retrieved_at':'2026-11-29T00:00:00Z','authority':'Open hardware source fixture',
            'license_or_terms':'CERN-OHL-S-2.0 hardware license',
            'claims':['Public EPRO2 fixture'],'limitations':['Fixture only']
        }
        registry=self.root/'research/cases/sources.json'
        registry.parent.mkdir(parents=True,exist_ok=True)
        registry.write_text(json.dumps([metadata]),encoding='utf-8')
        return source,sha,metadata

    def test_public_local_epro2_import_is_hash_bound_local_only_and_retry_gated(self):
        source,source_hash,_=self._register_public_local_epro2_source()
        self.client.list_sessions.return_value={'sessions':[{'session_id':'offline-session','backend':'cli','status':'alive'}]}
        target=self.root/'local/drawing/public-projects'/source_hash
        project_uuid='a'*64
        calls=[]
        def import_archive(action,session_id,args,**kwargs):
            calls.append((action,session_id,args,kwargs))
            self.assertEqual(action,'import_local_epro2')
            self.assertEqual(session_id,'offline-session')
            self.assertEqual(args['source_path'],source.as_posix())
            self.assertEqual(args['project_directory'],target.as_posix())
            self.assertEqual(args['expected_source_sha256'],source_hash)
            self.assertEqual(kwargs['backend'],'cli')
            if len(calls)==1:
                return {'status':'unsupported','value':{'ok':False,'status':'unsupported',
                    'reason':'Local EPRJ3 import requires JLCEDA half-offline or offline mode'}}
            target.mkdir(parents=True)
            (target/'OpenEMG.eprj3').write_text('{}',encoding='utf-8')
            return {'status':'local_project_imported','evidence':{'script_sha256':'b'*64},
                'value':{'ok':True,'status':'local_project_imported','local_only':True,'cloud_upload':False,
                    'project_uuid':project_uuid,'project_directory':target.as_posix(),
                    'source_sha256':source_hash,'boards':[
                        {'board_name':'AFE','pcb_uuid':'c'*32,'schematic_uuid':'d'*32},
                        {'board_name':'Controller','pcb_uuid':'e'*32,'schematic_uuid':'f'*32}
                    ]}}
        self.client.invoke_script.side_effect=import_archive

        blocked=self.service.import_local_public_epro2('offline-session','case-openemg-pro-epro2-artifact')
        self.assertEqual(blocked['status'],'precondition_failed_no_project_created')
        self.assertTrue(blocked['retry_allowed'])
        self.assertFalse(target.exists())
        result=self.service.import_local_public_epro2('offline-session','case-openemg-pro-epro2-artifact')

        self.assertEqual(result['status'],'local_project_imported')
        self.assertTrue(result['local_only'])
        self.assertFalse(result['cloud_upload'])
        self.assertEqual(result['board_count'],2)
        self.assertEqual(result['source_id'],'case-openemg-pro-epro2-artifact')
        self.assertEqual(len(calls),2)
        attempt_root=self.root/'local/drawing/public-import-attempts'/source_hash
        receipts=[json.loads(path.read_text()) for path in attempt_root.glob('*.result.json')]
        self.assertCountEqual([row['status'] for row in receipts],['precondition_failed_no_project_created','local_project_imported'])

    def test_public_local_epro2_import_rejects_unlicensed_or_unregistered_artifact(self):
        source,_source_hash,metadata=self._register_public_local_epro2_source()
        metadata['license_or_terms']='Unknown terms'
        (self.root/'research/cases/sources.json').write_text(json.dumps([metadata]),encoding='utf-8')
        self.client.list_sessions.return_value={'sessions':[{'session_id':'offline-session','backend':'cli','status':'alive'}]}

        with self.assertRaisesRegex(DrawingError,'accepts only a registered CERN-OHL-S-2.0'):
            self.service.import_local_public_epro2('offline-session','case-openemg-pro-epro2-artifact')

        self.client.invoke_script.assert_not_called()

    def test_public_local_epro2_import_records_client_preflight_as_unsubmitted(self):
        self._register_public_local_epro2_source()
        self.client.list_sessions.return_value={'sessions':[{'session_id':'offline-session','backend':'cli','status':'alive'}]}
        self.client.invoke_script.side_effect=EdaClientError(
            'Local EPRO2 conversion requires the exact isolated source hash and a new dedicated local/g0/native-project destination.'
        )

        result=self.service.import_local_public_epro2('offline-session','case-openemg-pro-epro2-artifact')

        self.assertEqual(result['status'],'precondition_failed_no_project_created')
        self.assertTrue(result['retry_allowed'])
        self.assertFalse(result['eda_invocation_started'])
        target=self.root/'local/drawing/public-projects'/result['source_sha256']
        self.assertFalse(target.exists())

    def test_public_local_epro2_import_bounds_repeated_mode_precondition_checks(self):
        _source,_source_sha,_metadata=self._register_public_local_epro2_source()
        self.client.list_sessions.return_value={'sessions':[{'session_id':'offline-session','backend':'cli','status':'alive'}]}
        self.client.invoke_script.side_effect=None
        self.client.invoke_script.return_value={'status':'unsupported','value':{'ok':False,'status':'unsupported',
            'reason':'Local EPRJ3 import requires JLCEDA half-offline or offline mode'}}

        for _ in range(2):
            result=self.service.import_local_public_epro2('offline-session','case-openemg-pro-epro2-artifact')
            self.assertEqual(result['status'],'precondition_failed_no_project_created')
            self.assertTrue(result['retry_allowed'])
        self.assertEqual(self.client.invoke_script.call_count,2)

        with self.assertRaisesRegex(DrawingError,'precondition retry limit'):
            self.service.import_local_public_epro2('offline-session','case-openemg-pro-epro2-artifact')
        self.assertEqual(self.client.invoke_script.call_count,2)

    def test_rp2040_local_kicad_import_hash_binds_offline_eprj3_and_retryable_precondition(self):
        source,source_hash=self._register_rp2040_local_kicad_source()
        session="offline-rp2040-session"
        self.client.list_sessions.return_value={"sessions":[{
            "session_id":session,"backend":"cli","status":"alive"}]}
        target=self.root/"local/board-challenges/native-projects"/source_hash
        calls=[]

        def import_local(action,session_id,args,**kwargs):
            calls.append((action,session_id,args,kwargs))
            self.assertEqual(action,"import_local_kicad_zip")
            self.assertEqual(session_id,session)
            self.assertEqual(args,{"source_path":source.as_posix(),
                "project_directory":target.as_posix(),"expected_source_sha256":source_hash})
            self.assertEqual(kwargs,{"backend":"cli","timeout_seconds":600})
            if len(calls)==1:
                return {"status":"unsupported","transport_ok":True,"value":{
                    "ok":False,"status":"precondition_failed_no_project_created",
                    "project_created":False,"archive_read":False,"retry_allowed":True,
                    "reason":"requires half-offline/offline"}}
            target.mkdir(parents=True)
            (target/"RP2040.eprj3").write_text("index",encoding="utf-8")
            return {"status":"local_kicad_project_imported","evidence":{"script_sha256":"a"*64},
                "value":{"ok":True,"status":"local_kicad_project_imported",
                    "local_only":True,"cloud_upload":False,
                    "source_id":drawing.RP2040_LOCAL_KICAD_SOURCE_ID,
                    "source_sha256":source_hash,"project_uuid":"project-local-rp2040",
                    "project_directory":target.as_posix(),"file_format":"EPRJ3",
                    "boards":[{"board_name":"RP2040","pcb_uuid":"pcb-rp2040",
                        "schematic_uuid":"sch-rp2040"}],
                    "editor_version":"4.1.100","limitation":"separate electrical validation required"}}

        self.client.invoke_script.side_effect=import_local
        with patch("drawing.RP2040_LOCAL_KICAD_ARCHIVE_SHA256",source_hash):
            blocked=self.service.import_local_rp2040_kicad(session)
            self.assertEqual(blocked["status"],"precondition_failed_no_project_created")
            self.assertTrue(blocked["retry_allowed"])
            self.assertFalse(blocked["source_project_may_exist"])
            self.assertFalse(blocked["archive_read"])
            self.assertTrue(blocked["transport_ok"])
            self.assertEqual(blocked["action_status"],"precondition_failed_no_project_created")
            self.assertFalse(target.exists())
            imported=self.service.import_local_rp2040_kicad(session)
            self.assertEqual(imported["status"],"local_kicad_project_imported")
            self.assertTrue(imported["local_only"])
            self.assertFalse(imported["cloud_upload"])
            self.assertEqual(imported["board_count"],1)
            self.assertEqual(imported["project_index"],
                (target/"RP2040.eprj3").relative_to(self.root).as_posix())
            reused=self.service.import_local_rp2040_kicad(session)
            self.assertTrue(reused["already_imported"])
            extra_index=target/"Second.eprj3"
            extra_index.write_text("second index",encoding="utf-8")
            with self.assertRaisesRegex(DrawingError,"exactly one nonempty EPRJ3 index"):
                self.service.import_local_rp2040_kicad(session)
            extra_index.unlink()
            result_path=next(path for path in
                (self.root/"local/board-challenges/native-project-attempts"/source_hash).glob("*.result.json")
                if json.loads(path.read_text(encoding="utf-8")).get("status")=="local_kicad_project_imported")
            success=json.loads(result_path.read_text(encoding="utf-8"))
            success["attempt_id"]="f"*32
            result_path.write_text(json.dumps(success),encoding="utf-8")
            with self.assertRaisesRegex(DrawingError,"attempt/result pair"):
                self.service.import_local_rp2040_kicad(session)
        self.assertEqual(len(calls),2)
        attempts=self.root/"local/board-challenges/native-project-attempts"/source_hash
        receipts=[json.loads(path.read_text(encoding="utf-8")) for path in attempts.glob("*.result.json")]
        self.assertCountEqual([item["status"] for item in receipts],
            ["precondition_failed_no_project_created","local_kicad_project_imported"])

    def test_rp2040_local_kicad_import_persists_post_import_tree_inspection_failure(self):
        source,source_hash=self._register_rp2040_local_kicad_source()
        session="offline-rp2040-session"
        self.client.list_sessions.return_value={"sessions":[{
            "session_id":session,"backend":"cli","status":"alive"}]}
        target=self.root/"local/board-challenges/native-projects"/source_hash

        def import_local(_action,_session_id,_args,**_kwargs):
            target.mkdir(parents=True)
            (target/"RP2040.eprj3").write_text("index",encoding="utf-8")
            return {"status":"local_kicad_project_imported","evidence":{"script_sha256":"a"*64},
                "value":{"ok":True,"status":"local_kicad_project_imported",
                    "local_only":True,"cloud_upload":False,
                    "source_id":drawing.RP2040_LOCAL_KICAD_SOURCE_ID,
                    "source_sha256":source_hash,"project_uuid":"project-local-rp2040",
                    "project_directory":target.as_posix(),"file_format":"EPRJ3",
                    "boards":[{"board_name":"RP2040","pcb_uuid":"pcb-rp2040",
                        "schematic_uuid":"sch-rp2040"}]}}

        self.client.invoke_script.side_effect=import_local
        original_iterdir=Path.iterdir

        def fail_target_inspection(path):
            if path==target:
                raise PermissionError("simulated EPRJ3 tree inspection failure")
            return original_iterdir(path)

        with patch("drawing.RP2040_LOCAL_KICAD_ARCHIVE_SHA256",source_hash):
            with patch.object(Path,"iterdir",new=fail_target_inspection):
                with self.assertRaisesRegex(DrawingError,"local EPRJ3 validation failed"):
                    self.service.import_local_rp2040_kicad(session)

        attempts=self.root/"local/board-challenges/native-project-attempts"/source_hash
        receipts=[json.loads(path.read_text(encoding="utf-8"))
            for path in attempts.glob("*.result.json")]
        self.assertEqual(len(receipts),1)
        self.assertEqual(receipts[0]["status"],"partial_or_failed")
        self.assertFalse(receipts[0]["retry_allowed"])
        self.assertTrue(receipts[0]["project_created"])
        self.assertTrue(receipts[0]["source_project_may_exist"])
        self.assertEqual(receipts[0]["validation_error_type"],"PermissionError")
        self.assertIn("simulated EPRJ3 tree inspection failure",receipts[0]["validation_error"])

        with patch("drawing.RP2040_LOCAL_KICAD_ARCHIVE_SHA256",source_hash):
            with self.assertRaisesRegex(DrawingError,"unknown/partial attempts cannot be retried"):
                self.service.import_local_rp2040_kicad(session)
        self.client.invoke_script.assert_called_once()

    def test_rp2040_local_kicad_import_rejects_an_unregistered_or_non_mit_source(self):
        _source,source_hash=self._register_rp2040_local_kicad_source()
        registry=self.root/"research/cases/sources.json"
        rows=json.loads(registry.read_text(encoding="utf-8"))
        rows[-1]["license_or_terms"]="Terms not registered"
        registry.write_text(json.dumps(rows),encoding="utf-8")
        self.client.list_sessions.return_value={"sessions":[{
            "session_id":"offline-session","backend":"cli","status":"alive"}]}

        with patch("drawing.RP2040_LOCAL_KICAD_ARCHIVE_SHA256",source_hash):
            with self.assertRaisesRegex(DrawingError,"not explicitly MIT licensed"):
                self.service.import_local_rp2040_kicad("offline-session")

        self.client.invoke_script.assert_not_called()

    def test_rp2040_local_kicad_unknown_attempt_is_persisted_and_never_retried(self):
        _source,source_hash=self._register_rp2040_local_kicad_source()
        session="offline-session"
        self.client.list_sessions.return_value={"sessions":[{
            "session_id":session,"backend":"cli","status":"alive"}]}
        self.client.invoke_script.side_effect=None
        self.client.invoke_script.return_value={"status":"unknown","value":{
            "ok":False,"status":"outcome_unknown","outcome_unknown":True,
            "project_created":False,"source_project_may_exist":True}}

        with patch("drawing.RP2040_LOCAL_KICAD_ARCHIVE_SHA256",source_hash):
            with self.assertRaisesRegex(DrawingError,"outcome is unknown"):
                self.service.import_local_rp2040_kicad(session)
            with self.assertRaisesRegex(DrawingError,"unknown/partial attempts cannot be retried"):
                self.service.import_local_rp2040_kicad(session)

        self.assertEqual(self.client.invoke_script.call_count,1)
        attempts=self.root/"local/board-challenges/native-project-attempts"/source_hash
        receipts=[json.loads(path.read_text(encoding="utf-8")) for path in attempts.glob("*.result.json")]
        self.assertEqual([item["status"] for item in receipts],["outcome_unknown"])
        self.assertFalse(receipts[0]["retry_allowed"])
        self.assertIsNone(receipts[0]["project_created"])
        self.assertTrue(receipts[0]["source_project_may_exist"])

    def test_rp2040_local_kicad_import_lock_rejects_concurrent_submission_and_releases(self):
        _source,source_hash=self._register_rp2040_local_kicad_source()
        session="offline-lock-session"
        self.client.list_sessions.return_value={"sessions":[{
            "session_id":session,"backend":"cli","status":"alive"}]}
        entered=threading.Event();finish=threading.Event();errors=[]

        def invoke(*_args,**_kwargs):
            entered.set()
            if not finish.wait(5):
                raise TimeoutError("test did not release the held import")
            return {"status":"unsupported","value":{
                "ok":False,"status":"precondition_failed_no_project_created",
                "project_created":False,"archive_read":False,"retry_allowed":True}}

        self.client.invoke_script.side_effect=invoke

        def first_call():
            try:
                self.service.import_local_rp2040_kicad(session)
            except Exception as exc:
                errors.append(exc)

        with patch("drawing.RP2040_LOCAL_KICAD_ARCHIVE_SHA256",source_hash):
            worker=threading.Thread(target=first_call)
            worker.start()
            self.assertTrue(entered.wait(5),"first import never reached EDA invocation")
            with self.assertRaisesRegex(DrawingError,"already running"):
                self.service.import_local_rp2040_kicad(session)
            finish.set();worker.join(5)
            self.assertFalse(worker.is_alive())
            self.assertEqual(errors,[])
            with drawing.exclusive_file_lock(self.root/"local/board-challenges/native-project-attempts"/
                    source_hash/".import.lock"):
                pass
        self.client.invoke_script.assert_called_once()

    def test_rp2040_import_lock_excludes_another_process_and_releases_after_process_exit(self):
        lock_path=self.root/"local/board-challenges/native-project-attempts"/("f"*64)/".import.lock"
        tools_dir=Path(__file__).resolve().parents[1]/"tools"
        child_code=(
            "import os,sys,time\n"
            "from pathlib import Path\n"
            "sys.path.insert(0,sys.argv[1])\n"
            "from drawing import exclusive_file_lock\n"
            "with exclusive_file_lock(Path(sys.argv[2])):\n"
            "    print('locked',flush=True)\n"
            "    time.sleep(2)\n"
            "    os._exit(0)\n"
        )
        process=subprocess.Popen([sys.executable,"-c",child_code,str(tools_dir),str(lock_path)],
            stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            self.assertEqual(process.stdout.readline().strip(),"locked")
            with self.assertRaisesRegex(DrawingError,"already running"):
                with drawing.exclusive_file_lock(lock_path):
                    self.fail("a second process acquired the same import lock")
            _stdout_tail,stderr=process.communicate(timeout=5)
            self.assertEqual(process.returncode,0,stderr)
            with drawing.exclusive_file_lock(lock_path):
                pass
        finally:
            if process.poll() is None:
                process.kill();process.wait(timeout=5)

    def test_rp2040_local_kicad_post_import_failure_is_persisted_non_retryable(self):
        _source,source_hash=self._register_rp2040_local_kicad_source()
        session="offline-session"
        self.client.list_sessions.return_value={"sessions":[{
            "session_id":session,"backend":"cli","status":"alive"}]}
        self.client.invoke_script.return_value={"status":"partial","value":{
            "ok":False,"status":"partial","project_created":True,
            "project_uuid":"project-local-rp2040"}}

        with patch("drawing.RP2040_LOCAL_KICAD_ARCHIVE_SHA256",source_hash):
            with self.assertRaisesRegex(DrawingError,"do not retry"):
                self.service.import_local_rp2040_kicad(session)
            with self.assertRaisesRegex(DrawingError,"unknown/partial attempts cannot be retried"):
                self.service.import_local_rp2040_kicad(session)

        self.assertEqual(self.client.invoke_script.call_count,1)

    def test_authorized_cloud_epro2_import_registers_smallest_board_and_is_idempotent(self):
        source=self.root/'local/g0/source-project.epro2';source.parent.mkdir(parents=True);source.write_bytes(b'isolated EPRO2')
        session='authorized-session';slug='pcb-g0-epro2-20261126';friendly='PCB G0 EPRO2 test 2026-11-26'
        source_hash=hashlib.sha256(source.read_bytes()).hexdigest();project_uuid='a'*64
        boards=[{'board_name':'Core','pcb_uuid':'b'*32,'schematic_uuid':'c'*32,'schematic_page_count':9},
                {'board_name':'LCD','pcb_uuid':'d'*32,'schematic_uuid':'e'*32,'schematic_page_count':1}]
        self.client.list_sessions.return_value={'sessions':[{'session_id':session,'backend':'cli','status':'alive'}]}
        def invoke(action,session_id,args,**kwargs):
            if action=='inspect_project_by_slug':
                return {'status':'observed','value':{'ok':True,'absence_confirmed':True,'exact_match_count':0}}
            if action=='inspect_project':
                return {'status':'unavailable','value':{'status':'unavailable','reason':'No current project is selected in EDA.'}}
            if action=='import_cloud_epro2':
                self.assertEqual(session_id,session)
                self.assertEqual(args['source_path'],source.as_posix())
                self.assertEqual(args['expected_source_sha256'],source_hash)
                self.assertEqual(args['project_slug'],slug)
                self.assertEqual(args['project_friendly_name'],friendly)
                return {'status':'new_user_project_created','business_status':'ok',
                    'evidence':{'script_sha256':'f'*64},'value':{'ok':True,'status':'new_user_project_created',
                    'cloud_upload':True,'source_sha256':source_hash,'project_slug':slug,'project_uuid':project_uuid,
                    'friendly_name':friendly,'boards':boards}}
            raise AssertionError(action)
        self.client.invoke_script.side_effect=invoke

        result=self.service.import_cloud_epro2(session,slug,friendly)

        self.assertEqual(result['status'],'reference_project_imported')
        self.assertTrue(result['cloud_upload'])
        self.assertFalse(result['source_files_are_public'])
        self.assertEqual(result['project_uuid'],project_uuid)
        self.assertEqual(result['source_board_name'],'LCD')
        self.assertEqual(result['source_pcb_uuid'],'d'*32)
        self.assertEqual(result['source_schematic_uuid'],'e'*32)
        self.assertEqual(result['source_board_selection_basis'],'minimum associated schematic page count, then Board name')
        calls=self.client.invoke_script.call_count
        self.assertEqual(self.service.import_cloud_epro2(session,slug,friendly),result)
        self.assertEqual(self.client.invoke_script.call_count,calls)
        attempt=json.loads((self.root/'local/drawing/references'/f'{slug}.attempt.json').read_text())
        receipt=json.loads((self.root/'local/drawing/references'/f'{slug}.result.json').read_text())
        self.assertEqual(attempt['source_sha256'],source_hash)
        self.assertEqual(receipt['status'],'new_user_project_imported')

    def test_cloud_epro2_unknown_attempt_requires_repeated_absence_lookup_before_one_retry(self):
        source=self.root/'local/g0/source-project.epro2';source.parent.mkdir(parents=True);source.write_bytes(b'isolated EPRO2')
        session='authorized-session';slug='pcb-g0-epro2-20261126';friendly='PCB G0 EPRO2 test 2026-11-26'
        self.client.list_sessions.return_value={'sessions':[{'session_id':session,'backend':'cli','status':'alive'}]}
        source_hash=hashlib.sha256(source.read_bytes()).hexdigest()
        boards=[{'board_name':'LCD','pcb_uuid':'b'*32,'schematic_uuid':'c'*32,'schematic_page_count':1}]
        cloud_attempts=0;lookups=0
        def invoke(action,*args,**kwargs):
            nonlocal cloud_attempts,lookups
            if action=='inspect_project_by_slug':
                lookups+=1
                return {'status':'observed','value':{'ok':True,'absence_confirmed':True,'exact_match_count':0},
                    'evidence':{'script_sha256':'d'*64}}
            if action=='inspect_project':return {'status':'unavailable','value':{'status':'unavailable','reason':'No current project is selected in EDA.'}}
            if action=='import_cloud_epro2':
                cloud_attempts+=1
                if cloud_attempts==1:
                    return {'status':'error','value':{'ok':False,'status':'outcome_unknown',
                        'source_project_may_exist':True,'reason':'project UUID missing after submission'}}
                return {'status':'new_user_project_created','value':{'ok':True,'status':'new_user_project_created',
                    'cloud_upload':True,'source_sha256':source_hash,'project_slug':slug,'project_uuid':'a'*64,
                    'friendly_name':friendly,'boards':boards}}
            raise AssertionError(action)
        self.client.invoke_script.side_effect=invoke
        with self.assertRaisesRegex(DrawingError,'did not confirm a complete authorized account import'):
            self.service.import_cloud_epro2(session,slug,friendly)
        receipt=json.loads((self.root/'local/drawing/references'/f'{slug}.result.json').read_text())
        self.assertTrue(receipt['source_project_may_exist'])
        recovered=self.service.import_cloud_epro2(session,slug,friendly)
        self.assertEqual(recovered['status'],'reference_project_imported')
        self.assertEqual(recovered['project_uuid'],'a'*64)
        self.assertEqual(cloud_attempts,2)
        self.assertEqual(lookups,3)
        self.assertTrue(list((self.root/'local/drawing/references/import-recovery'/slug).glob('*.json')))

    def test_cloud_epro2_import_has_a_three_submission_hard_limit(self):
        source=self.root/'local/g0/source-project.epro2';source.parent.mkdir(parents=True);source.write_bytes(b'isolated EPRO2')
        session='authorized-session';slug='pcb-g0-epro2-20261126';friendly='PCB G0 EPRO2 test 2026-11-26'
        self.client.list_sessions.return_value={'sessions':[{'session_id':session,'backend':'cli','status':'alive'}]}
        uploads=0;lookups=0
        def invoke(action,*args,**kwargs):
            nonlocal uploads,lookups
            if action=='inspect_project_by_slug':
                lookups+=1
                return {'status':'observed','value':{'ok':True,'absence_confirmed':True,'exact_match_count':0}}
            if action=='inspect_project':
                return {'status':'unavailable','value':{'status':'unavailable','reason':'No current project is selected in EDA.'}}
            if action=='import_cloud_epro2':
                uploads+=1
                return {'status':'error','value':{'ok':False,'status':'outcome_unknown',
                    'source_project_may_exist':True,'reason':'project UUID missing after submission'}}
            raise AssertionError(action)
        self.client.invoke_script.side_effect=invoke
        for _ in range(3):
            with self.assertRaisesRegex(DrawingError,'did not confirm a complete authorized account import'):
                self.service.import_cloud_epro2(session,slug,friendly)
        with self.assertRaisesRegex(DrawingError,'bounded account-import retry limit'):
            self.service.import_cloud_epro2(session,slug,friendly)
        self.assertEqual(uploads,3)
        self.assertEqual(lookups,5)
        attempts=list((self.root/'local/drawing/references').glob(f'{slug}*.attempt.json'))
        self.assertEqual(len(attempts),3)

    def test_resume_recovered_schematic_import_requires_the_exact_saved_fingerprint(self):
        cid='a'*32;creation='b'*32;project='3'*32;target_pcb='6'*32;target_sch='7'*32
        source_netlist={'projectId':project,'components':{'UID1':{'props':{'Designator':'R1','Unique ID':'UID1',
            'Convert to PCB':'yes','Device':'d'*32,'Footprint':'e'*32},
            'pinInfoMap':{'1':{'number':'1','net':'GND'}}}}}
        signature=native_schematic_connectivity_signature(source_netlist)
        netlist_bytes=json.dumps(source_netlist,separators=(',',':')).encode('utf-8')
        netlist_path=self.root/'local/eda-snapshots'/f'g0-source-{creation}.netlist.json'
        netlist_path.parent.mkdir(parents=True);netlist_path.write_bytes(netlist_bytes)
        capture={'path':netlist_path.relative_to(self.root).as_posix(),'sha256':digest(netlist_bytes),
            'bytes':len(netlist_bytes),'connectivity_signature':signature}
        baseline={'format':'JLCEDA G0 pre-import project inventory v1','creation_id':creation,'copy_id':cid,
            'project_uuid':project,'source_board_name':'source board','source_pcb_uuid':'1'*32,
            'source_schematic_uuid':'2'*32,'boards':[{'name':'source board','pcb_uuid':'1'*32,'schematic_uuid':'2'*32}],
            'source_schematic_native_netlist':capture}
        baseline_raw=json.dumps(baseline,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf-8')
        baseline['sha256']=digest(baseline_raw)
        board_root=self.root/'local/drawing/board-creations';board_root.mkdir(parents=True)
        (board_root/f'{creation}.baseline.json').write_text(json.dumps(baseline),encoding='utf-8')
        (board_root/f'{creation}.attempt.json').write_text(json.dumps({'creation_id':creation,'copy_id':cid,
            'project_uuid':project,'source_board_name':'source board','source_pcb_uuid':'1'*32,
            'source_schematic_uuid':'2'*32,'baseline_path':f'local/drawing/board-creations/{creation}.baseline.json',
            'baseline_sha256':baseline['sha256']}),encoding='utf-8')
        recovery={'format':'JLCEDA G0 uncertain import recovery v1','creation_id':creation,'copy_id':cid,
            'project_uuid':project,'status':'new_board_identified','source_connectivity_signature':signature,
            'identified_board':{'name':'derived board','pcb_uuid':target_pcb,'schematic_uuid':target_sch,
                'captured_page_uuid':'target-page','native_netlist_sha256':digest(netlist_bytes),
                'connectivity_signature':signature}}
        (board_root/f'{creation}.recovery.result.json').write_text(json.dumps(recovery),encoding='utf-8')
        native_copy=self.root/'local/drawing/copies'/cid
        native_copy.mkdir(parents=True)
        native_path=native_copy/'native.eprj3';native_path.write_text('{}',encoding='utf-8')
        copy_record={'copy_id':cid,'workspace_kind':'native_copy','session_id':'cli-session',
            'project_uuid':project,'path':str(native_path),'original_hashes':{},
            'source_board_name':'source board','source_pcb_uuid':'1'*32,
            'source_schematic_uuid':'2'*32,'status':'copy_opened'}
        (self.root/'local/drawing/copies'/f'{cid}.json').write_text(json.dumps(copy_record),encoding='utf-8')
        self.client.list_sessions.return_value={'sessions':[{'session_id':'cli-session','backend':'cli','status':'alive'}]}
        validation={'ok':True,'status':'reopen_verified','comparison_status':'pass','project_uuid':project,
            'pcb_uuid':target_pcb,'schematic_connectivity_signature':signature,
            'counts':{'expected_components':1,'live_pcb_components':1,'live_physical_pads':1},
            'schematic_native_netlist':{'sha256':digest(netlist_bytes)},
            'device_footprint_pairs':[{'device_uuid':'d'*32,'footprint_uuid':'e'*32}]}
        def invoke(action,session,args,**kwargs):
            if action=='initialize_layout_board':
                self.assertEqual(args['expected_component_count'],signature['component_count'])
                self.assertEqual(args['expected_pin_count'],signature['pin_count'])
                self.assertEqual(args['expected_connectivity_signature_sha256'],signature['sha256'])
                return {'status':'fresh_board_ready','value':{'ok':True,'status':'fresh_board_ready',
                    'project_uuid':project,'source_board_still_present':True,'layout_board_name':'derived board',
                    'layout_pcb_uuid':target_pcb,'layout_schematic_uuid':target_sch,'component_count':1,
                    'net_count':1,'import_returned':True,'layout_ready_for_placement':True,
                    'existing_track_count':0,'existing_via_count':0,'existing_outline_count':0,
                    'preimport_schematic_signature':{"connectivity_signature_sha256":signature["sha256"]}}}
            if action=='verify_imported_board':
                return {'status':'reopen_verified','value':validation}
            raise AssertionError(action)
        self.client.invoke_script.side_effect=invoke
        self.service.bound=Mock()
        self.service._verify_component_library_bindings=Mock(return_value={
            'status':'pass','pair_count':1,'device_found_count':1,'footprint_found_count':1,
            'device_library_mapping_audit_status':'unknown_package_mapping_schema_requires_decoder',
            'pairs':[{'device_uuid':'d'*32,'footprint_uuid':'e'*32,'device_found':True,
                'footprint_found':True,'requested_footprint_is_device_bound':True}]})
        self.service._verify_saved_board_in_fresh_session=Mock(return_value={
            'verification_session_id':'independent-session','old_session_released':False,
            'reopen_validation':{'status':'reopen_verified','comparison_status':'pass',
                'counts':{'expected_components':1,'live_pcb_components':1,'live_physical_pads':1}}})

        result=self.service.resume_recovered_schematic_import(cid,creation)

        self.assertEqual(result['status'],'g0_validation_complete')
        self.assertFalse(result['retry_allowed'])
        self.assertEqual(result['device_library_mapping_audit_status'],'unknown_package_mapping_schema_requires_decoder')
        updated=json.loads((self.root/'local/drawing/copies'/f'{cid}.json').read_text())
        self.assertTrue(updated['layout_ready_for_placement'])
        self.assertEqual(updated['recovered_layout_pcb_uuid'],target_pcb)
        self.assertEqual(self.client.invoke_script.call_args_list[0].args[0],'initialize_layout_board')
        self.assertEqual(self.client.invoke_script.call_args_list[1].args[0],'verify_imported_board')
        self.service._verify_saved_board_in_fresh_session.assert_called_once()
        cleanup=json.loads((board_root/f'{cid}.cleanup-documents.json').read_text())
        self.assertEqual(cleanup['source']['pcb_uuid'],'1'*32)
        self.assertEqual(cleanup['documents'][0]['pcb_uuid'],target_pcb)
        self.assertFalse(cleanup['cleanup_verified'])
        with self.assertRaisesRegex(DrawingError,'Existing recovered-board attempt'):
            self.service.resume_recovered_schematic_import(cid,creation)
        self.assertEqual(self.client.invoke_script.call_count,2)

    def test_orphan_layout_resume_refuses_a_pcb_with_a_persisted_failed_import(self):
        copy_id='a'*32;project='b'*32;source_pcb='c'*32;source_sch='d'*32
        layout_pcb='e'*32;layout_sch='f'*32
        references=self.root/'local/drawing/references';references.mkdir(parents=True)
        (references/f'{copy_id}.json').write_text(json.dumps({
            'copy_id':copy_id,'workspace_kind':'imported_reference_project','session_id':'cli-session',
            'project_uuid':project,'source_board_name':'source board','source_pcb_uuid':source_pcb,
            'source_schematic_uuid':source_sch,'status':'reference_project_imported'}),encoding='utf-8')
        board_creations=self.root/'local/drawing/board-creations';board_creations.mkdir(parents=True)
        (board_creations/f'{"1"*32}.resume-{"2"*32}.result.json').write_text(json.dumps({
            'copy_id':copy_id,'project_uuid':project,'layout_pcb_uuid':layout_pcb,
            'status':'import_failed_or_unknown','retry_allowed':False}),encoding='utf-8')
        self.service.bound=Mock()

        with self.assertRaisesRegex(DrawingError,'already consumed this PCB import'):
            self.service.associate_reference_layout_board(
                copy_id,'source board',source_pcb,source_sch,layout_pcb,layout_sch
            )

        self.client.invoke_script.assert_not_called()
        self.assertEqual(list(board_creations.glob('*.associate-reference.attempt.json')),[])

    def test_orphan_layout_resume_persists_one_failed_attempt_and_refuses_replay(self):
        copy_id='a'*32;project='b'*32;source_pcb='c'*32;source_sch='d'*32
        layout_pcb='e'*32;layout_sch='f'*32
        references=self.root/'local/drawing/references';references.mkdir(parents=True)
        (references/f'{copy_id}.json').write_text(json.dumps({
            'copy_id':copy_id,'workspace_kind':'imported_reference_project','session_id':'cli-session',
            'project_uuid':project,'source_board_name':'source board','source_pcb_uuid':source_pcb,
            'source_schematic_uuid':source_sch,'status':'reference_project_imported'}),encoding='utf-8')
        self.service.bound=Mock()
        self.client.invoke_script.side_effect=None
        self.client.invoke_script.return_value={'status':'observed','evidence':{'script_sha256':'9'*64},
            'value':{'ok':False,'status':'partial','reason':'Explicit schematic import returned false',
                'layout_pcb_uuid':layout_pcb,'import_returned':False,'component_count':0}}

        with self.assertRaisesRegex(DrawingError,'preserve this receipt and do not retry'):
            self.service.associate_reference_layout_board(
                copy_id,'source board',source_pcb,source_sch,layout_pcb,layout_sch
            )

        result_files=list((self.root/'local/drawing/board-creations').glob('*.associate-reference.result.json'))
        self.assertEqual(len(result_files),1)
        receipt=json.loads(result_files[0].read_text(encoding='utf-8'))
        self.assertEqual(receipt['status'],'failed')
        self.assertFalse(receipt['retry_allowed'])
        self.assertEqual(self.client.invoke_script.call_count,1)
        with self.assertRaisesRegex(DrawingError,'already has an association/import attempt'):
            self.service.associate_reference_layout_board(
                copy_id,'source board',source_pcb,source_sch,layout_pcb,layout_sch
            )
        self.assertEqual(self.client.invoke_script.call_count,1)

    def test_orphan_layout_resume_registers_one_successful_target_without_replaying(self):
        copy_id='a'*32;project='b'*32;source_pcb='c'*32;source_sch='d'*32
        layout_pcb='e'*32;layout_sch='f'*32
        references=self.root/'local/drawing/references';references.mkdir(parents=True)
        (references/f'{copy_id}.json').write_text(json.dumps({
            'copy_id':copy_id,'workspace_kind':'imported_reference_project','session_id':'cli-session',
            'project_uuid':project,'source_board_name':'source board','source_pcb_uuid':source_pcb,
            'source_schematic_uuid':source_sch,'status':'reference_project_imported'}),encoding='utf-8')
        self.service.bound=Mock()
        self.client.invoke_script.side_effect=None
        self.client.invoke_script.return_value={'status':'observed','evidence':{'script_sha256':'9'*64},
            'value':{'ok':True,'status':'fresh_board_ready','project_uuid':project,
                'source_board_still_present':True,'source_board_association_intact':True,
                'layout_board_name':'layout board','layout_pcb_uuid':layout_pcb,
                'layout_schematic_uuid':layout_sch,'layout_ready_for_placement':True,
                'import_returned':True,'component_count':37,'net_count':51,
                'existing_track_count':0,'existing_via_count':0,'existing_outline_count':0}}

        result=self.service.associate_reference_layout_board(
            copy_id,'source board',source_pcb,source_sch,layout_pcb,layout_sch
        )

        self.assertEqual(result['status'],'fresh_board_ready')
        self.assertTrue(json.loads((references/f'{copy_id}.json').read_text())['layout_ready_for_placement'])
        self.assertEqual(len(list((self.root/'local/drawing/board-creations').glob('*.associate-reference.result.json'))),1)
        with self.assertRaisesRegex(DrawingError,'already has an association/import attempt'):
            self.service.associate_reference_layout_board(
                copy_id,'source board',source_pcb,source_sch,layout_pcb,layout_sch
            )
        self.assertEqual(self.client.invoke_script.call_count,1)

    def test_recovered_gui_copy_layout_passes_only_persisted_connectivity_fingerprint(self):
        copy_id='a'*32;project='b'*32;source_pcb='c'*32;source_sch='d'*32
        layout_board='recovered layout';layout_pcb='e'*32;layout_sch='f'*32;creation='1'*32
        signature={'sha256':'9'*64,'project_uuid':project,'component_count':37,'pin_count':202}
        gui_root=self.root/'local/drawing/gui-copies';gui_root.mkdir(parents=True)
        (gui_root/f'{copy_id}.json').write_text(json.dumps({
            'copy_id':copy_id,'workspace_kind':'gui_test_copy','session_id':'fixture-session',
            'project_uuid':project,'source_pcb_uuid':source_pcb,'pcb_uuid':source_pcb,
            'source_board_name':'source board','copy_board_name':'copy board',
            'source_schematic_uuid':source_sch,'schematic_uuid':source_sch,'status':'active'}),encoding='utf-8')
        board_root=self.root/'local/drawing/board-creations';board_root.mkdir(parents=True)
        (board_root/f'{copy_id}.cleanup-documents.json').write_text(json.dumps({
            'copy_id':copy_id,'project_uuid':project,'documents':[{
                'board_name':layout_board,'pcb_uuid':layout_pcb,'schematic_uuid':layout_sch,
                'creation_id':creation,'status':'timeout_recovered_identity'}]}),encoding='utf-8')
        (board_root/f'{creation}.recovery.result.json').write_text(json.dumps({
            'creation_id':creation,'copy_id':copy_id,'project_uuid':project,
            'status':'new_board_identified','import_replayed':False,
            'identified_board':{'name':layout_board,'pcb_uuid':layout_pcb,
                'schematic_uuid':layout_sch,'connectivity_signature':signature}}),encoding='utf-8')
        def invoke(action,session_id,args,**kwargs):
            self.assertEqual(action,'initialize_layout_board')
            self.assertEqual(args['expected_component_count'],37)
            self.assertEqual(args['expected_pin_count'],202)
            self.assertEqual(args['expected_connectivity_signature_sha256'],'9'*64)
            return {'status':'observed','value':{'ok':True,'project_uuid':project,
                'source_board_still_present':True,'source_board_association_unchanged':True,
                'layout_copied':False,'layout_ready_for_placement':True,
                'layout_board_name':layout_board,'layout_pcb_uuid':layout_pcb,
                'layout_schematic_uuid':layout_sch,'component_count':37,'net_count':51,
                'existing_track_count':0,'existing_via_count':0,'existing_outline_count':0}}
        self.client.invoke_script.side_effect=invoke

        result=self.service.initialize_copy_layout_board(copy_id,'copy board',source_pcb,source_sch,
            layout_board,layout_sch,layout_pcb_uuid=layout_pcb)

        self.assertTrue(result['layout_ready_for_placement'])
        attempt=json.loads((board_root/f'{result["recovery_id"]}.attempt.json').read_text())
        self.assertEqual(attempt['recovered_creation_id'],creation)
        self.assertEqual(attempt['connectivity_signature'],signature)

    def test_eprj3_clones_supporting_directory(self):
        p=self.root/'raw'/'native';(p/'pcb').mkdir(parents=True)
        (p/'main.eprj3').write_text('{}');(p/'pcb'/'board.epcb2').write_text('board')
        r=self.service.copy_project('raw/native/main.eprj3')
        self.assertEqual((self.root/r['path']).parent.joinpath('pcb/board.epcb2').read_text(),'board')

    def test_schematic_only_eprj3_copy_registers_from_read_only_tree_when_focus_fails(self):
        source=self.root/'raw'/'schematic-only'
        source.mkdir(parents=True)
        (source/'main.eprj3').write_text('{}',encoding='utf-8')
        project_uuid='a'*64;schematic_uuid='b'*16;page_uuid='c'*16
        page={'uuid':page_uuid,'name':'Page1'}
        inspected={'ok':True,'read_only':True,'project':{'uuid':project_uuid},'pcbs':[],
            'boards':[{'name':'Board1','project_uuid':project_uuid,'pcb':None,
                'schematic':{'uuid':schematic_uuid,'pages':[page]}}],
            'schematics':[{'uuid':schematic_uuid,'parent_board_name':'Board1','pages':[page]}]}
        calls=[]
        def observe(action,_session,args,**_kwargs):
            calls.append((action,args))
            if action=='focus_working_copy':
                return {'status':'unavailable','value':{'ok':False,'reason':'no focused document'}}
            if action=='inspect_project':
                return {'status':'observed','value':inspected}
            raise AssertionError(action)
        self.client.invoke_script.side_effect=observe

        result=self.service.copy_project('raw/schematic-only/main.eprj3')

        self.assertEqual(result['status'],'copy_opened')
        self.assertEqual(result['project_uuid'],project_uuid)
        self.assertEqual(result['identity_source'],'read_only_schematic_only_project_tree')
        self.assertEqual([action for action,_args in calls],['focus_working_copy','inspect_project'])
        copy_path=self.service.base/'copies'/f"{result['copy_id']}.json"
        identity_path=self.service.base/'copies'/f"{result['copy_id']}.identity.json"
        self.assertEqual(json.loads(copy_path.read_text())['project_uuid'],project_uuid)
        self.assertEqual(json.loads(identity_path.read_text())['project_uuid'],project_uuid)

    def test_recover_schematic_only_copy_identity_inspects_without_reopening(self):
        copy_id='d'*32;project_uuid='e'*64;schematic_uuid='f'*16;page_uuid='1'*16
        copy_dir=self.service.base/'copies'/copy_id;copy_dir.mkdir(parents=True)
        native_path=copy_dir/'native.eprj3';native_path.write_text('{}',encoding='utf-8')
        self.opened=str(native_path)
        record={'copy_id':copy_id,'path':str(native_path),'session_id':'session',
            'original_hashes':{'native.eprj3':digest(b'{}')},'original_path':'source/native.eprj3'}
        self.service.write(self.service.base/'copies'/f'{copy_id}.json',record)
        page={'uuid':page_uuid,'name':'Page1'}
        inspected={'ok':True,'read_only':True,'project':{'uuid':project_uuid},'pcbs':[],
            'boards':[{'name':'Board1','project_uuid':project_uuid,'pcb':None,
                'schematic':{'uuid':schematic_uuid,'pages':[page]}}],
            'schematics':[{'uuid':schematic_uuid,'parent_board_name':'Board1','pages':[page]}]}
        def inspect_only(action,*_args,**_kwargs):
            if action!='inspect_project':
                raise AssertionError(action)
            return {'status':'observed','value':inspected}
        self.client.invoke_script.side_effect=inspect_only

        result=self.service.recover_native_schematic_only_copy_identity(copy_id)

        self.assertEqual(result['status'],'identity_recovered')
        self.assertEqual(result['project_uuid'],project_uuid)
        self.assertEqual(self.client.invoke_script.call_count,1)
        self.assertEqual(self.client.invoke_script.call_args.args[0],'inspect_project')
        self.assertFalse(any(call.args[0][0]=='open' for call in self.client._run_cli.call_args_list))
        updated=json.loads((self.service.base/'copies'/f'{copy_id}.json').read_text())
        identity=json.loads((self.service.base/'copies'/f'{copy_id}.identity.json').read_text())
        self.assertEqual(updated['project_uuid'],project_uuid)
        self.assertEqual(identity['project_uuid'],project_uuid)

    def test_recover_populated_native_copy_identity_from_exact_project_tree(self):
        copy_id='7'*32;project_uuid='8'*64;page_uuid_1='9'*16;page_uuid_2='a'*16
        copy_dir=self.service.base/'copies'/copy_id;copy_dir.mkdir(parents=True)
        native_path=copy_dir/'native.eprj3';native_path.write_text('{}',encoding='utf-8')
        self.opened=str(native_path)
        record={'copy_id':copy_id,'path':str(native_path),'session_id':'session',
            'original_hashes':{'native.eprj3':digest(b'{}')},'original_path':'source/native.eprj3'}
        self.service.write(self.service.base/'copies'/f'{copy_id}.json',record)
        page_1={'uuid':page_uuid_1,'name':'Source'}
        page_2={'uuid':page_uuid_2,'name':'Layout'}
        project_tree={'ok':True,'read_only':True,'project':{'uuid':project_uuid},
            'boards':[
                {'name':'Source','project_uuid':project_uuid,'pcb':{'uuid':'b'*16},
                    'schematic':{'uuid':'c'*16,'pages':[page_1]}},
                {'name':'Layout','project_uuid':project_uuid,'pcb':{'uuid':'d'*16},
                    'schematic':{'uuid':'e'*16,'pages':[page_2]}},
            ],
            'pcbs':[
                {'uuid':'b'*16,'name':'PCB1','parent_board_name':'Source'},
                {'uuid':'d'*16,'name':'PCB2','parent_board_name':'Layout'},
            ],
            'schematics':[
                {'uuid':'c'*16,'name':'SCH1','parent_board_name':'Source','pages':[page_1]},
                {'uuid':'e'*16,'name':'SCH2','parent_board_name':'Layout','pages':[page_2]},
            ]}
        self.client.invoke_script.return_value={'status':'observed','value':project_tree,
            'evidence':{'script_sha256':'f'*64}}
        self.client.invoke_script.side_effect=None

        result=self.service.recover_native_copy_identity(copy_id)

        self.assertEqual(result['status'],'identity_recovered')
        self.assertEqual(result['project_uuid'],project_uuid)
        self.assertTrue(result['tree_sha256'])
        self.assertEqual(self.client.invoke_script.call_count,1)
        self.assertEqual(self.client.invoke_script.call_args.args[0],'inspect_project')
        updated=json.loads((self.service.base/'copies'/f'{copy_id}.json').read_text())
        identity=json.loads((self.service.base/'copies'/f'{copy_id}.identity.json').read_text())
        self.assertEqual(updated['project_uuid'],project_uuid)
        self.assertEqual(updated['project_identity_source'],'read_only_native_project_tree')
        self.assertEqual(identity['tree_sha256'],result['tree_sha256'])

    def test_copy_inherits_layout_target_only_from_exact_registered_g0_copy(self):
        source_id='b'*32
        source_folder=self.service.base/'copies'/source_id;source_folder.mkdir(parents=True)
        source_index=source_folder/'source.eprj3';source_index.write_text('{}',encoding='utf-8')
        source_record={'copy_id':source_id,'workspace_kind':'native_copy','project_uuid':'c'*64,
            'path':str(source_index),'layout_mode':'schematic-derived','g0_source_import_validation':'pass',
            'schematic_linked_devices':True,'layout_board_name':'Layout','layout_pcb_uuid':'d'*16,
            'layout_schematic_uuid':'e'*16,'source_board_name':'Source','source_pcb_uuid':'f'*16,
            'source_schematic_uuid':'1'*16}
        (self.service.base/'copies'/f'{source_id}.json').write_text(json.dumps(source_record),encoding='utf-8')

        inherited=self.service._registered_layout_copy_metadata(source_folder,source_index)

        self.assertEqual(inherited['derived_from_copy_id'],source_id)
        self.assertEqual(inherited['derived_from_project_uuid'],'c'*64)
        self.assertEqual(inherited['layout_pcb_uuid'],'d'*16)
        self.assertFalse(inherited['layout_ready_for_placement'])
        source_record['g0_source_import_validation']='validation_failed'
        (self.service.base/'copies'/f'{source_id}.json').write_text(json.dumps(source_record),encoding='utf-8')
        self.assertIsNone(self.service._registered_layout_copy_metadata(source_folder,source_index))

    def test_four_layer_conversion_accepts_exact_inherited_native_layout_copy(self):
        copy_id='2'*32;project_uuid='3'*64;pcb_uuid='4'*16;schematic_uuid='5'*16
        copy_dir=self.service.base/'copies'/copy_id;copy_dir.mkdir(parents=True)
        native_path=copy_dir/'native.eprj3';native_path.write_text('{}',encoding='utf-8')
        record={'copy_id':copy_id,'workspace_kind':'native_copy','project_uuid':project_uuid,
            'session_id':'session','path':str(native_path),'layout_mode':'schematic-derived',
            'g0_source_import_validation':'pass','schematic_linked_devices':True,
            'layout_board_name':'Layout','layout_pcb_uuid':pcb_uuid,'layout_schematic_uuid':schematic_uuid}
        self.service.write(self.service.base/'copies'/f'{copy_id}.json',record)
        page={'uuid':'6'*16,'name':'Page'}
        tree={'project_uuid':project_uuid,'boards':[{'name':'Layout','project_uuid':project_uuid,
            'pcb':{'uuid':pcb_uuid},'schematic':{'uuid':schematic_uuid,'pages':[page]}}],
            'pcbs':[{'uuid':pcb_uuid,'name':'PCB2','parent_board_name':'Layout'}],
            'schematics':[{'uuid':schematic_uuid,'name':'SCH2','parent_board_name':'Layout','pages':[page]}]}
        self.service.bound=Mock()
        self.service._inspect_native_copy_project_tree=Mock(return_value=tree)
        required={'pcb_Layer.getAllLayers','pcb_Layer.getTheNumberOfCopperLayers',
            'pcb_Layer.setTheNumberOfCopperLayers','pcb_Document.beginCommandGroup',
            'pcb_Document.commitCommandGroup','pcb_Document.rollbackCommandGroup'}
        def invoke(_record,action,_args):
            if action=='open_project_pcb':return {'ok':True}
            if action=='inspect_environment':return {'ok':True,'capabilities':{name:True for name in required}}
            if action=='drawing_state':return {'semantic_source_sha256':'a'*64,
                'layers':[{'id':1,'type':'SIGNAL','layerStatus':1},{'id':2,'type':'SIGNAL','layerStatus':1}]}
            if action=='inspect_copper':return {'ok':True,'non_pour_source_sha256':'b'*64,
                'pour_outline_count':0,'inspected_pour_count':0,'pours':[],'copper_layer_count':2}
            raise AssertionError(action)
        self.service.invoke=Mock(side_effect=invoke)
        self.client.invoke_script.return_value={'status':'observed','value':{
            'ok':True,'status':'completed','write_committed':False,'copper_layer_count':4}}
        self.client.invoke_script.side_effect=None

        result=self.service.set_four_copper_layers(copy_id,pcb_uuid)

        self.assertEqual(result['status'],'completed')
        self.service._inspect_native_copy_project_tree.assert_called_once_with(record)
        self.client.invoke_script.assert_called_once()
        self.assertEqual(self.client.invoke_script.call_args.args[0],'set_test_board_copper_layers')

    def _saved_layout_reopen_fixture(self,copy_id='a'*32):
        project_uuid='b'*64;pcb_uuid='c'*16;schematic_uuid='d'*16
        copy_dir=self.service.base/'copies'/copy_id;copy_dir.mkdir(parents=True)
        native_path=copy_dir/'native.eprj3';native_path.write_text('{}',encoding='utf-8')
        record={'copy_id':copy_id,'workspace_kind':'native_copy','project_uuid':project_uuid,
            'session_id':'source-session','path':str(native_path),'layout_mode':'schematic-derived',
            'layout_board_name':'Layout','layout_pcb_uuid':pcb_uuid,'layout_schematic_uuid':schematic_uuid,
            'source_board_name':'Source','source_pcb_uuid':'e'*16,'source_schematic_uuid':'f'*16,
            'g0_source_import_validation':'pass','schematic_linked_devices':True}
        self.service.write(self.service.base/'copies'/f'{copy_id}.json',record)
        self.service.bound=Mock()
        self.service._inspect_native_copy_project_tree=Mock(return_value={
            'project_uuid':project_uuid,'tree_sha256':'1'*64,
            'boards':[{'name':'Source','pcb':{'uuid':'e'*16},'schematic':{'uuid':'f'*16}},
                {'name':'Layout','pcb':{'uuid':pcb_uuid},'schematic':{'uuid':schematic_uuid}}]})
        session_rows={
            'source':[{'sessionId':'source-session','status':'alive','origin':'cli','headless':True,
                'path':str(native_path)}],
            'verify':[{'sessionId':'verify-session','status':'alive','origin':'cli','headless':True,
                'path':str(native_path)}],
        }
        options={'opened_session_id':'verify-session','final_inventory_status':'ok'}
        cli_calls=[]
        def cli(args,_operation,**_kwargs):
            cli_calls.append(args)
            if args==['session','list']:
                rows=session_rows['source'] if len([call for call in cli_calls if call==['session','list']])==1 else session_rows['verify']
                status='ok' if rows is session_rows['source'] else options['final_inventory_status']
                return {'status':status,'value':rows}
            if args[:2]==['session','close']:
                return {'status':'ok','value':{'status':'closed'}}
            if args[:1]==['open']:
                return {'status':'ok','value':{'sessionId':options['opened_session_id']}}
            raise AssertionError(args)
        self.client._run_cli.side_effect=cli
        layers=[{'id':1,'type':'SIGNAL','layerStatus':1},{'id':2,'type':'SIGNAL','layerStatus':1},
            {'id':15,'type':'SIGNAL','layerStatus':1},{'id':16,'type':'SIGNAL','layerStatus':1}]
        validation={'ok':True,'status':'reopen_verified','comparison_status':'pass',
            'project_uuid':project_uuid,'pcb_uuid':pcb_uuid,'schematic_uuid':schematic_uuid,
            'counts':{'expected_components':34,'live_pcb_components':34,'live_physical_pads':219,
                'schematic_pin_entries':202,'explicit_no_connect_pins':1},
            'edit_capability':{'document_save_after_reopen':True},
            'enabled_signal_layer_ids':[1,2,15,16],'expected_enabled_signal_layer_ids_matched':True}
        def invoke(action,session,args,**_kwargs):
            if action=='open_project_pcb':
                return {'status':'observed','business_status':'observed','evidence':{'script_sha256':'2'*64},
                    'value':{'ok':True,'project_uuid':project_uuid,'pcb_uuid':pcb_uuid,'board_name':'Layout'}}
            if action=='verify_imported_board':
                return {'status':'reopen_verified','business_status':'ok','evidence':{'script_sha256':'3'*64},
                    'value':dict(validation)}
            if action=='drawing_state':
                return {'status':'observed','business_status':'observed','evidence':{'script_sha256':'4'*64},
                    'value':{'ok':True,'semantic_source_sha256':'5'*64,'layers':layers,
                        'components':[{} for _ in range(34)],'visual_geometry':{'track_count':0,'via_count':0,
                            'pour_outline_count':0},'outline_primitive_ids':[]}}
            if action=='open_project_by_uuid':
                return {'status':'observed','business_status':'observed','evidence':{'script_sha256':'6'*64},
                    'value':{'ok':True,'project_uuid':project_uuid,'already_open':False}}
            raise AssertionError(action)
        self.client.invoke_script.side_effect=invoke
        return {'copy_id':copy_id,'record':record,'native_path':native_path,'session_rows':session_rows,
            'options':options,'cli_calls':cli_calls}

    def test_saved_layout_reopen_verification_checks_layers_and_instance_connectivity(self):
        fixture=self._saved_layout_reopen_fixture()
        copy_id=fixture['copy_id'];cli_calls=fixture['cli_calls']
        result=self.service.verify_saved_layout_copy_fresh(copy_id,[1,2,15,16])

        self.assertEqual(result['status'],'independent_layout_reopen_verified')
        self.assertEqual(result['strict_device_library_status'],'not_resolved_by_instance_reopen_verifier')
        self.assertEqual(result['independent_reopen_enabled_signal_layer_ids'],[1,2,15,16])
        self.assertEqual(result['physical_pad_count'],219)
        self.assertEqual(len([call for call in cli_calls if call==['session','list']]),2)
        self.assertIn(['session','close','--session','source-session','--destroy','true'],cli_calls)
        self.assertIn(['open','--headless'],cli_calls)
        updated=json.loads((self.service.base/'copies'/f'{copy_id}.json').read_text())
        self.assertEqual(updated['session_id'],'verify-session')
        self.assertFalse(updated['layout_ready_for_placement'])

    def test_saved_layout_reopen_rejects_reused_session(self):
        fixture=self._saved_layout_reopen_fixture()
        fixture['options']['opened_session_id']='source-session'

        with self.assertRaisesRegex(DrawingError,'reused the pre-save EDA session'):
            self.service.verify_saved_layout_copy_fresh(fixture['copy_id'],[1,2,15,16])

        verifies=[call for call in self.client.invoke_script.call_args_list if call.args[0]=='verify_imported_board']
        self.assertEqual(len(verifies),1)
        self.assertEqual(len([call for call in fixture['cli_calls'] if call[:1]==['open']]),1)
        receipts=list((self.service.base/'layouts').glob('*.layout-reopen.result.json'))
        self.assertEqual(len(receipts),1)
        receipt=json.loads(receipts[0].read_text())
        self.assertEqual(receipt['status'],'layout_reopen_verification_failed')
        self.assertTrue(receipt['old_session_closed'])
        self.assertEqual(receipt['verification_session_id'],'source-session')
        self.assertEqual(json.loads((self.service.base/'copies'/f"{fixture['copy_id']}.json").read_text()),
            fixture['record'])

    def test_saved_layout_reopen_rejects_final_session_drift_and_refuses_replay(self):
        cases=('different_path','duplicate_path','old_still_alive','user_owned','unconfirmed_inventory')
        for index,case in enumerate(cases,start=1):
            with self.subTest(case=case):
                fixture=self._saved_layout_reopen_fixture(f'{index:032x}')
                row=fixture['session_rows']['verify'][0]
                if case=='different_path':
                    row['path']=str(fixture['native_path'].with_name('different.eprj3'))
                elif case=='duplicate_path':
                    fixture['session_rows']['verify'].append({**row,'sessionId':'other-session'})
                elif case=='old_still_alive':
                    fixture['session_rows']['verify'].append({**row,'sessionId':'source-session',
                        'path':str(fixture['native_path'].with_name('different.eprj3'))})
                elif case=='user_owned':
                    row['origin']='user';row['headless']=False
                else:
                    fixture['options']['final_inventory_status']='unsupported'

                with self.assertRaisesRegex(DrawingError,'session.*(after readback|confirmed after readback)'):
                    self.service.verify_saved_layout_copy_fresh(fixture['copy_id'],[1,2,15,16])

                registration=self.service.base/'copies'/f"{fixture['copy_id']}.json"
                self.assertEqual(json.loads(registration.read_text()),fixture['record'])
                count=len(fixture['cli_calls'])
                with self.assertRaisesRegex(DrawingError,'uncertain or non-retryable'):
                    self.service.verify_saved_layout_copy_fresh(fixture['copy_id'],[1,2,15,16])
                self.assertEqual(len(fixture['cli_calls']),count)
                receipts=[json.loads(path.read_text()) for path in
                    (self.service.base/'layouts').glob('*.layout-reopen.result.json')]
                receipt=next(item for item in receipts if item['copy_id']==fixture['copy_id'])
                self.assertEqual(receipt['status'],'layout_reopen_verification_failed')
                self.assertFalse(receipt['retry_allowed'])

    def test_saved_layout_reconciliation_adds_current_readback_without_replaying_import(self):
        copy_id='9'*32;project_uuid='8'*64;pcb_uuid='7'*16;schematic_uuid='6'*16
        copy_dir=self.service.base/'copies'/copy_id;copy_dir.mkdir(parents=True)
        native_path=copy_dir/'native.eprj3';native_path.write_text('{}',encoding='utf-8')
        pcb_path=copy_dir/'pcb'/'PCB2.epcb2';pcb_path.parent.mkdir();pcb_path.write_bytes(b'saved-four-layer-pcb')
        record={'copy_id':copy_id,'workspace_kind':'native_copy','project_uuid':project_uuid,
            'session_id':'old-session','path':str(native_path),'layout_mode':'schematic-derived',
            'layout_board_name':'Layout','layout_pcb_uuid':pcb_uuid,'layout_schematic_uuid':schematic_uuid,
            'source_board_name':'Source','source_pcb_uuid':'5'*16,'source_schematic_uuid':'4'*16,
            'g0_source_import_validation':'pass','schematic_linked_devices':True}
        self.service.write(self.service.base/'copies'/f'{copy_id}.json',record)
        verification_id='3'*32
        comparison={'status':'reopen_verified','comparison_status':'pass','project_uuid':project_uuid,
            'pcb_uuid':pcb_uuid,'schematic_uuid':schematic_uuid,
            'counts':{'expected_components':34,'live_pcb_components':34,'live_physical_pads':219,
                'schematic_pin_entries':202,'explicit_no_connect_pins':1},
            'enabled_signal_layer_ids':[1,2,15,16],'expected_enabled_signal_layer_ids_matched':True,
            'edit_capability':{'document_save_after_reopen':True},
            'empty_layout_geometry':{'tracks':0,'vias':0,'outlines':0}}
        prior={'verification_id':verification_id,'copy_id':copy_id,'status':'layout_reopen_verification_failed',
            'reason':'Independent native layout layer/source readback differs from the saved checkpoint.',
            'old_session_closed':True,'old_session_id':'old-session','verification_session_id':'verify-session',
            'expected_enabled_signal_layer_ids':[1,2,15,16],'same_session_semantic_source_sha256':'1'*64,
            'action_evidence':[
                {'action':'verify_imported_board','session_id':'old-session','transport_status':'reopen_verified',
                    'action_script_sha256':'2'*64,'value':comparison},
                {'action':'verify_imported_board','session_id':'verify-session','transport_status':'reopen_verified',
                    'action_script_sha256':'3'*64,'value':comparison},
            ]}
        layouts=self.service.base/'layouts';layouts.mkdir(parents=True)
        prior_path=layouts/f'{verification_id}.layout-reopen.result.json';prior_path.write_text(json.dumps(prior))
        page={'uuid':'a'*16,'name':'Page'}
        project_tree={'ok':True,'read_only':True,'project':{'uuid':project_uuid},
            'boards':[{'name':'Source','project_uuid':project_uuid,'pcb':{'uuid':'5'*16},
                'schematic':{'uuid':'4'*16,'pages':[page]}},
                {'name':'Layout','project_uuid':project_uuid,'pcb':{'uuid':pcb_uuid},
                    'schematic':{'uuid':schematic_uuid,'pages':[page]}}]}
        layer_rows=[{'id':1,'type':'SIGNAL','layerStatus':1},{'id':2,'type':'SIGNAL','layerStatus':1},
            {'id':15,'type':'SIGNAL','layerStatus':1},{'id':16,'type':'SIGNAL','layerStatus':1}]
        state={'ok':True,'project_uuid':project_uuid,'pcb_uuid':pcb_uuid,'board_name':'Layout',
            'semantic_source_sha256':'9'*64,'layers':layer_rows,
            'components':[{'pads':[{} for _ in range(219)]},*({'pads':[]} for _ in range(33))],
            'visual_geometry':{'track_count':0,'via_count':0,'pour_outline_count':0},
            'outline_primitive_ids':[]}
        self.client._run_cli.return_value={'status':'ok','value':[
            {'sessionId':'old-session','status':'closed','origin':'cli','headless':True},
            {'sessionId':'verify-session','status':'alive','origin':'cli','headless':True}]}
        self.client._run_cli.side_effect=None
        def invoke(action,*_args,**_kwargs):
            if action=='inspect_project':return {'status':'observed','value':project_tree,
                'evidence':{'script_sha256':'4'*64}}
            if action=='open_project_pcb':return {'status':'observed','value':{
                'ok':True,'project_uuid':project_uuid,'pcb_uuid':pcb_uuid,'board_name':'Layout'},
                'evidence':{'script_sha256':'5'*64}}
            if action=='drawing_state':return {'status':'observed','value':state,
                'evidence':{'script_sha256':'6'*64}}
            raise AssertionError(action)
        self.client.invoke_script.side_effect=invoke

        result=self.service.reconcile_saved_layout_copy_fresh(copy_id,verification_id)

        self.assertEqual(result['status'],'independent_instance_and_layer_reopen_verified')
        self.assertEqual(result['comparison_status'],'pass')
        self.assertEqual(result['enabled_signal_layer_ids'],[1,2,15,16])
        self.assertFalse(result['semantic_source_hash_stable'])
        self.assertEqual(result['generic_device_pin_to_pad_mapping_status'],'unknown')
        self.assertEqual([call.args[0] for call in self.client.invoke_script.call_args_list],
            ['inspect_project','open_project_pcb','drawing_state'])
        receipt_path=self.service.base/result['reconciliation_path'].removeprefix('local/drawing/')
        self.assertTrue(receipt_path.is_file())
        updated=json.loads((self.service.base/'copies'/f'{copy_id}.json').read_text())
        self.assertEqual(updated['session_id'],'verify-session')
        self.assertFalse(updated['layout_ready_for_placement'])

    def test_path_escape_is_rejected(self):
        for p in ('../other.eprj2','C:\\other.eprj2','raw/../../other.eprj2'):
            with self.assertRaises(DrawingError):self.service.copy_project(p)
        self.client._run_cli.assert_not_called()

    def test_plan_amendment_rejected(self):
        plan=self.prepare();p=self.root/'local/drawing/plans'/f"{plan['plan_id']}.json"
        d=json.loads(p.read_text());d['operations'][0]['x']=201;p.write_text(json.dumps(d))
        with self.assertRaises(DrawingError):self.service.apply(plan['plan_id'])

    def test_closed_or_foreign_session_cannot_write(self):
        plan=self.prepare();self.client._run_cli.return_value={'status':'ok','value':[]};self.client._run_cli.side_effect=None
        with self.assertRaises(DrawingError):self.service.apply(plan['plan_id'])

    def test_crash_attempt_is_never_replayed(self):
        plan=self.prepare();self.client.invoke_script.side_effect=TimeoutError('fixture')
        with self.assertRaisesRegex(DrawingError,'saved receipt'):self.service.apply(plan['plan_id'])
        receipt=json.loads((self.root/'local/drawing/plans'/f"{plan['plan_id']}.result.json").read_text())
        self.assertEqual(receipt['status'],'recovery_required')
        self.assertEqual(receipt['error_type'],'TimeoutError')
        count=self.client.invoke_script.call_count
        self.assertEqual(self.service.apply(plan['plan_id']),receipt)
        self.assertEqual(self.client.invoke_script.call_count,count)

    def test_constraints_require_real_inputs_and_reject_invalid_geometry(self):
        cases=[([{**MOVE,'x':True}],LIMITS),([{**LINE,'net':'imaginary'}],LIMITS),([{**LINE,'width':1}],LIMITS),
               ([{**VIA,'diameter':14}],LIMITS),([{**MOVE,'x':1001}],LIMITS),([MOVE,MOVE],LIMITS),([MOVE],{**LIMITS,'source':''}),
               ([{**LINE,'x2':float('inf')}],LIMITS),([{**MOVE,'layer':2}],LIMITS)]
        for ops,limits in cases:
            with self.subTest(ops=ops),self.assertRaises((DrawingError,ValueError)):
                validate_operations(ops,limits,snapshot())

    def test_fresh_layout_geometry_accepts_rotation_and_closed_outline(self):
        operations=[{'kind':'place','component_id':'c1','x':200,'y':300,'rotation':90},
                    {'kind':'outline','points':[[100,100],[500,100],[500,700],[100,700],[100,100]],'width':2}]
        self.assertEqual(validate_operations(operations,LIMITS,snapshot()),operations)

    def test_outline_replacement_requires_the_exact_existing_primitive(self):
        operation={'kind':'replace_outline','primitive_id':'outline-1',
                   'points':[[100,100],[500,100],[500,700],[100,700],[100,100]],'width':2}
        baseline=snapshot();baseline['outline_primitive_ids']=['outline-1']
        self.assertEqual(validate_operations([operation],LIMITS,baseline),[operation])
        baseline['outline_primitive_ids']=['outline-2']
        with self.assertRaises(DrawingError):validate_operations([operation],LIMITS,baseline)

    def test_visual_only_footprint_instance_requires_exact_library_and_pad_identity(self):
        footprint={'kind':'footprint','library_uuid':'a'*32,'footprint_uuid':'b'*16,'designator':'U1','x':200,'y':300,
                   'rotation':90,'expected_pad_numbers':['1','2','2'],'visual_only':True}
        self.assertEqual(validate_operations([footprint],LIMITS,snapshot()),[footprint])
        for invalid in ({**footprint,'visual_only':False},{**footprint,'designator':'../../R1'},
                        {**footprint,'expected_pad_numbers':[],'footprint_uuid':'broken'}):
            with self.subTest(invalid=invalid),self.assertRaises(DrawingError):validate_operations([invalid],LIMITS,snapshot())

    def test_fresh_layout_geometry_rejects_existing_outline_and_self_intersection(self):
        crossing={'kind':'outline','points':[[100,100],[500,700],[100,700],[500,100],[100,100]],'width':2}
        with self.assertRaises(DrawingError):validate_operations([crossing],LIMITS,snapshot())
        existing=snapshot();existing['outline_primitive_ids']=['outline-1']
        with self.assertRaises(DrawingError):validate_operations([{'kind':'outline','points':[[100,100],[500,100],[500,700],[100,700],[100,100]],'width':2}],LIMITS,existing)

    def test_layer_placement_requires_an_enabled_outer_copper_layer(self):
        current=snapshot();current['layers'].append({'id':2,'type':'SIGNAL','layerStatus':1,'locked':False})
        operation={'kind':'place_on_layer','component_id':'c1','x':200,'y':300,'rotation':90,'layer':2}
        with self.assertRaisesRegex(DrawingError,'source-bound physical Pad coordinates'):
            validate_operations([operation],LIMITS,current)
        with self.assertRaisesRegex(DrawingError,'top or bottom'):
            validate_operations([{**operation,'layer':15}],LIMITS,current)

    def test_native_export_checks_bytes_and_zip_crc(self):
        plan=self.prepare();self.service.apply(plan['plan_id'])
        def exporter(action,sid,args,**_):
            self.assertEqual(action,'export_drawing_copy')
            with zipfile.ZipFile(args['artifact_path'],'w',zipfile.ZIP_DEFLATED) as z:
                z.writestr('fixture.epru','fixture-native-project-stream')
            raw=Path(args['artifact_path']).read_bytes()
            return {'value':{'ok':True,'archive_sha256':digest(raw),'bytes':len(raw)}}
        self.client.invoke_script.side_effect=exporter
        r=self.service.export(plan['plan_id'])
        self.assertEqual(r['status'],'exported');self.assertTrue(r['zip_crc_verified']);self.assertFalse(r['native_reopen_verified'])
        self.assertTrue((self.root/r['path']).is_file())

    def test_native_export_rejects_wrong_disk_digest(self):
        plan=self.prepare();self.service.apply(plan['plan_id'])
        def exporter(action,sid,args,**_):
            Path(args['artifact_path']).write_bytes(b'not an archive')
            return {'value':{'ok':True,'archive_sha256':'0'*64,'bytes':14}}
        self.client.invoke_script.side_effect=exporter
        with self.assertRaises(DrawingError):self.service.export(plan['plan_id'])

    def test_manufacturing_export_runs_fresh_drc_and_reuses_verified_files(self):
        plan=self.prepare();record=self.service._copy_record(plan['copy_id']);calls=[]
        def invoke(action,sid,args,**_):
            calls.append((action,args))
            if action=='drawing_state':value=manufacturing_state()
            elif action=='inspect_copper':value=manufacturing_copper_state()
            elif action=='inspect_drc':value={'ok':True,'fresh_result':True,'native_check_passed':True,
                'state':'passed','total_count':0,'failed_items':0,'checked_at':12345}
            elif action=='inspect_ratlines':value={'ok':True,'routing_complete':True,'unrouted_total':0}
            elif action=='export_manufacturing':
                paths=write_manufacturing_fixtures(Path(args['artifact_directory']))
                value=manufacturing_export_receipt(args,paths)
            else:value={'ok':True,'status':'observed'}
            return {'status':'observed','value':value}
        self.client.invoke_script.side_effect=invoke
        first=self.service.export_manufacturing(plan['copy_id'],'pcb')
        self.assertEqual(first['status'],'manufacturing_files_exported')
        self.assertTrue(first['file_validation']['gerber']['zip_crc_verified'])
        self.assertFalse(first['manufacturing_acceptance'])
        self.assertTrue(any(action=='inspect_drc' and args['run'] is True for action,args in calls))
        export_count=sum(action=='export_manufacturing' for action,_ in calls)
        second=self.service.export_manufacturing(plan['copy_id'],'pcb')
        self.assertEqual(second,first)
        self.assertEqual(sum(action=='export_manufacturing' for action,_ in calls),export_count)

    def test_manufacturing_export_accepts_derived_fill_serialization_change_with_stable_design_readback(self):
        plan=self.prepare();calls=[];updated_source=digest(b'fixture semantic PCB after derived fill refresh')
        def invoke(action,sid,args,**_):
            calls.append(action)
            if action=='drawing_state':
                value=manufacturing_state()
                if calls.count('drawing_state')>2:value['semantic_source_sha256']=updated_source
            elif action=='inspect_copper':value=manufacturing_copper_state()
            elif action=='inspect_drc':value={'ok':True,'fresh_result':True,'native_check_passed':True,
                'state':'passed','total_count':0,'failed_items':0,'checked_at':12345}
            elif action=='inspect_ratlines':value={'ok':True,'routing_complete':True,'unrouted_total':0}
            elif action=='export_manufacturing':
                paths=write_manufacturing_fixtures(Path(args['artifact_directory']))
                value=manufacturing_export_receipt(args,paths,updated_source)
            else:value={'ok':True,'status':'observed'}
            return {'status':'observed','value':value}
        self.client.invoke_script.side_effect=invoke

        result=self.service.export_manufacturing(plan['copy_id'],'pcb')

        self.assertTrue(result['derived_pour_cache_changed'])
        self.assertEqual(result['semantic_source_sha256_before_export'],snapshot()['semantic_source_sha256'])
        self.assertEqual(result['semantic_source_sha256_after_export'],updated_source)
        self.assertEqual(result['non_pour_source_sha256_before_export'],result['non_pour_source_sha256_after_export'])
        self.assertEqual(result['copper_readback_before_export'],result['copper_readback_after_export'])

    def test_manufacturing_export_blocks_without_fresh_zero_violation_drc(self):
        plan=self.prepare();calls=[]
        def invoke(action,sid,args,**_):
            calls.append(action)
            if action=='drawing_state':value=manufacturing_state()
            elif action=='inspect_drc':value={'ok':True,'fresh_result':False,'native_check_passed':False,
                'state':'notChecked','total_count':0,'failed_items':0,'checked_at':None}
            elif action=='inspect_ratlines':value={'ok':True,'routing_complete':True,'unrouted_total':0}
            else:value={'ok':True}
            return {'status':'observed','value':value}
        self.client.invoke_script.side_effect=invoke
        result=self.service.export_manufacturing(plan['copy_id'],'pcb')
        self.assertEqual(result['status'],'blocked')
        self.assertFalse(result['manufacturing_files_exported'])
        self.assertNotIn('export_manufacturing',calls)

    def test_manufacturing_export_retries_only_recorded_failure_without_any_outputs(self):
        plan=self.prepare();calls=[];states=[snapshot(),manufacturing_state()]
        def invoke(action,sid,args,**_):
            calls.append(action)
            if action=='drawing_state':value=states[min(sum(x=='drawing_state' for x in calls)-1,len(states)-1)]
            elif action=='inspect_copper':value=manufacturing_copper_state()
            elif action=='inspect_drc':value={'ok':True,'fresh_result':True,'native_check_passed':True,
                'state':'passed','total_count':0,'failed_items':0,'checked_at':12345}
            elif action=='inspect_ratlines':value={'ok':True,'routing_complete':True,'unrouted_total':0}
            elif action=='export_manufacturing':
                paths=write_manufacturing_fixtures(Path(args['artifact_directory']))
                value=manufacturing_export_receipt(args,paths)
            else:value={'ok':True}
            return {'status':'observed','value':value}
        self.client.invoke_script.side_effect=invoke
        root=self.root/'local/drawing/exports';root.mkdir(parents=True,exist_ok=True)
        directory=root/('pcb-'+plan['copy_id']+'-'+snapshot()['semantic_source_sha256'][:16]+'-'+'a'*16)
        directory.mkdir()
        for name,data in {'attempt.json':{'status':'started'},'preflight.json':{},
                          'result.json':{'status':'recovery_required','files_present':['attempt.json','preflight.json','result.json']}}.items():
            (directory/name).write_text(json.dumps(data),encoding='utf-8')
        result=self.service.export_manufacturing(plan['copy_id'],'pcb')
        self.assertEqual(result['status'],'manufacturing_files_exported')
        self.assertEqual(sum(action=='export_manufacturing' for action in calls),1)

    def test_manufacturing_export_recovers_saved_files_after_validator_rejects_old_coordinate_format(self):
        plan=self.prepare();copy_id=plan['copy_id'];source=snapshot()
        export_root=self.root/'local/drawing/exports';export_root.mkdir(parents=True,exist_ok=True)
        directory=export_root/f"pcb-{copy_id}-{source['semantic_source_sha256'][:16]}-{'a'*16}"
        paths=write_manufacturing_fixtures(directory)
        preflight={'copy_id':copy_id,'pcb_uuid':'pcb','project_uuid':'project',
            'source_sha256':source['semantic_source_sha256'],
            'non_pour_source_sha256':source['non_pour_semantic_source_sha256'],
            'enabled_copper_layers':4,'unrouted_ratlines':0,
            'drc':{'fresh_result':True,'native_check_passed':True,'failed_items':0},
            'raw_source_sha256_before_drc':source['source_sha256'],
            'copper_readback_before_export':copper_readback_signature(manufacturing_copper_state())}
        (directory/'preflight.json').write_text(json.dumps(preflight),encoding='utf-8')
        (directory/'attempt.json').write_text(json.dumps({'status':'started','copy_id':copy_id,'pcb_uuid':'pcb',
            'source_sha256':source['semantic_source_sha256']}),encoding='utf-8')
        (directory/'result.json').write_text(json.dumps({'status':'recovery_required','copy_id':copy_id,
            'pcb_uuid':'pcb','source_sha256':source['semantic_source_sha256'],
            'files_present':['attempt.json','preflight.json',*sorted(path.name for path in paths.values())],
            'reason':'The prior validator rejected a unit-suffixed coordinate.'}),encoding='utf-8')
        calls=[]
        def invoke(action,sid,args,**_):
            calls.append(action)
            if action=='drawing_state':value=manufacturing_state()
            elif action=='inspect_copper':value=manufacturing_copper_state()
            elif action=='inspect_drc':value={'ok':True,'fresh_result':True,'native_check_passed':True,
                'state':'passed','total_count':0,'failed_items':0,'checked_at':12345}
            elif action=='inspect_ratlines':value={'ok':True,'routing_complete':True,'unrouted_total':0}
            elif action=='open_project_pcb':value={'ok':True,'project_uuid':'project'}
            else:value={'ok':False,'reason':'recovery must not re-export'}
            return {'status':'observed','value':value}
        self.client.invoke_script.side_effect=invoke

        result=self.service.export_manufacturing(copy_id,'pcb')

        self.assertTrue(result['recovered_from_existing_artifacts'])
        self.assertEqual(result['file_validation']['pick_and_place']['coordinate_units'],'mm')
        self.assertNotIn('export_manufacturing',calls)
        self.assertTrue((directory/'manifest.json').is_file())

    def test_manufacturing_export_refuses_retry_when_prior_output_might_exist(self):
        plan=self.prepare();calls=[]
        def invoke(action,sid,args,**_):
            calls.append(action)
            if action=='drawing_state':value=manufacturing_state()
            elif action=='inspect_copper':value=manufacturing_copper_state()
            elif action=='inspect_drc':value={'ok':True,'fresh_result':True,'native_check_passed':True,
                'state':'passed','total_count':0,'failed_items':0,'checked_at':12345}
            elif action=='inspect_ratlines':value={'ok':True,'routing_complete':True,'unrouted_total':0}
            else:value={'ok':False,'reason':'must not be called'}
            return {'status':'observed','value':value}
        self.client.invoke_script.side_effect=invoke
        root=self.root/'local/drawing/exports';root.mkdir(parents=True,exist_ok=True)
        directory=root/('pcb-'+plan['copy_id']+'-'+snapshot()['semantic_source_sha256'][:16]+'-'+'a'*16)
        directory.mkdir()
        for name,data in {'attempt.json':{'status':'started'},'preflight.json':{},
                          'result.json':{'status':'recovery_required','files_present':['attempt.json','preflight.json','result.json','Gerber.zip']},
                          'Gerber.zip':b'partial'}.items():
            path=directory/name
            if isinstance(data,bytes):path.write_bytes(data)
            else:path.write_text(json.dumps(data),encoding='utf-8')
        with self.assertRaises(DrawingError):self.service.export_manufacturing(plan['copy_id'],'pcb')
        self.assertNotIn('export_manufacturing',calls)

    def test_database_journal_prevents_inconsistent_copy(self):
        (self.root/'board.eprj2').write_bytes(b'db');(self.root/'board.eprj2-wal').write_bytes(b'active')
        with self.assertRaises(DrawingError):self.service.copy_project('board.eprj2')
        self.client._run_cli.assert_not_called()

    def test_transport_requires_explicit_drawing_mode_and_fixed_common_source(self):
        action_dir=Path(__file__).resolve().parents[1]/'tools/eda_actions'
        readonly=EdaClient(action_dir=action_dir)
        with self.assertRaises(EdaClientError):readonly._action_script('drawing_state',{'pcb_uuid':'p','expected_project_uuid':'j'})
        writer=EdaClient(action_dir=action_dir,allow_drawing=True)
        code,args,sha=writer._action_script('drawing_state',{'pcb_uuid':'p','expected_project_uuid':'j'})
        self.assertIn('const capture = async',code);self.assertIn('await capture()',code);self.assertEqual(len(sha),64)
        open_code,_,_=writer._action_script('open_project_pcb',{'pcb_uuid':'p','expected_project_uuid':'j'})
        self.assertIn('const a=__CLI__.args',open_code)
        self.assertNotIn('const capture = async',open_code)
        with self.assertRaises(EdaClientError):writer.invoke_script('drawing_state','s',args,backend='bridge')

    def test_drawing_parameters_cannot_supply_raw_code(self):
        writer=EdaClient(action_dir=Path(__file__).resolve().parents[1]/'tools/eda_actions',allow_drawing=True)
        with self.assertRaises(EdaClientError):writer._action_script('apply_drawing_batch',{'code':'write-anything'})

    def test_native_route_preview_start_poll_cancel_and_export(self):
        p=self.root/'raw'/'source.eprj2';p.parent.mkdir(exist_ok=True);p.write_bytes(b'fixture-native-file')
        copied=self.service.copy_project('raw/source.eprj2')
        plan=self.service.preview_routing(copied['copy_id'],'pcb',['GND'],[15])
        self.assertEqual(plan['status'],'previewed')
        def invoke(action,_sid,args,**_):
            if action=='focus_working_copy':value={'ok':True,'project_uuid':'project'}
            elif action=='drawing_state':value=snapshot()
            elif action=='start_auto_route':value={'ok':True,'status':'started','job_id':'job'}
            elif action=='auto_route_status':value={'ok':True,'status':'observed','job_id':'job','state':'running','progress_percent':5,'partial':False}
            else:value={'ok':True,'status':'observed','cancel_requested':True}
            return {'status':'observed','value':value}
        self.client.invoke_script.side_effect=invoke
        started=self.service.start_routing(plan['route_plan_id']);self.assertEqual(started['status'],'started')
        polled=self.service.route_status(plan['route_plan_id']);self.assertEqual(polled['state'],'running')
        canceled=self.service.cancel_routing(plan['route_plan_id']);self.assertEqual(canceled['status'],'cancel_requested')

    def test_native_route_start_unknown_outcome_is_never_replayed(self):
        p=self.root/'native.eprj2';p.write_bytes(b'fixture');copy=self.service.copy_project('native.eprj2')
        plan=self.service.preview_routing(copy['copy_id'],'pcb',['GND'],[15])
        self.client.invoke_script.side_effect=lambda action,*args,**kwargs: {'status':'unavailable','value':None} if action=='start_auto_route' else ({'status':'observed','value':{'ok':True,'project_uuid':'project'}} if action=='focus_working_copy' else {'status':'observed','value':snapshot()})
        result=self.service.start_routing(plan['route_plan_id']);self.assertEqual(result['status'],'recovery_required')
        calls=self.client.invoke_script.call_count
        self.assertEqual(self.service.start_routing(plan['route_plan_id'])['status'],'recovery_required')
        self.assertEqual(self.client.invoke_script.call_count,calls)

    def test_route_preview_rejects_old_eda_before_saving_a_plan(self):
        p=self.root/'old.eprj2';p.write_bytes(b'fixture');copy=self.service.copy_project('old.eprj2')
        self.client.invoke_script.side_effect=lambda action,*args,**kwargs: {'status':'observed','value':{'ok':True,'capabilities':{}}} if action=='inspect_environment' else {'status':'observed','value':{'ok':True,'project_uuid':'project'}}
        with self.assertRaises(DrawingError):self.service.preview_routing(copy['copy_id'],'pcb',['GND'],[15])
        self.assertEqual(list((self.root/'local/drawing/routes').glob('*.json')),[])

    def test_route_export_requires_completed_nonpartial_job(self):
        p=self.root/'native.eprj2';p.write_bytes(b'fixture');copy=self.service.copy_project('native.eprj2')
        plan=self.service.preview_routing(copy['copy_id'],'pcb',['GND'],[15])
        route_dir=self.root/'local/drawing/routes';job=route_dir/f"{plan['route_plan_id']}.job.json"
        job.write_text(json.dumps({'state':'running','job_id':'job'}))
        with self.assertRaises(DrawingError):self.service.export_route(plan['route_plan_id'])
        job.write_text(json.dumps({'state':'completed','partial':True,'job_id':'job','source_sha256':digest(b'after')}))
        with self.assertRaises(DrawingError):self.service.export_route(plan['route_plan_id'])

    def test_route_export_retains_unrouted_count_as_nonpassing_evidence(self):
        p=self.root/'native.eprj2';p.write_bytes(b'fixture');copy=self.service.copy_project('native.eprj2')
        plan=self.service.preview_routing(copy['copy_id'],'pcb',['GND'],[15])
        job_file=self.root/'local/drawing/routes'/f"{plan['route_plan_id']}.job.json"
        job_file.write_text(json.dumps({'state':'completed','partial':False,'job_id':'job','source_sha256':digest(b'after'),
                                        'unrouted_ratlines':{'total':3,'pages':1}}))
        def exporter(action,sid,args,**_):
            self.assertEqual(action,'export_drawing_copy')
            with zipfile.ZipFile(args['artifact_path'],'w') as z:z.writestr('fixture.epru','project')
            raw=Path(args['artifact_path']).read_bytes()
            return {'value':{'ok':True,'archive_sha256':digest(raw),'bytes':len(raw)}}
        self.client.invoke_script.side_effect=exporter
        result=self.service.export_route(plan['route_plan_id'])
        self.assertEqual(result['unrouted_ratlines']['total'],3)
        self.assertFalse(result['native_reopen_verified'])

    def test_gui_test_copy_is_registered_and_uses_only_exact_created_identity(self):
        self.client.list_sessions.return_value={'status':'ok','sessions':[{'session_id':'gui-session','backend':'cli','origin':'cli','headless':False,'status':'alive'}]}
        source_id='1'*32;copy_id='2'*32
        self.client.invoke_script.side_effect=None
        self.client.invoke_script.return_value={'status':'observed','value':{'ok':True,'status':'observed','project_uuid':'3'*32,
            'source_pcb_uuid':source_id,'copy_pcb_uuid':copy_id,'copy_pcb_name':'PCB copy',
            'source_board_name':'source board','source_schematic_uuid':'4'*32,'copy_board_name':'source board copy','copy_schematic_uuid':'5'*32}}
        result=self.service.create_gui_pcb_copy('gui-session','3'*32,source_id)
        record=self.service._copy_record(result['copy_id'])
        self.assertEqual(result['status'],'test_copy_created')
        self.assertEqual(record['workspace_kind'],'gui_test_copy')
        self.assertEqual(record['session_origin'],'cli');self.assertFalse(record['session_headless'])
        self.assertNotEqual(record['pcb_uuid'],record['source_pcb_uuid'])
        self.assertEqual(self.client.invoke_script.call_args.args[0],'create_gui_pcb_copy')

    def test_gui_test_copy_requires_exact_live_non_headless_session(self):
        self.client.list_sessions.return_value={'status':'ok','sessions':[{'session_id':'headless-session','backend':'cli',
            'origin':'cli','headless':True,'status':'alive'}]}
        with self.assertRaisesRegex(DrawingError,'non-headless'):
            self.service.create_gui_pcb_copy('headless-session','3'*32,'1'*32)
        self.client.invoke_script.assert_not_called()

    def test_schematic_only_copy_creates_one_empty_pcb_and_registers_exact_source_identity(self):
        cid='a'*32;project_uuid='b'*64;schematic_uuid='c'*16;page_uuid='d'*16;pcb_uuid='e'*16
        copy_dir=self.service.base/'copies'/cid;copy_dir.mkdir(parents=True)
        native_path=copy_dir/'RPI-RP2040-MINIMAL_R3-S1.eprj3';native_path.write_text('{}',encoding='utf-8')
        self.opened=str(native_path)
        record={'copy_id':cid,'path':str(native_path),'session_id':'session','original_hashes':{},
            'original_path':'local/source/RPI-RP2040-MINIMAL_R3-S1.eprj3'}
        self.service.write(self.service.base/'copies'/f'{cid}.json',record)
        self.service.write(self.service.base/'copies'/f'{cid}.identity.json',{'project_uuid':project_uuid})

        created=False
        def inspect_project(with_pcb):
            pcb={'uuid':pcb_uuid,'name':'Board1'} if with_pcb else None
            pcbs=[{'uuid':pcb_uuid,'parent_board_name':'Board1'}] if with_pcb else []
            return {'ok':True,'project':{'uuid':project_uuid},
                'boards':[{'name':'Board1','project_uuid':project_uuid,'pcb':pcb,
                    'schematic':{'uuid':schematic_uuid,'pages':[{'uuid':page_uuid,'name':'P1'}]}}],
                'pcbs':pcbs,'schematics':[{'uuid':schematic_uuid,'parent_board_name':'Board1',
                    'pages':[{'uuid':page_uuid,'name':'P1'}]}]}

        def invoke(action,session_id,args,**kwargs):
            nonlocal created
            if action=='inspect_project':
                return {'status':'observed','value':inspect_project(created)}
            if action=='create_empty_pcb_for_schematic_only_board':
                self.assertEqual(session_id,'session')
                self.assertEqual(args['expected_project_uuid'],project_uuid)
                created=True
                return {'status':'observed','evidence':{'script_sha256':'f'*64},'value':{
                    'ok':True,'status':'empty_schematic_only_pcb_created','attempt_id':args['attempt_id'],
                    'write_started':True,'pcb_created':True,'retry_allowed':False,
                    'project_uuid':project_uuid,'board_name':'Board1','pcb_uuid':pcb_uuid,
                    'schematic_uuid':schematic_uuid,'page_uuid':page_uuid,
                    'inventory':{'component_count':0,'net_count':0,'track_count':0,'via_count':0,'outline_count':0},
                    'native_save_returned_true':True,'source_schematic_netlist_sha256':'1'*64}}
            raise AssertionError(action)

        self.client.invoke_script.side_effect=invoke

        result=self.service.create_empty_pcb_for_schematic_only_board(cid,'Board1',schematic_uuid,page_uuid)

        self.assertEqual(result['status'],'empty_schematic_pcb_created')
        self.assertEqual(result['pcb_uuid'],pcb_uuid)
        self.assertEqual(result['inventory'],{'component_count':0,'net_count':0,'track_count':0,'via_count':0,'outline_count':0})
        updated=json.loads((self.service.base/'copies'/f'{cid}.json').read_text(encoding='utf-8'))
        self.assertEqual(updated['workspace_kind'],'native_copy')
        self.assertEqual(updated['source_board_name'],'Board1')
        self.assertEqual(updated['source_pcb_uuid'],pcb_uuid)
        self.assertEqual(updated['source_schematic_uuid'],schematic_uuid)
        self.assertEqual([call.args[0] for call in self.client.invoke_script.call_args_list],
            ['inspect_project','create_empty_pcb_for_schematic_only_board','inspect_project'])

    def test_schematic_only_pcb_creation_rejects_nonempty_target_before_attempt(self):
        cid='a'*32;project_uuid='b'*64;schematic_uuid='c'*16;page_uuid='d'*16
        copy_dir=self.service.base/'copies'/cid;copy_dir.mkdir(parents=True)
        native_path=copy_dir/'native.eprj3';native_path.write_text('{}',encoding='utf-8')
        self.opened=str(native_path)
        self.service.write(self.service.base/'copies'/f'{cid}.json',{'copy_id':cid,'path':str(native_path),
            'session_id':'session','original_hashes':{},'original_path':'local/source/native.eprj3'})
        self.service.write(self.service.base/'copies'/f'{cid}.identity.json',{'project_uuid':project_uuid})
        project_snapshot={'ok':True,
            'project':{'uuid':project_uuid},'boards':[{'name':'Board1','project_uuid':project_uuid,
                'pcb':{'uuid':'e'*16},'schematic':{'uuid':schematic_uuid,'pages':[{'uuid':page_uuid}]}}],
            'pcbs':[{'uuid':'e'*16}],'schematics':[{'uuid':schematic_uuid,'parent_board_name':'Board1',
                'pages':[{'uuid':page_uuid}]}]}
        self.client.invoke_script.side_effect=lambda action,*args,**kwargs:{'status':'observed','value':project_snapshot}

        with self.assertRaisesRegex(DrawingError,'one-Board, one-SCH, no-PCB'):
            self.service.create_empty_pcb_for_schematic_only_board(cid,'Board1',schematic_uuid,page_uuid)

        self.assertEqual([call.args[0] for call in self.client.invoke_script.call_args_list],['inspect_project'])
        self.assertFalse(list((self.service.base/'board-creations').glob('*.schematic-only.attempt.json')))

    def test_schematic_only_pcb_unknown_attempt_is_persisted_and_not_replayed(self):
        cid='a'*32;project_uuid='b'*64;schematic_uuid='c'*16;page_uuid='d'*16
        copy_dir=self.service.base/'copies'/cid;copy_dir.mkdir(parents=True)
        native_path=copy_dir/'native.eprj3';native_path.write_text('{}',encoding='utf-8')
        self.opened=str(native_path)
        self.service.write(self.service.base/'copies'/f'{cid}.json',{'copy_id':cid,'path':str(native_path),
            'session_id':'session','original_hashes':{},'original_path':'local/source/native.eprj3'})
        self.service.write(self.service.base/'copies'/f'{cid}.identity.json',{'project_uuid':project_uuid})
        baseline={'ok':True,'project':{'uuid':project_uuid},
            'boards':[{'name':'Board1','project_uuid':project_uuid,'pcb':None,
                'schematic':{'uuid':schematic_uuid,'pages':[{'uuid':page_uuid,'name':'P1'}]}}],
            'pcbs':[],'schematics':[{'uuid':schematic_uuid,'parent_board_name':'Board1',
                'pages':[{'uuid':page_uuid,'name':'P1'}]}]}
        def invoke(action,session_id,args,**kwargs):
            if action=='inspect_project':return {'status':'observed','value':baseline}
            if action=='create_empty_pcb_for_schematic_only_board':
                return {'status':'error','value':{'ok':False,'status':'outcome_unknown','write_started':True,
                    'pcb_created':None,'retry_allowed':False,'reason':'No terminal state'}}
            raise AssertionError(action)
        self.client.invoke_script.side_effect=invoke

        with self.assertRaisesRegex(DrawingError,'do not retry'):
            self.service.create_empty_pcb_for_schematic_only_board(cid,'Board1',schematic_uuid,page_uuid)
        result_path=next((self.service.base/'board-creations').glob('*.schematic-only.result.json'))
        result=json.loads(result_path.read_text(encoding='utf-8'))
        self.assertEqual(result['status'],'partial_or_unknown')
        self.assertFalse(result['retry_allowed'])

        with self.assertRaisesRegex(DrawingError,'prior schematic-only PCB attempt'):
            self.service.create_empty_pcb_for_schematic_only_board(cid,'Board1',schematic_uuid,page_uuid)

        self.assertEqual(sum(call.args[0]=='create_empty_pcb_for_schematic_only_board'
            for call in self.client.invoke_script.call_args_list),1)

    def test_schematic_board_creation_falls_back_to_verified_native_netlist_transfer(self):
        cid='a'*32
        record={'copy_id':cid,'workspace_kind':'imported_reference_project','session_id':'reference-session',
            'project_uuid':'3'*32,'source_board_name':'isolated board','source_pcb_uuid':'2'*32,
            'source_schematic_uuid':'5'*32,'schematic_uuid':'5'*32,'status':'reference_project_imported'}
        references=self.root/'local/drawing/references';references.mkdir(parents=True)
        (references/f'{cid}.json').write_text(json.dumps(record),encoding='utf-8')
        self.client.list_sessions.return_value={'status':'ok','sessions':[{'session_id':'reference-session',
            'backend':'cli','status':'alive'}]}
        source_netlist={'projectId':'3'*32,'components':{'UID1':{'props':{'Designator':'R1','Unique ID':'UID1',
            'Convert to PCB':'yes','Device':'c'*32,'Footprint':'d'*32},
            'pinInfoMap':{'1':{'number':'1','net':'GND'}}}}}
        source_bytes=json.dumps(source_netlist,separators=(',',':')).encode('utf-8')
        source_hash=hashlib.sha256(source_bytes).hexdigest()
        signature=native_schematic_connectivity_signature(source_netlist)
        calls=[]

        def capture_with_fallback(action,session_id,args,**kwargs):
            calls.append(action)
            if action=='focus_working_copy':
                return {'status':'observed','value':{'ok':True,'project_uuid':'3'*32}}
            if action=='inspect_project':
                return {'status':'observed','value':{'ok':True,'project':{'uuid':'3'*32},
                    'boards':[{'name':'isolated board','pcb':{'uuid':'2'*32},
                        'schematic':{'uuid':'5'*32,'pages':[{'uuid':'page-1','name':'P1'}]}}],
                    'pcbs':[{'uuid':'2'*32,'name':'source pcb','parent_project_uuid':'3'*32,
                        'parent_board_name':'isolated board'}],
                    'schematics':[{'uuid':'5'*32,'name':'source schematic','pages':[{'uuid':'page-1','name':'P1'}],
                        'parent_project_uuid':'3'*32,'parent_board_name':'isolated board'}]},
                    'evidence':{'script_sha256':'b'*64}}
            if action=='open_project_schematic_page':
                return {'status':'observed','value':{'ok':True,'page_uuid':'page-1'}}
            if action=='export_connectivity':
                return {'status':'unsupported','reason':'CLI output streams did not close within the local limit.'}
            if action=='capture_native_netlist':
                return {'status':'observed','value':{'ok':True,'status':'observed','kind':'schematic',
                    'project_uuid':'3'*32,'document_uuid':'page-1','pcb_uuid':'2'*32,
                    'schematic_uuid':'5'*32,'board_name':'isolated board','source_document_sha256':'f'*64,
                    'native_netlist':{'format':'JLCEDA','bytes':len(source_bytes),'sha256':source_hash,
                        'bytes_base64':base64.b64encode(source_bytes).decode('ascii')}},
                    'evidence':{'script_sha256':'e'*64}}
            if action=='create_board_from_schematic':
                self.assertEqual(args['expected_component_count'],signature['component_count'])
                self.assertEqual(args['expected_schematic_component_count'],signature['component_count'])
                self.assertEqual(args['expected_pin_count'],signature['pin_count'])
                self.assertEqual(args['expected_connectivity_signature_sha256'],signature['sha256'])
                return {'status':'observed','value':{'ok':False,'status':'test_stop','reason':'Stop after fallback assertions.'}}
            raise AssertionError(action)

        self.client.invoke_script.side_effect=capture_with_fallback
        with self.assertRaisesRegex(DrawingError,'exact schematic, physical-board, and initial document-save checkpoint'):
            self.service.create_board_from_schematic(cid,'isolated board','2'*32,'5'*32)

        self.assertEqual(calls,['focus_working_copy','inspect_project','open_project_schematic_page',
            'export_connectivity','capture_native_netlist','create_board_from_schematic'])
        result=json.loads(next((self.root/'local/drawing/board-creations').glob('*.result.json')).read_text())
        creation_id=result['creation_id']
        baseline=json.loads((self.root/'local/drawing/board-creations'/f'{creation_id}.baseline.json').read_text())
        native=baseline['source_schematic_native_netlist']
        artifact=self.root/native['path']
        self.assertEqual(native['capture_mode'],'bounded_byte_transfer')
        self.assertEqual(native['sha256'],source_hash)
        self.assertEqual(artifact.read_bytes(),source_bytes)
        self.assertEqual([item['action'] for item in native['capture_attempts']],
            ['export_connectivity','capture_native_netlist'])
        self.assertEqual(native['capture_attempts'][1]['action_sha256'],'e'*64)
        self.assertNotIn('bytes_base64',json.dumps(baseline))

    def test_schematic_import_passes_instance_pad_net_multiset_when_library_crosswalk_source_is_unavailable(self):
        cid='a'*32
        record={'copy_id':cid,'workspace_kind':'gui_test_copy','session_id':'gui-session',
            'session_origin':'cli','session_headless':False,'project_uuid':'3'*32,
            'source_pcb_uuid':'1'*32,'source_schematic_uuid':'4'*32,'source_board_name':'original board',
            'copy_board_name':'isolated board','pcb_uuid':'2'*32,'schematic_uuid':'5'*32,'status':'active'}
        path=self.root/'local/drawing/gui-copies';path.mkdir(parents=True)
        (path/f'{cid}.json').write_text(json.dumps(record))
        self.client.list_sessions.return_value={'status':'ok','sessions':[{'session_id':'gui-session','backend':'cli',
            'origin':'cli','headless':False,'status':'alive'}]}
        self.client.list_sessions.side_effect=[
            {'status':'ok','sessions':[{'session_id':'gui-session','backend':'cli','origin':'cli','headless':False,'status':'alive'}]},
            {'status':'ok','sessions':[{'session_id':'gui-session','backend':'cli','origin':'cli','headless':False,'status':'alive'},
                {'session_id':'verify-session','backend':'cli','origin':'cli','headless':True,'status':'alive'}]},
            {'status':'ok','sessions':[{'session_id':'verify-session','backend':'cli','origin':'cli','headless':True,'status':'alive'}]},
            {'status':'ok','sessions':[{'session_id':'verify-session','backend':'cli','origin':'cli','headless':True,'status':'alive'}]},
        ]
        self.client._run_cli.side_effect=[
            {'status':'ok','value':{'sessionId':'verify-session','headless':True}},
            {'status':'ok','value':{'sessionId':'gui-session','status':'closed','headless':False}},
        ]
        source_netlist={'projectId':'3'*32,'components':{'UID1':{'props':{'Designator':'R1','Unique ID':'UID1',
            'Convert to PCB':'yes','Device':'c'*32,'Footprint':'d'*32},
            'pinInfoMap':{'1':{'number':'1','net':'GND'}}}}}
        source_signature=native_schematic_connectivity_signature(source_netlist)
        source_pairs=[{'device_uuid':'c'*32,'footprint_uuid':'d'*32}]
        def create_with_evidence(action,session_id,args,**kwargs):
            if action=='inspect_project':
                return {'status':'observed','business_status':'observed','value':{'ok':True,
                    'project':{'uuid':'3'*32},'boards':[{'name':'original board','pcb':{'uuid':'1'*32},
                    'schematic':{'uuid':'4'*32,'pages':[{'uuid':'original-page','name':'P1'}]}},
                    {'name':'isolated board','pcb':{'uuid':'2'*32},
                    'schematic':{'uuid':'5'*32,'pages':[{'uuid':'source-page','name':'P1'}]}}],
                    'pcbs':[{'uuid':'1'*32,'name':'original pcb'},{'uuid':'2'*32,'name':'isolated pcb'}],
                    'schematics':[{'uuid':'4'*32,'name':'original schematic','pages':[{'uuid':'original-page','name':'P1'}]},
                                  {'uuid':'5'*32,'name':'isolated schematic','pages':[{'uuid':'source-page','name':'P1'}]}]},
                    'evidence':{'script_sha256':'b'*64}}
            if action=='open_project_schematic_page':
                return {'status':'observed','value':{'ok':True,'status':'observed','page_uuid':args['page_uuid']}}
            if action=='export_connectivity':
                serialized=json.dumps(source_netlist,separators=(',',':')).encode('utf-8')
                artifact=Path(args['artifact_path']);artifact.parent.mkdir(parents=True,exist_ok=True);artifact.write_bytes(serialized)
                return {'status':'observed','value':{'ok':True,'kind':'schematic','project_uuid':'3'*32,
                    'document_uuid':args['expected_document_uuid'],'pcb_uuid':'2'*32,'schematic_uuid':'5'*32,
                    'source_document_sha256':'f'*64,'native_netlist':{
                    'artifact_path':args['artifact_path'],'sha256':hashlib.sha256(serialized).hexdigest(),'bytes':len(serialized)}}}
            if action=='create_board_from_schematic':
                self.assertEqual(args['expected_component_count'],source_signature['component_count'])
                self.assertEqual(args['expected_schematic_component_count'],source_signature['component_count'])
                self.assertEqual(args['expected_pin_count'],source_signature['pin_count'])
                self.assertEqual(args['expected_connectivity_signature_sha256'],source_signature['sha256'])
                return {'status':'imported_pending_validation','business_status':'in_progress','value':{
                    'ok':True,'status':'imported_pending_validation','project_uuid':'3'*32,
                    'source_board_name':'isolated board','source_pcb_uuid':'2'*32,'source_schematic_uuid':'5'*32,
                    'source_board_still_present':True,'source_board_association_unchanged':True,
                    'board_name':'derived board','pcb_uuid':'6'*32,'schematic_uuid':'7'*32,
                    'component_count':source_signature['component_count'],'expected_component_count':source_signature['component_count'],
                    'schematic_component_count':source_signature['component_count'],
                    'expected_schematic_component_count':source_signature['component_count'],
                    'expected_pin_count':source_signature['pin_count'],'imported_schematic_connectivity_signature_sha256':source_signature['sha256'],
                    'copied_schematic_native_netlist_sha256':hashlib.sha256(json.dumps(source_netlist,separators=(',',':')).encode()).hexdigest(),
                    'import_returned':True,'existing_track_count':0,'existing_via_count':0,'existing_outline_count':0,
                    'layout_copied':False,'layout_ready_for_placement':False,'import_save':{'returned_true':True}}}
            if action=='open_project_by_uuid':
                return {'status':'observed','value':{'ok':True,'project_uuid':'3'*32,'already_open':False}}
            if action=='open_project_pcb':
                return {'status':'observed','value':{'ok':True,'project_uuid':'3'*32,'pcb_uuid':'6'*32,'board_name':'derived board'}}
            if action=='verify_component_library_bindings':
                pairs=args['pairs']
                return {'status':'observed','business_status':'observed','value':{'ok':True,'status':'observed',
                    'editor_version':'4.1.100','resolved_pairs':[{'device_uuid':item['device_uuid'],
                    'footprint_uuid':item['footprint_uuid'],'device_found':True,'footprint_found':True,
                    'device_primary_footprint_uuid':item['footprint_uuid'],
                    'requested_footprint_is_device_bound':True} for item in pairs]},
                    'evidence':{'script_sha256':'a'*64}}
            if action=='capture_device_library_sources':
                artifact_dir=Path(args['artifact_directory']);artifact_dir.mkdir(parents=True,exist_ok=True)
                artifacts=[]
                for device_uuid in args['device_uuids']:
                    buffer=io.BytesIO()
                    with zipfile.ZipFile(buffer,'w') as archive:
                        archive.writestr('device.json',json.dumps({'uuid':device_uuid,'meta':{'attributes':{'Footprint':'footprint-1'}}}))
                    raw=buffer.getvalue();path=artifact_dir/f'{device_uuid}.elibz2';path.write_bytes(raw)
                    artifacts.append({'library_type':'DEVICE','device_uuid':device_uuid,'device_library_uuid':'project-library',
                        'device_name':'R0603','file_type':'elibz2','local_path':path.as_posix(),
                        'bytes':len(raw),'sha256':hashlib.sha256(raw).hexdigest()})
                return {'status':'observed','business_status':'observed','value':{'ok':True,'status':'observed',
                    'project_uuid':'3'*32,'pcb_uuid':args['pcb_uuid'],'artifacts':artifacts},
                    'evidence':{'script_sha256':'d'*64}}
            if action=='verify_imported_board':
                return {'status':'reopen_verified','business_status':'ok','value':{'ok':True,'status':'reopen_verified',
                    'project_uuid':'3'*32,'pcb_uuid':'6'*32,'comparison_status':'pass',
                    'counts':{'expected_components':source_signature['component_count'],
                        'live_pcb_components':source_signature['component_count'],'live_physical_pads':source_signature['pin_count']},
                    'schematic_connectivity_signature':source_signature,
                    'device_footprint_pairs':source_pairs,
                    'schematic_native_netlist':{'sha256':hashlib.sha256(json.dumps(source_netlist,separators=(',',':')).encode()).hexdigest()},
                    'pcb_native_netlist':{'sha256':'b'*64},
                    'schematic_to_live_pcb':{'footprint_binding_anomalies':[],'footprint_binding_overrides':[]},
                    'native_pcb_to_live_physical_padnet':{'pad_net_mismatches':[]},
                    'edit_capability':{'document_save_after_reopen':True}}}
            raise AssertionError(action)
        self.client.invoke_script.side_effect=create_with_evidence

        result=self.service.create_board_from_schematic(cid,'isolated board','2'*32,'5'*32)
        self.assertTrue(result['ok'])
        self.assertEqual(result['comparison_status'],'pass')
        self.assertTrue(result['reopen_verified'])
        self.assertEqual(result['reopen_validation']['comparison_status'],'pass')
        results=[json.loads(item.read_text()) for item in (self.root/'local/drawing/board-creations').glob('*.result.json')]
        receipt=next(item for item in results if item.get('copy_id')==cid and item.get('status')=='fresh_board_ready')
        self.assertEqual(receipt['status'],'fresh_board_ready')
        self.assertEqual(receipt['validation_summary']['comparison_status'],'pass')
        evidence_files=list((self.root/'local/drawing/board-creations').glob('*.g0.json'))
        self.assertEqual(len(evidence_files),1)
        evidence=json.loads(evidence_files[0].read_text())
        self.assertEqual(evidence['g0_acceptance_status'],'pass')
        self.assertEqual(evidence['physical_pin_pad_net_mapping_status'],'pass')
        self.assertEqual(evidence['device_footprint_library_validation']['device_library_mapping_audit_status'],
            'unknown_package_mapping_schema_requires_decoder')
        self.assertTrue(any(call.args[0]=='open_project_by_uuid' for call in self.client.invoke_script.call_args_list))
        create_args=next(call.args[2] for call in self.client.invoke_script.call_args_list
                         if call.args[0]=='create_board_from_schematic')
        self.assertEqual(create_args['source_board_name'],'isolated board')
        self.assertEqual(create_args['source_pcb_uuid'],'2'*32)
        self.assertEqual(create_args['schematic_uuid'],'5'*32)
        self.assertEqual(create_args['expected_connectivity_signature_sha256'],source_signature['sha256'])

        self.client.invoke_script.reset_mock()
        with self.assertRaisesRegex(DrawingError,'exact registered'):
            self.service.create_board_from_schematic(cid,'original board','1'*32,'4'*32)
        self.client.invoke_script.assert_not_called()

    def test_device_library_package_audit_never_guesses_a_pin_pad_mapping(self):
        root=self.root/'local/drawing';root.mkdir(parents=True)
        package=root/'device.elibz2'
        with zipfile.ZipFile(package,'w') as archive:
            archive.writestr('device.json',json.dumps({'pins':['1','2'],'pads':['1','2']}))
        no_mapping=self.service._audit_device_library_package(package)
        self.assertEqual(no_mapping['container_status'],'zip_crc_pass')
        self.assertEqual(no_mapping['pin_to_pad_mapping_status'],'unknown_no_mapping_record_found')
        with zipfile.ZipFile(package,'w') as archive:
            archive.writestr('device.json',json.dumps({'pinPadMap':{'1':'1','2':'2'}}))
        candidate=self.service._audit_device_library_package(package)
        self.assertEqual(candidate['pin_to_pad_mapping_status'],'candidate_mapping_record_requires_verified_decoder')

    def test_device_library_package_fallback_bytes_are_hash_checked_and_saved_locally(self):
        artifact_directory=self.root/'local/eda-snapshots/device-fallback';artifact_directory.mkdir(parents=True)
        device='a'*32;data=b'exact native elibz2 bytes';path=artifact_directory/f'{device}.elibz2'
        artifact={'device_uuid':device,'local_path':path.as_posix(),'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest(),
            'file_save_confirmed':False,'bytes_base64':base64.b64encode(data).decode('ascii')}
        written=self.service._materialize_device_library_package(artifact,artifact_directory)
        self.assertEqual(written,path);self.assertEqual(path.read_bytes(),data)
        bad={**artifact,'device_uuid':'b'*32,'local_path':(artifact_directory/f"{'b'*32}.elibz2").as_posix(),
            'sha256':'0'*64}
        with self.assertRaisesRegex(DrawingError,'SHA-256 check'):
            self.service._materialize_device_library_package(bad,artifact_directory)
        self.assertFalse((artifact_directory/f"{'b'*32}.elibz2").exists())

    def test_partial_layout_creation_persists_exact_derived_documents_for_cleanup(self):
        cid='a'*32
        record={'copy_id':cid,'workspace_kind':'gui_test_copy','session_id':'gui-session',
            'session_origin':'cli','session_headless':False,'project_uuid':'3'*32,
            'source_pcb_uuid':'1'*32,'source_schematic_uuid':'4'*32,'source_board_name':'original board',
            'copy_board_name':'isolated board','pcb_uuid':'2'*32,'schematic_uuid':'5'*32,'status':'active'}
        path=self.root/'local/drawing/gui-copies';path.mkdir(parents=True)
        (path/f'{cid}.json').write_text(json.dumps(record))
        self.client.list_sessions.return_value={'status':'ok','sessions':[{'session_id':'gui-session','backend':'cli',
            'origin':'cli','headless':False,'status':'alive'}]}
        def inspect_then_fail(action,session_id,args,**kwargs):
            if action=='inspect_project':
                return {'status':'observed','value':{'ok':True,'project':{'uuid':'3'*32},
                    'boards':[{'name':'isolated board','pcb':{'uuid':'2'*32},
                        'schematic':{'uuid':'5'*32,'pages':[{'uuid':'source-page','name':'P1'}]}}],
                    'pcbs':[{'uuid':'2'*32,'name':'isolated pcb'}],
                    'schematics':[{'uuid':'5'*32,'name':'isolated schematic','pages':[{'uuid':'source-page','name':'P1'}]}]},
                    'evidence':{'script_sha256':'b'*64}}
            if action=='open_project_schematic_page':
                return {'status':'observed','value':{'ok':True,'status':'observed','page_uuid':args['page_uuid']}}
            if action=='export_connectivity':
                netlist={'projectId':'3'*32,'components':{'UID1':{'props':{'Designator':'R1','Unique ID':'UID1',
                    'Convert to PCB':'yes','Device':'device-1','Footprint':'footprint-1'},
                    'pinInfoMap':{'1':{'number':'1','net':'GND'}}}}}
                serialized=json.dumps(netlist,separators=(',',':')).encode('utf-8')
                artifact=Path(args['artifact_path']);artifact.parent.mkdir(parents=True,exist_ok=True);artifact.write_bytes(serialized)
                return {'status':'observed','value':{'ok':True,'kind':'schematic','project_uuid':'3'*32,
                    'document_uuid':args['expected_document_uuid'],'pcb_uuid':'2'*32,'schematic_uuid':'5'*32,
                    'source_document_sha256':'f'*64,'native_netlist':{
                    'artifact_path':args['artifact_path'],'sha256':hashlib.sha256(serialized).hexdigest(),'bytes':len(serialized)}}}
            return {'status':'observed','value':{'ok':False,'status':'partial',
                'reason':'pair verification failed','layout_board_name':'derived Board','layout_pcb_uuid':'6'*32,
                'layout_schematic_uuid':'7'*32}}
        self.client.invoke_script.side_effect=inspect_then_fail

        with self.assertRaisesRegex(DrawingError,'exact schematic, physical-board, and initial document-save checkpoint'):
            self.service.create_board_from_schematic(cid,'isolated board','2'*32,'5'*32)

        registry=json.loads((self.root/'local/drawing/board-creations'/f'{cid}.cleanup-documents.json').read_text())
        results=[json.loads(item.read_text()) for item in (self.root/'local/drawing/board-creations').glob('*.result.json')]
        creation_id=next(item['creation_id'] for item in results if item.get('copy_id')==cid)
        self.assertEqual(registry['documents'],[{'board_name':'derived Board','pcb_uuid':'6'*32,
            'schematic_uuid':'7'*32,'creation_id':creation_id,'status':'partial',
            'reason':'pair verification failed'}])

    def test_timeout_recovery_uses_board_inventory_delta_without_replaying_import(self):
        cid='a'*32;creation='b'*32
        record={'copy_id':cid,'workspace_kind':'gui_test_copy','session_id':'gui-session',
            'session_origin':'cli','session_headless':False,'project_uuid':'3'*32,
            'source_pcb_uuid':'1'*32,'source_schematic_uuid':'4'*32,'source_board_name':'original board',
            'copy_board_name':'isolated board','pcb_uuid':'2'*32,'schematic_uuid':'5'*32,'status':'active'}
        copies=self.root/'local/drawing/gui-copies';copies.mkdir(parents=True)
        (copies/f'{cid}.json').write_text(json.dumps(record),encoding='utf-8')
        root=self.root/'local/drawing/board-creations';root.mkdir(parents=True)
        source_netlist={'projectId':'3'*32,'components':{'UID1':{'props':{'Designator':'R1','Unique ID':'UID1',
            'Convert to PCB':'yes','Device':'device-1','Footprint':'footprint-1'},
            'pinInfoMap':{'1':{'number':'1','net':'GND'}}}}}
        snapshot_root=self.root/'local/eda-snapshots';snapshot_root.mkdir(parents=True,exist_ok=True)
        source_netlist_path=snapshot_root/f'g0-source-{creation}.netlist.json';source_netlist_bytes=json.dumps(source_netlist,separators=(',',':')).encode('utf-8')
        source_netlist_path.write_bytes(source_netlist_bytes)
        baseline={'format':'JLCEDA G0 pre-import project inventory v1','creation_id':creation,'copy_id':cid,
            'project_uuid':'3'*32,'boards':[{'name':'original board','pcb_uuid':'1'*32,'schematic_uuid':'4'*32},
            {'name':'isolated board','pcb_uuid':'2'*32,'schematic_uuid':'5'*32}],
            'source_schematic_native_netlist':{'path':source_netlist_path.relative_to(self.root).as_posix(),
                'sha256':digest(source_netlist_bytes),'connectivity_signature':native_schematic_connectivity_signature(source_netlist)}}
        baseline_sha=digest(json.dumps(baseline,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf-8'))
        baseline['sha256']=baseline_sha
        baseline_path=root/f'{creation}.baseline.json';baseline_path.write_text(json.dumps(baseline),encoding='utf-8')
        attempt={'creation_id':creation,'copy_id':cid,'project_uuid':'3'*32,'source_board_name':'isolated board',
            'source_pcb_uuid':'2'*32,'schematic_uuid':'5'*32,'baseline_path':baseline_path.as_posix(),
            'baseline_sha256':baseline_sha}
        (root/f'{creation}.attempt.json').write_text(json.dumps(attempt),encoding='utf-8')
        (root/f'{creation}.result.json').write_text(json.dumps({'ok':False,'status':'timeout','outcome_unknown':True,
            'creation_id':creation,'copy_id':cid,'project_uuid':'3'*32}),encoding='utf-8')
        self.client.list_sessions.return_value={'status':'ok','sessions':[{'session_id':'gui-session','backend':'cli',
            'origin':'cli','headless':False,'status':'alive'}]}
        self.client.invoke_script.side_effect=None
        def recovery_action(action,session_id,args,**kwargs):
            if action=='inspect_project':
                return {'status':'observed','value':{'ok':True,'project':{'uuid':'3'*32},
                    'boards':[{'name':'original board','pcb':{'uuid':'1'*32},'schematic':{'uuid':'4'*32,'pages':[]}},
                        {'name':'isolated board','pcb':{'uuid':'2'*32},'schematic':{'uuid':'5'*32,'pages':[]}},
                        {'name':'derived Board','pcb':{'uuid':'6'*32},'schematic':{'uuid':'7'*32,
                            'pages':[{'uuid':'candidate-page','name':'P1'}]}},
                        {'name':'unrelated Board','pcb':{'uuid':'8'*32},'schematic':{'uuid':'9'*32,
                            'pages':[{'uuid':'unrelated-page','name':'P1'}]}}],
                    'pcbs':[{'uuid':'1'*32},{'uuid':'2'*32},{'uuid':'6'*32},{'uuid':'8'*32}],
                    'schematics':[{'uuid':'4'*32},{'uuid':'5'*32},{'uuid':'7'*32},{'uuid':'9'*32}]},
                    'evidence':{'script_sha256':'c'*64}}
            if action=='open_project_schematic_page':
                return {'status':'observed','value':{'ok':True,'status':'observed','page_uuid':args['page_uuid']}}
            if action=='export_connectivity':
                if args['expected_document_uuid']=='unrelated-page':
                    decoy={"projectId":"3"*32,"components":{"UID1":{"props":source_netlist["components"]["UID1"]["props"],
                        "pinInfoMap":{"1":{"number":"1","net":"WRONG-NET"}}}}}
                    content=json.dumps(decoy,separators=(',',':')).encode('utf-8')
                else:content=source_netlist_path.read_bytes()
                artifact=Path(args['artifact_path']);artifact.parent.mkdir(parents=True,exist_ok=True);artifact.write_bytes(content)
                return {'status':'observed','value':{'ok':True,'kind':'schematic','native_netlist':{
                    'artifact_path':args['artifact_path'],'sha256':digest(content),'bytes':len(content)}}}
            if action=='open_project_pcb':
                return {'status':'observed','value':{'ok':True,'project_uuid':'3'*32,'pcb_uuid':'2'*32}}
            raise AssertionError(action)
        self.client.invoke_script.side_effect=recovery_action
        result=self.service.recover_schematic_import_attempt(cid,creation)
        self.assertEqual(result['status'],'new_board_identified')
        self.assertFalse(result['import_replayed'])
        self.assertEqual(result['identified_board']['name'],'derived Board')
        self.assertEqual(result['identified_board']['pcb_uuid'],'6'*32)
        self.assertEqual(result['new_board_count'],2)
        self.assertEqual([item['attribution_status'] for item in result['candidate_board_attribution']],
            ['matched_source_schematic','different_schematic'])
        self.assertEqual(self.client.invoke_script.call_count,6)
        registry=json.loads((root/f'{cid}.cleanup-documents.json').read_text())
        self.assertEqual(registry['documents'][0]['pcb_uuid'],'6'*32)

    def test_timeout_recovery_refuses_attempt_without_baseline_without_calling_eda(self):
        cid='a'*32;creation='b'*32
        record={'copy_id':cid,'workspace_kind':'gui_test_copy','session_id':'gui-session',
            'session_origin':'cli','session_headless':False,'project_uuid':'3'*32,
            'source_pcb_uuid':'1'*32,'source_schematic_uuid':'4'*32,'source_board_name':'original board',
            'copy_board_name':'isolated board','pcb_uuid':'2'*32,'schematic_uuid':'5'*32,'status':'active'}
        copies=self.root/'local/drawing/gui-copies';copies.mkdir(parents=True)
        (copies/f'{cid}.json').write_text(json.dumps(record),encoding='utf-8')
        root=self.root/'local/drawing/board-creations';root.mkdir(parents=True)
        (root/f'{creation}.attempt.json').write_text(json.dumps({'creation_id':creation,'copy_id':cid,'project_uuid':'3'*32}),encoding='utf-8')
        (root/f'{creation}.result.json').write_text(json.dumps({'creation_id':creation,'copy_id':cid,
            'project_uuid':'3'*32,'status':'timeout'}),encoding='utf-8')
        with self.assertRaisesRegex(DrawingError,'predates the Board inventory baseline'):
            self.service.recover_schematic_import_attempt(cid,creation)
        self.client.invoke_script.assert_not_called()

    def test_native_copy_import_checkpoint_error_uses_read_only_identity_recovery(self):
        cid='a'*32;creation='b'*32;project='c'*64
        source_pcb='d'*16;source_sch='e'*16;target_pcb='f'*16;target_sch='1'*16
        source_board='Board1';target_board='Board2';source_page='source-page';target_page='target-page'
        copy_dir=self.root/'local/drawing/copies'/cid;copy_dir.mkdir(parents=True)
        native_path=copy_dir/'native.eprj3';native_path.write_text('{}',encoding='utf-8')
        record={'copy_id':cid,'workspace_kind':'native_copy','session_id':'native-session',
            'project_uuid':project,'path':str(native_path),'original_hashes':{},'original_path':'local/source/native.eprj3',
            'source_board_name':source_board,'source_pcb_uuid':source_pcb,'source_schematic_uuid':source_sch}
        (self.root/'local/drawing/copies'/f'{cid}.json').write_text(json.dumps(record),encoding='utf-8')
        self.service.bound=Mock()
        source_netlist={'projectId':project,'components':{'UID1':{'props':{'Designator':'R1','Unique ID':'UID1',
            'Convert to PCB':'yes','Device':'device-1','Footprint':'footprint-1'},
            'pinInfoMap':{'1':{'number':'1','net':'GND'}}}}}
        source_bytes=json.dumps(source_netlist,separators=(',',':')).encode('utf-8')
        signature=native_schematic_connectivity_signature(source_netlist)
        snapshot_root=self.root/'local/eda-snapshots';snapshot_root.mkdir(parents=True,exist_ok=True)
        netlist_path=snapshot_root/f'g0-source-{creation}.netlist.json';netlist_path.write_bytes(source_bytes)
        baseline={'format':'JLCEDA G0 pre-import project inventory v1','creation_id':creation,'copy_id':cid,
            'project_uuid':project,'boards':[{'name':source_board,'pcb_uuid':source_pcb,'schematic_uuid':source_sch}],
            'pcb_documents':[{'uuid':source_pcb}], 'schematic_documents':[{'uuid':source_sch}],
            'source_schematic_native_netlist':{'path':netlist_path.relative_to(self.root).as_posix(),
                'sha256':digest(source_bytes),'connectivity_signature':signature}}
        baseline_sha=digest(json.dumps(baseline,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf-8'))
        baseline['sha256']=baseline_sha
        board_root=self.root/'local/drawing/board-creations';board_root.mkdir(parents=True)
        baseline_path=board_root/f'{creation}.baseline.json';baseline_path.write_text(json.dumps(baseline),encoding='utf-8')
        attempt={'creation_id':creation,'copy_id':cid,'project_uuid':project,'source_board_name':source_board,
            'source_pcb_uuid':source_pcb,'source_schematic_uuid':source_sch,'schematic_uuid':source_sch,
            'baseline_path':baseline_path.relative_to(self.root).as_posix(),'baseline_sha256':baseline_sha}
        (board_root/f'{creation}.attempt.json').write_text(json.dumps(attempt),encoding='utf-8')
        (board_root/f'{creation}.result.json').write_text(json.dumps({'creation_id':creation,'copy_id':cid,
            'project_uuid':project,'status':'import_checkpoint_failed','transport_status':'error',
            'import_returned':False,'layout_board_name':target_board,'layout_pcb_uuid':target_pcb,
            'layout_schematic_uuid':target_sch}),encoding='utf-8')
        self.client.list_sessions.return_value={'status':'ok','sessions':[{'session_id':'native-session',
            'backend':'cli','status':'alive','origin':'cli','headless':True}]}
        def recover(action,session_id,args,**kwargs):
            if action=='inspect_project':
                return {'status':'observed','value':{'ok':True,'project':{'uuid':project},'boards':[
                    {'name':source_board,'pcb':{'uuid':source_pcb},'schematic':{'uuid':source_sch,'pages':[{'uuid':source_page}]}},
                    {'name':target_board,'pcb':{'uuid':target_pcb},'schematic':{'uuid':target_sch,'pages':[{'uuid':target_page}]}}],
                    'pcbs':[{'uuid':source_pcb},{'uuid':target_pcb}],
                    'schematics':[{'uuid':source_sch},{'uuid':target_sch}]},
                    'evidence':{'script_sha256':'2'*64}}
            if action=='open_project_schematic_page':
                return {'status':'observed','value':{'ok':True,'page_uuid':args['page_uuid']}}
            if action=='export_connectivity':
                output=Path(args['artifact_path']);output.parent.mkdir(parents=True,exist_ok=True);output.write_bytes(source_bytes)
                return {'status':'observed','value':{'ok':True,'kind':'schematic','native_netlist':{
                    'artifact_path':args['artifact_path'],'sha256':digest(source_bytes),'bytes':len(source_bytes)}}}
            if action=='open_project_pcb':
                return {'status':'observed','value':{'ok':True,'project_uuid':project,'pcb_uuid':source_pcb}}
            raise AssertionError(action)
        self.client.invoke_script.side_effect=recover

        result=self.service.recover_schematic_import_attempt(cid,creation)

        self.assertEqual(result['status'],'new_board_identified')
        self.assertFalse(result['import_replayed'])
        self.assertEqual(result['identified_board']['pcb_uuid'],target_pcb)
        updated=json.loads((self.root/'local/drawing/copies'/f'{cid}.json').read_text(encoding='utf-8'))
        self.assertEqual(updated['recovered_layout_board_name'],target_board)
        self.assertEqual(updated['recovered_layout_pcb_uuid'],target_pcb)
        self.assertNotIn('create_board_from_schematic',[call.args[0] for call in self.client.invoke_script.call_args_list])

    def test_import_checkpoint_transport_unsupported_can_use_read_only_delta_recovery(self):
        cid='a'*32;creation='b'*32;project='3'*32
        record={'copy_id':cid,'workspace_kind':'gui_test_copy','session_id':'gui-session',
            'session_origin':'cli','session_headless':False,'project_uuid':project,
            'source_pcb_uuid':'1'*32,'source_schematic_uuid':'4'*32,'source_board_name':'original board',
            'copy_board_name':'isolated board','pcb_uuid':'2'*32,'schematic_uuid':'5'*32,'status':'active'}
        copy_root=self.root/'local/drawing/gui-copies';copy_root.mkdir(parents=True)
        (copy_root/f'{cid}.json').write_text(json.dumps(record),encoding='utf-8')
        board_root=self.root/'local/drawing/board-creations';board_root.mkdir(parents=True)
        snapshot_root=self.root/'local/eda-snapshots';snapshot_root.mkdir(parents=True)
        source_netlist={'projectId':project,'components':{'UID1':{'props':{
            'Designator':'R1','Unique ID':'UID1','Convert to PCB':'yes','Device':'device-1','Footprint':'footprint-1'},
            'pinInfoMap':{'1':{'number':'1','net':'GND'}}}}}
        source_path=snapshot_root/f'g0-source-{creation}.netlist.json'
        source_bytes=json.dumps(source_netlist,separators=(',',':')).encode('utf-8');source_path.write_bytes(source_bytes)
        boards=[{'name':'original board','pcb_uuid':'1'*32,'schematic_uuid':'4'*32},
            {'name':'isolated board','pcb_uuid':'2'*32,'schematic_uuid':'5'*32}]
        baseline={'format':'JLCEDA G0 pre-import project inventory v1','creation_id':creation,'copy_id':cid,
            'project_uuid':project,'boards':boards,
            'pcb_documents':[{'uuid':'1'*32},{'uuid':'2'*32}],
            'schematic_documents':[{'uuid':'4'*32},{'uuid':'5'*32}],
            'source_schematic_native_netlist':{'path':source_path.relative_to(self.root).as_posix(),
                'sha256':digest(source_bytes),'connectivity_signature':native_schematic_connectivity_signature(source_netlist)}}
        baseline_raw=json.dumps(baseline,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf-8')
        baseline['sha256']=digest(baseline_raw)
        baseline_path=board_root/f'{creation}.baseline.json';baseline_path.write_text(json.dumps(baseline),encoding='utf-8')
        attempt={'creation_id':creation,'copy_id':cid,'project_uuid':project,'source_board_name':'isolated board',
            'source_pcb_uuid':'2'*32,'schematic_uuid':'5'*32,
            'baseline_path':baseline_path.relative_to(self.root).as_posix(),'baseline_sha256':baseline['sha256']}
        (board_root/f'{creation}.attempt.json').write_text(json.dumps(attempt),encoding='utf-8')
        (board_root/f'{creation}.result.json').write_text(json.dumps({'creation_id':creation,'copy_id':cid,
            'project_uuid':project,'status':'import_checkpoint_failed','transport_status':'unsupported'}),encoding='utf-8')
        self.client.list_sessions.return_value={'status':'ok','sessions':[{'session_id':'gui-session','backend':'cli',
            'origin':'cli','headless':False,'status':'alive'}]}
        self.client.invoke_script.side_effect=lambda action,*args,**kwargs: (
            {'status':'observed','value':{'ok':True,'project':{'uuid':project},'boards':[
                {'name':'original board','pcb':{'uuid':'1'*32},'schematic':{'uuid':'4'*32,'pages':[]}},
                {'name':'isolated board','pcb':{'uuid':'2'*32},'schematic':{'uuid':'5'*32,'pages':[]}}],
                'pcbs':[{'uuid':'1'*32},{'uuid':'2'*32}],
                'schematics':[{'uuid':'4'*32},{'uuid':'5'*32}]}}
            if action=='inspect_project' else
            {'status':'observed','value':{'ok':True,'project_uuid':project,'pcb_uuid':'2'*32}}
            if action=='open_project_pcb' else AssertionError(action))
        with self.assertRaisesRegex(DrawingError,'do not identify exactly one new target'):
            self.service.recover_schematic_import_attempt(cid,creation)
        receipt=json.loads((board_root/f'{creation}.recovery.result.json').read_text(encoding='utf-8'))
        self.assertEqual(receipt['status'],'no_new_board')
        self.assertFalse(receipt['import_replayed'])
        self.assertEqual(self.client.invoke_script.call_count,2)

    def test_gui_test_copy_cleanup_requires_terminal_route_job_and_verifies_deletion(self):
        cid='a'*32;route_id='b'*32
        record={'copy_id':cid,'workspace_kind':'gui_test_copy','session_id':'gui-session','project_uuid':'3'*32,
                'source_pcb_uuid':'1'*32,'source_schematic_uuid':'4'*32,'copy_board_name':'source board copy',
                'pcb_uuid':'2'*32,'schematic_uuid':'5'*32,'status':'active','session_origin':'cli','session_headless':False}
        path=self.root/'local/drawing/gui-copies';path.mkdir(parents=True);(path/f'{cid}.json').write_text(json.dumps(record))
        routes=self.root/'local/drawing/routes';routes.mkdir(parents=True)
        (routes/f'{route_id}.json').write_text(json.dumps({'plan_id':route_id,'copy_id':cid}))
        (routes/f'{route_id}.job.json').write_text(json.dumps({'state':'running','job_id':'job'}))
        self.client.list_sessions.return_value={'status':'ok','sessions':[{'session_id':'gui-session','backend':'cli','origin':'cli','headless':False,'status':'alive'}]}
        with self.assertRaises(DrawingError):self.service.cleanup_gui_pcb_copy(cid)
        (routes/f'{route_id}.job.json').write_text(json.dumps({'state':'completed','job_id':'job'}))
        self.client.invoke_script.side_effect=None
        self.client.invoke_script.return_value={'status':'observed','value':{'ok':True,'cleanup_verified':True,
            'source_pcb_still_present':True,'source_schematic_still_present':True,
            'copy_pcb_document_present':False,'copy_schematic_document_present':False}}
        result=self.service.cleanup_gui_pcb_copy(cid)
        self.assertEqual(result['status'],'cleanup_verified')
        self.assertEqual(self.client.invoke_script.call_args.args[0],'delete_gui_pcb_copy')

    def test_gui_test_copy_cleanup_persists_orphan_document_failure_and_can_retry(self):
        cid='a'*32
        record={'copy_id':cid,'workspace_kind':'gui_test_copy','session_id':'gui-session','project_uuid':'3'*32,
                'source_pcb_uuid':'1'*32,'source_schematic_uuid':'4'*32,'copy_board_name':'source board copy',
                'pcb_uuid':'2'*32,'schematic_uuid':'5'*32,'status':'active','session_origin':'cli','session_headless':False}
        path=self.root/'local/drawing/gui-copies';path.mkdir(parents=True);(path/f'{cid}.json').write_text(json.dumps(record))
        self.client.list_sessions.return_value={'status':'ok','sessions':[{'session_id':'gui-session','backend':'cli','origin':'cli','headless':False,'status':'alive'}]}
        self.client.invoke_script.side_effect=None
        self.client.invoke_script.side_effect=[
            {'status':'observed','value':{'ok':False,'status':'cleanup_incomplete','board_clone_removed':True,
                'copy_pcb_document_present':False,'copy_schematic_document_present':True,'cleanup_verified':False}},
            {'status':'observed','value':{'ok':True,'status':'observed','cleanup_verified':True,
                'source_pcb_still_present':True,'source_schematic_still_present':True,
                'copy_pcb_document_present':False,'copy_schematic_document_present':False}},
        ]
        with self.assertRaisesRegex(DrawingError,'remains orphaned'):
            self.service.cleanup_gui_pcb_copy(cid)
        receipt=self.root/'local/drawing/gui-copies'/f'{cid}.cleanup.json'
        self.assertEqual(json.loads(receipt.read_text())['status'],'cleanup_incomplete')

        result=self.service.cleanup_gui_pcb_copy(cid)

        self.assertEqual(result['status'],'cleanup_verified')
        self.assertEqual(self.client.invoke_script.call_count,2)

    def test_gui_test_copy_resumes_only_after_exact_project_and_board_identity_match(self):
        cid='a'*32
        record={'copy_id':cid,'workspace_kind':'gui_test_copy','session_id':'closed-session','project_uuid':'3'*32,
                'source_pcb_uuid':'1'*32,'source_schematic_uuid':'4'*32,'source_board_name':'source board',
                'copy_board_name':'source board copy','pcb_uuid':'2'*32,'schematic_uuid':'5'*32,
                'status':'active','cleanup_required':True}
        path=self.root/'local/drawing/gui-copies';path.mkdir(parents=True);(path/f'{cid}.json').write_text(json.dumps(record))
        self.client.list_sessions.return_value={'status':'ok','sessions':[{
            'session_id':'headless-session','backend':'cli','origin':'cli','headless':True,'status':'alive'}]}
        self.client.invoke_script.side_effect=None
        self.client.invoke_script.return_value={'status':'observed','value':{'ok':True,
            'project':{'uuid':'3'*32},'boards':[
                {'name':'source board','pcb':{'uuid':'1'*32},'schematic':{'uuid':'4'*32}},
                {'name':'source board copy','pcb':{'uuid':'2'*32},'schematic':{'uuid':'5'*32}}]}}

        result=self.service.resume_gui_pcb_copy(cid,'headless-session')

        self.assertEqual(result['status'],'test_copy_resumed')
        self.assertTrue(result['source_board_preserved'])
        rebound=self.service._copy_record(cid)
        self.assertEqual(rebound['session_id'],'headless-session')
        self.assertTrue(rebound['session_headless'])
        self.assertEqual(self.client.invoke_script.call_args.args[0],'inspect_project')

    def test_gui_test_copy_resume_rejects_mismatched_board_before_rebinding(self):
        cid='a'*32
        record={'copy_id':cid,'workspace_kind':'gui_test_copy','session_id':'closed-session','project_uuid':'3'*32,
                'source_pcb_uuid':'1'*32,'source_schematic_uuid':'4'*32,'source_board_name':'source board',
                'copy_board_name':'source board copy','pcb_uuid':'2'*32,'schematic_uuid':'5'*32,'status':'active'}
        path=self.root/'local/drawing/gui-copies';path.mkdir(parents=True);record_path=path/f'{cid}.json'
        original=json.dumps(record);record_path.write_text(original)
        self.client.list_sessions.return_value={'status':'ok','sessions':[{
            'session_id':'headless-session','backend':'cli','origin':'cli','headless':True,'status':'alive'}]}
        self.client.invoke_script.side_effect=None
        self.client.invoke_script.return_value={'status':'observed','value':{'ok':True,
            'project':{'uuid':'3'*32},'boards':[{'name':'source board copy','pcb':{'uuid':'other'},'schematic':{'uuid':'5'*32}}]}}
        with self.assertRaises(DrawingError):self.service.resume_gui_pcb_copy(cid,'headless-session')
        self.assertEqual(record_path.read_text(),original)

    def test_copper_rebuild_persists_one_attempt_and_requires_exact_verified_fill_readback(self):
        cid='a'*32
        record={'copy_id':cid,'workspace_kind':'gui_test_copy','session_id':'headless-session',
                'session_origin':'cli','session_headless':True,'project_uuid':'3'*32,
                'source_pcb_uuid':'1'*32,'source_schematic_uuid':'4'*32,'source_board_name':'source board',
                'copy_board_name':'source board copy','pcb_uuid':'2'*32,'schematic_uuid':'5'*32,
                'status':'active'}
        path=self.root/'local/drawing/gui-copies';path.mkdir(parents=True);(path/f'{cid}.json').write_text(json.dumps(record))
        self.client.list_sessions.return_value={'status':'ok','sessions':[{
            'session_id':'headless-session','backend':'cli','origin':'cli','headless':True,'status':'alive'}]}
        source_sha='9'*64
        pour_rows=[{'primitive_id':f'pour-{index}','layer':layer,'net':net,'current_fill_count':1,
                    'currently_filled_count':1,'instance_rebuild_supported':True,'fill_readback_supported':True}
                   for index,(layer,net) in enumerate(((1,'GND'),(2,'VCC')),start=1)]
        rebuild_results=0
        def action(name,_session,args,**_kwargs):
            nonlocal rebuild_results
            if name=='inspect_environment':
                return {'status':'observed','value':{'ok':True,'capabilities':{
                    'pcb_PrimitivePour.getAll':True,
                    'pcb_PrimitivePoured.getAll':True,'pcb_Document.beginCommandGroup':True,
                    'pcb_Document.commitCommandGroup':True,'pcb_Document.rollbackCommandGroup':True}}}
            if name=='inspect_copper':
                selected=[row for row in pour_rows if 'pour_id' not in args or row['primitive_id']==args['pour_id']]
                return {'status':'observed','value':{'ok':True,'editor_version':'4.1.100',
                    'source_sha256':source_sha,'non_pour_source_sha256':'7'*64,'batch_rebuild_supported':False,
                    'all_pours_instance_rebuild_supported':'pour_id' not in args,
                    'all_pours_fill_readback_supported':'pour_id' not in args,
                    'pour_outline_count':len(pour_rows),'inspected_pour_count':len(selected),
                    'enabled_copper_layers':[{'id':1},{'id':2},{'id':15},{'id':16}],
                    'enabled_internal_plane_layers':[],'pours':selected}}
            if name=='rebuild_one_copper_pour':
                rebuild_results+=1
                return {'status':'observed','value':{'ok':True,'status':'completed',
                'project_uuid':record['project_uuid'],'pcb_uuid':record['pcb_uuid'],
                'pour_id':args['pour_id'],'expected_layer':args['expected_layer'],'expected_net':args['expected_net'],
                'attempt_id':args['attempt_id'],'baseline_source_sha256':args['expected_source_sha256'],
                'source_sha256_before':args['expected_source_sha256'],'source_sha256_after':'8'*64,
                'expected_non_pour_sha256':'7'*64,'non_pour_source_sha256_before':'7'*64,
                'non_pour_source_sha256_after':'7'*64,'source_identity_stable':True,'copper_rebuilt':True,
                'command_group_id':f"group-{rebuild_results}",
                'fill_after':{'fill_count':1,'filled_count':1}}}
            if name=='drawing_state':return {'status':'observed','value':snapshot()}
            if name=='inspect_drc':return {'status':'observed','value':{'ok':True,'fresh_result':True,'native_check_passed':True,'failed_items':0}}
            if name=='inspect_ratlines':return {'status':'observed','value':{'ok':True,'unrouted_total':0,'routing_complete':True}}
            if name=='focus_working_copy':return {'status':'observed','value':{'ok':True,'project_uuid':record['project_uuid']}}
            return {'status':'observed','value':{'ok':True,'project_uuid':record['project_uuid']}}
        self.client.invoke_script.side_effect=action

        result=self.service.rebuild_copper(cid,record['pcb_uuid'])

        self.assertEqual(result['status'],'copper_rebuilt_checks_passed',result)
        self.assertEqual(result['final_pour_outline_count'],2)
        self.assertEqual(result['final_filled_region_count'],2)
        self.assertEqual(rebuild_results,2)
        attempt_files=list((self.root/'local/drawing/plans').glob('copper-*.attempt.json'))
        result_files=list((self.root/'local/drawing/plans').glob('copper-*.result.json'))
        self.assertEqual(len(attempt_files),2)
        self.assertEqual(len(result_files),2)
        self.assertTrue(result['drc_violations_zero'])
        self.assertTrue(result['unrouted_connections_zero'])

if __name__=='__main__':unittest.main()
