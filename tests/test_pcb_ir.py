import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))

from pcb_ir import EvidenceStatus, canonical_json_bytes, canonical_sha256, decode_ir_artifact, to_jsonable, validate_ir
from pcb_ir_adapters import (
    AdapterError,
    Epro2Adapter,
    JlcProNetlistAdapter,
    compare_board_to_jlc_netlist,
    compare_schematic_to_pcb,
    summarize_ir,
)


def _record(header, body):
    return json.dumps(header, separators=(",", ":")) + "||" + json.dumps(body, separators=(",", ":")) + "|"


def _head(doc_type, uuid):
    return _record({"type": "DOCHEAD", "ticket": 1},
                   {"docType": doc_type, "uuid": uuid, "client": "fixture"})


def _row(record_type, record_id, ticket, body):
    return _record({"type": record_type, "id": record_id, "ticket": ticket}, body)


def _make_board_archive(root, *, duplicate_pad=False, document_delete=False,
                        pin_without_pad=False, explicit_no_connect_without_pad=False,
                        connect_no_connect_pin=False, co_locate_no_connect_pin=False):
    rows = []

    def append(row):
        rows.append(row)

    for symbol_uuid, part_id in (("symbol-u1", "U1.1"), ("symbol-r1", "R1.1")):
        append(_head("SYMBOL", symbol_uuid))
        append(_row("META", "META", 2, {"title": symbol_uuid}))
        append(_row("PART", part_id, 3, {"title": part_id}))
        pin_rows = [("1", 0, 0), ("2", 0, 100)]
        if pin_without_pad and symbol_uuid == "symbol-u1":
            pin_rows.append(("3", 0, 200))
        for number, x, y in pin_rows:
            pin_id = f"{symbol_uuid}-pin-{number}"
            append(_row("PIN", pin_id, 4 + int(number),
                        {"partId": part_id, "x": x, "y": y, "rotation": 0, "display": True}))
            append(_row("ATTR", f"{pin_id}-number", 10 + int(number),
                        {"parentId": pin_id, "key": "Pin Number", "value": number}))
            append(_row("ATTR", f"{pin_id}-name", 20 + int(number),
                        {"parentId": pin_id, "key": "Pin Name", "value": f"PIN{number}"}))
            if number == "3" and explicit_no_connect_without_pad:
                append(_row("ATTR", f"{pin_id}-no-connect", 30 + int(number),
                            {"parentId": pin_id, "key": "NO_CONNECT", "value": "yes"}))

    for device_uuid, symbol_uuid, footprint_uuid in (
        ("device-u1", "symbol-u1", "footprint-u1"),
        ("device-r1", "symbol-r1", "footprint-r1"),
    ):
        append(_head("DEVICE", device_uuid))
        append(_row("META", "META", 2, {"title": device_uuid,
                                         "attributes": {"Symbol": symbol_uuid,
                                                        "Footprint": footprint_uuid}}))
        append(_head("FOOTPRINT", footprint_uuid))
        append(_row("META", "META", 2, {"title": footprint_uuid}))
        pads = [("pad1", "1", 0, 0), ("pad2", "2", 0, 100)]
        if duplicate_pad and device_uuid == "device-u1":
            pads.append(("pad1-duplicate", "1", 10, 0))
        for index, (pad_id, number, x, y) in enumerate(pads, start=3):
            append(_row("PAD", pad_id, index,
                        {"num": number, "centerX": x, "centerY": y,
                         "padType": "SMD", "defaultPad": {"width": 20, "height": 20}}))

    append(_head("BOARD", "board-u1"))
    append(_row("META", "META", 2, {"title": "Fixture Board"}))
    append(_head("SCH", "schematic-u1"))
    append(_row("META", "META", 2, {"title": "Fixture Schematic", "board": "board-u1"}))
    append(_head("SCH_PAGE", "page-u1"))
    append(_row("META", "META", 2, {"title": "P1", "schematic": "schematic-u1"}))

    r1_x, r1_y = (100, 300) if co_locate_no_connect_pin else (300, 100)
    for reference, component_id, part_id, device_uuid, x, y in (
        ("U1", "sch-u1", "U1.1", "device-u1", 100, 100),
        ("R1", "sch-r1", "R1.1", "device-r1", r1_x, r1_y),
    ):
        append(_row("COMPONENT", component_id, 3,
                    {"partId": part_id, "x": x, "y": y, "rotation": 0, "isMirror": False,
                     "attrs": {}, "locked": False}))
        append(_row("ATTR", f"{component_id}-symbol", 4,
                    {"parentId": component_id, "key": "Symbol",
                     "value": "symbol-u1" if reference == "U1" else "symbol-r1"}))
        append(_row("ATTR", f"{component_id}-device", 5,
                    {"parentId": component_id, "key": "Device", "value": device_uuid}))
        append(_row("ATTR", f"{component_id}-ref", 6,
                    {"parentId": component_id, "key": "Designator", "value": reference}))
        append(_row("ATTR", f"{component_id}-unique", 7,
                    {"parentId": component_id, "key": "Unique ID", "value": f"unique-{reference}"}))

    for wire_id, y in (("wire-net-a", 100), ("wire-net-b", 200)):
        append(_row("WIRE", wire_id, 8, {"groupId": "", "locked": False, "zIndex": 1}))
        append(_row("LINE", f"{wire_id}-segment", 9,
                    {"lineGroup": wire_id, "startX": 100, "startY": y,
                     "endX": 300, "endY": y, "yAxisDirection": "up"}))
    if connect_no_connect_pin:
        append(_row("WIRE", "wire-contradicted-no-connect", 11,
                    {"groupId": "", "locked": False, "zIndex": 1}))
        append(_row("LINE", "wire-contradicted-no-connect-segment", 12,
                    {"lineGroup": "wire-contradicted-no-connect", "startX": 100, "startY": 300,
                     "endX": 150, "endY": 300, "yAxisDirection": "up"}))

    append(_head("PCB", "pcb-u1"))
    append(_row("META", "META", 2, {"title": "Fixture PCB", "board": "board-u1"}))
    for layer_id, layer_type, name in ((1, "TOP", "Top"), (2, "BOTTOM", "Bottom"),
                                       (15, "SIGNAL", "Inner1"), (16, "SIGNAL", "Inner2")):
        append(_row("LAYER", json.dumps(["LAYER", layer_id]), 3 + layer_id,
                    {"layerType": layer_type, "layerName": name, "use": True}))
    append(_row("NET", '["NET","NET_A"]', 30, {}))
    append(_row("NET", '["NET","NET_B"]', 31, {}))
    for reference, component_id, device_uuid, x in (
        ("U1", "pcb-u1", "device-u1", 1000),
        ("R1", "pcb-r1", "device-r1", 1200),
    ):
        append(_row("COMPONENT", component_id, 40,
                    {"x": x, "y": 1000, "angle": 0, "layerId": 1, "locked": False,
                     "attrs": {"DeviceName": json.dumps({"uuid": device_uuid, "name": device_uuid})}}))
        append(_row("ATTR", f"{component_id}-ref", 41,
                    {"parentId": component_id, "key": "Designator", "value": reference}))
    pad_rows = [("pcb-u1", "1", "pad1", "NET_A"),
                ("pcb-u1", "2", "pad2", "NET_B"),
                ("pcb-r1", "1", "pad1", "NET_A"),
                ("pcb-r1", "2", "pad2", "NET_B")]
    if duplicate_pad:
        pad_rows.append(("pcb-u1", "1", "pad1-duplicate", "NET_A"))
    for index, (component_id, number, pad_id, net) in enumerate(pad_rows, start=50):
        identifier = json.dumps(["PAD_NET", component_id, number, pad_id])
        append(_row("PAD_NET", identifier, index, {"padNet": net}))
    append(_row("LINE", "trace-u1-1-to-r1-1", 80,
                {"netName": "NET_A", "layerId": 1, "startX": 100, "startY": 100,
                 "endX": 1200, "endY": 100, "width": 4, "locked": False}))
    append(_row("VIA", "via-1", 81,
                {"netName": "NET_A", "layerId": 1, "centerX": 1000, "centerY": 1000,
                 "holeDiameter": 10, "viaDiameter": 18, "viaType": "NORMAL"}))
    append(_row("POLY", "untyped-region", 82,
                {"netName": "", "layerId": 12, "path": ["R", 100, 200, 30, 40, 0, 0]}))
    append(_row("RULE", "native-rule-1", 89,
                {"ruleState": "enabled", "ruleContext": {"vendorRule": "opaque"}}))
    append(_row("CUSTOM_RULE_SEMANTICS", "opaque-rule", 90, {"futureRule": {"nested": [1, 2, 3]}}))
    if document_delete:
        append(_row("DELETE_DOC", "ignored-delete-id", 91, {"isDelete": True}))

    path = root / "fixture.epro2"
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("project2.json", json.dumps({"title": "fixture", "editorVersion": "4.1.100"}))
        archive.writestr("fixture.epru", "\n".join(rows) + "\n")
    return path


class PcbIrAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_epro2_conversion_preserves_records_and_resolves_board_relations(self):
        archive = _make_board_archive(self.root)
        project = Epro2Adapter().read(archive)
        board = project.boards[0]
        self.assertEqual(project.audit.status.value, "pass")
        self.assertEqual(project.audit.source_record_count, project.audit.preserved_record_count)
        self.assertEqual(project.audit.record_reference_only_count, 0)
        self.assertEqual(project.native_payload_sha256, canonical_sha256(project.native_payload))
        self.assertEqual(len(project.verification_results), 1)
        self.assertTrue(project.boards[0].constraints)
        self.assertGreater(project.audit.opaque_record_count, 0)
        self.assertEqual(board.schematic_uuid, "schematic-u1")
        self.assertEqual(len(board.pads), 4)
        self.assertEqual(len(board.pin_pad_bindings), 4)
        self.assertEqual(board.constraints[0].constraint_class, "unknown")
        self.assertEqual(board.constraints[0].applicability_status, EvidenceStatus.UNKNOWN)
        self.assertEqual(compare_schematic_to_pcb(project, board.uuid)["status"], "partial")
        serialized = canonical_json_bytes(project)
        self.assertEqual(json.loads(serialized)["source_sha256"], project.source_sha256)
        envelope = canonical_json_bytes({"artifact_format": "pcb-ir", "artifact_version": 1,
                                          "ir_sha256": hashlib.sha256(serialized).hexdigest(),
                                          "ir": json.loads(serialized)})
        restored = decode_ir_artifact(envelope)
        self.assertEqual(canonical_json_bytes(restored), serialized)
        tampered = json.loads(envelope)
        tampered["ir"]["title"] = "tampered"
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            decode_ir_artifact(json.dumps(tampered).encode("utf-8"))
        line = next(item for item in board.geometry if item.kind == "LINE")
        self.assertEqual(line.semantic_status, EvidenceStatus.DERIVED)
        self.assertEqual(line.geometry["start"].x.to("mil").value, 100)
        self.assertEqual(line.geometry["width"].to("mil").value, 4)
        via = next(item for item in board.geometry if item.kind == "VIA")
        self.assertEqual(via.geometry["hole_diameter"].to("mil").value, 10)
        region = next(item for item in board.geometry if item.kind == "POLY")
        self.assertEqual(region.semantic_status, EvidenceStatus.UNKNOWN)
        raw_records = [record for document in project.native_documents for record in document.records]
        opaque = next(record for record in raw_records if record.record_type == "CUSTOM_RULE_SEMANTICS")
        self.assertEqual(opaque.body["futureRule"]["nested"], [1, 2, 3])
        self.assertNotIn("path", project.native_payload["source"])
        self.assertFalse(validate_ir(project))

    def test_explicit_no_connect_pin_without_a_footprint_pad_is_preserved(self):
        project = Epro2Adapter().read(_make_board_archive(
            self.root, pin_without_pad=True, explicit_no_connect_without_pad=True
        ))
        board = project.boards[0]
        no_connect_pins = [
            pin for schematic in project.schematics for page in schematic.pages
            for pin in page.pins
            if pin.reference == "U1" and pin.number == "3"
        ]

        self.assertEqual(len(no_connect_pins), 1)
        self.assertTrue(no_connect_pins[0].explicit_no_connect)
        self.assertEqual(no_connect_pins[0].connection_status, EvidenceStatus.OBSERVED)
        self.assertIsNotNone(no_connect_pins[0].no_connect_evidence)
        self.assertFalse(any(
            binding.reference == "U1" and binding.pin_number == "3"
            for binding in board.pin_pad_bindings
        ))
        self.assertFalse(validate_ir(project))

    def test_explicit_no_connect_marker_requires_source_bound_attribute_evidence(self):
        from dataclasses import replace

        project = Epro2Adapter().read(_make_board_archive(
            self.root, pin_without_pad=True, explicit_no_connect_without_pad=True
        ))
        schematics = list(project.schematics)
        schematic = schematics[0]
        pages = list(schematic.pages)
        page = pages[0]
        pins = tuple(
            replace(pin, no_connect_evidence=None) if pin.reference == "U1" and pin.number == "3" else pin
            for pin in page.pins
        )
        pages[0] = replace(page, pins=pins)
        schematics[0] = replace(schematic, pages=tuple(pages))
        changed = replace(project, schematics=tuple(schematics))

        diagnostics = validate_ir(changed)

        self.assertTrue(any(
            item.code == "explicit_no_connect_evidence_missing" and item.entity_id == "symbol-u1-pin-3"
            for item in diagnostics
        ))

    def test_unmarked_schematic_pin_without_a_footprint_pad_remains_a_structural_error(self):
        with self.assertRaisesRegex(AdapterError, "IR structural validation failed"):
            Epro2Adapter().read(_make_board_archive(
                self.root, pin_without_pad=True
            ))

    def test_explicit_no_connect_pin_connected_to_wire_is_a_structural_error(self):
        with self.assertRaisesRegex(AdapterError, "IR structural validation failed"):
            Epro2Adapter().read(_make_board_archive(
                self.root,
                pin_without_pad=True,
                explicit_no_connect_without_pad=True,
                co_locate_no_connect_pin=True,
            ))

    def test_explicit_no_connect_pin_sharing_an_anchor_with_another_pin_is_a_structural_error(self):
        with self.assertRaisesRegex(AdapterError, "IR structural validation failed"):
            Epro2Adapter().read(_make_board_archive(
                self.root,
                pin_without_pad=True,
                explicit_no_connect_without_pad=True,
                connect_no_connect_pin=True,
            ))

    def test_unsupported_document_deletion_is_preserved_and_audited(self):
        project = Epro2Adapter().read(_make_board_archive(self.root, document_delete=True))
        deletion = [record for document in project.native_documents for record in document.records
                    if record.record_type == "DELETE_DOC"]
        self.assertEqual(len(deletion), 1)
        self.assertEqual(project.audit.unsupported_deletion_count, 1)
        self.assertEqual(project.audit.status.value, "pass")
        self.assertEqual(project.audit.source_record_count, project.audit.preserved_record_count)

    def test_duplicate_physical_pad_numbers_remain_distinct(self):
        archive = _make_board_archive(self.root, duplicate_pad=True)
        project = Epro2Adapter().read(archive)
        board = project.boards[0]
        duplicates = [pad for pad in board.pads if pad.reference == "U1" and pad.logical_number == "1"]
        self.assertEqual(len(duplicates), 2)
        self.assertEqual(len({pad.id for pad in duplicates}), 2)
        self.assertEqual(sum(binding.reference == "U1" and binding.pin_number == "1"
                             for binding in board.pin_pad_bindings), 2)
        self.assertEqual(compare_schematic_to_pcb(project, board.uuid)["status"], "partial")

    def test_jlc_native_netlist_adapter_compares_physical_pad_multisets(self):
        archive = _make_board_archive(self.root, duplicate_pad=True)
        project = Epro2Adapter().read(archive)
        components = {}
        for reference, component_id, nets in (
            ("U1", "native-u1", [("1", "NET_A"), ("1", "NET_A"), ("2", "NET_B")]),
            ("R1", "native-r1", [("1", "NET_A"), ("2", "NET_B")]),
        ):
            components[component_id] = {
                "props": {"Designator": reference},
                "pinInfoMap": {f"physical-{index}": {"number": number, "net": net}
                               for index, (number, net) in enumerate(nets)},
            }
        native_bytes = json.dumps({"version": "2.0.0", "projectId": "native-project",
                                   "components": components}).encode("utf-8")
        native = JlcProNetlistAdapter().read(native_bytes)
        comparison = compare_board_to_jlc_netlist(project.boards[0], project.source_sha256, native)
        self.assertEqual(comparison.status.value, "pass")
        self.assertEqual(comparison.source_pad_instances, 5)
        self.assertEqual(comparison.native_pad_instances, 5)
        components["native-u1"]["pinInfoMap"]["physical-0"]["net"] = "WRONG"
        changed = JlcProNetlistAdapter().read(json.dumps({"version": "2.0.0", "components": components}).encode())
        failed = compare_board_to_jlc_netlist(project.boards[0], project.source_sha256, changed)
        self.assertEqual(failed.status.value, "fail")
        self.assertGreater(failed.missing_instances + failed.extra_instances, 0)

    def test_jlc_native_netlist_rejects_malformed_physical_pin_records(self):
        data = {"version": "2.0.0", "components": {"c1": {"props": {"Designator": "U1"},
                                                                  "pinInfoMap": {"p1": {"net": "N1"}}}}}
        with self.assertRaises(AdapterError):
            JlcProNetlistAdapter().read(json.dumps(data).encode("utf-8"))


if __name__ == "__main__":
    unittest.main()
