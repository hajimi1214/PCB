import json
import hashlib
from pathlib import Path
import tempfile
import unittest

from tools.eprj3_schematic_bindings import (
    Eprj3BindingError,
    _parse_document_groups,
    bind_source_footprints_into_schematic_project,
)


class Eprj3SchematicBindingsTests(unittest.TestCase):
    def test_native_history_replays_max_ticket_and_both_tombstone_encodings(self):
        rows = [
            _record("DOCHEAD", {"docType": "DEVICE", "uuid": "device-1", "client": "z"}, ticket=1),
            _record("META", {"title": "stale"}, id="META", ticket=1),
            _record("ATTR", {"value": "deleted"}, id="gone-bare", ticket=2),
            _record("ATTR", {"value": "deleted"}, id="gone-json", ticket=2),
            _record("DOCHEAD", {"docType": "DEVICE", "uuid": "device-1", "client": "a"}, ticket=5),
            _record("META", {"title": "current"}, id="META", ticket=5, firstTicket=1),
            _record("ATTR", "", id="gone-json", ticket=9),
        ]
        text = "\n".join(_serialize(row) for row in rows)
        text += '\n{"type":"ATTR","id":"gone-bare","ticket":9}|||\n'
        # A stale update can arrive later in the log; ticket order must still win.
        text += _serialize(_record("ATTR", {"value": "late stale"}, id="gone-bare", ticket=3))

        groups = _parse_groups_text(text)

        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["records"][0][1]["client"], "a")
        self.assertEqual(len(groups[0]["records"]), 2)
        header, body = groups[0]["records"][1]
        self.assertEqual(body, {"title": "current"})
        self.assertEqual(header["firstTicket"], 1)

    def test_native_history_equal_ticket_resolves_by_document_client(self):
        rows = [
            _record("DOCHEAD", {"docType": "DEVICE", "uuid": "device-1", "client": "a"}, ticket=1),
            _record("META", {"title": "winner"}, id="META", ticket=4),
            _record("DOCHEAD", {"docType": "DEVICE", "uuid": "device-1", "client": "z"}, ticket=1),
            _record("META", {"title": "loser"}, id="META", ticket=4),
        ]
        groups = _parse_groups_text("\n".join(_serialize(row) for row in rows))
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["records"][1][1]["title"], "winner")

    def test_native_history_rejects_ambiguous_same_ticket_and_client(self):
        rows = [
            _record("DOCHEAD", {"docType": "DEVICE", "uuid": "device-1", "client": "a"}, ticket=1),
            _record("META", {"title": "first"}, id="META", ticket=4),
            _record("META", {"title": "different"}, id="META", ticket=4),
        ]
        with self.assertRaisesRegex(Eprj3BindingError, "ambiguous equal ticket/client"):
            _parse_groups_text("\n".join(_serialize(row) for row in rows))

    def test_native_history_rejects_ambiguous_document_header(self):
        rows = [
            _record("DOCHEAD", {"docType": "DEVICE", "uuid": "device-1", "client": "a", "version": "first"}, ticket=1),
            _record("META", {"title": "same"}, id="META", ticket=4),
            _record("DOCHEAD", {"docType": "DEVICE", "uuid": "device-1", "client": "a", "version": "different"}, ticket=1),
            _record("META", {"title": "same"}, id="META", ticket=4),
        ]
        with self.assertRaisesRegex(Eprj3BindingError, "ambiguous document header"):
            _parse_groups_text("\n".join(_serialize(row) for row in rows))

    def test_native_history_rejects_missing_ticket_and_document_deletion(self):
        for row, message in (
            (_record("META", {}, id="META"), "ticket must be numeric"),
            (_record("DELETE_DOC", {}, id="delete", ticket=3), "document-deletion semantics"),
        ):
            rows = [
                _record("DOCHEAD", {"docType": "DEVICE", "uuid": "device-1"}, ticket=1),
                _record("META", {"title": "first"}, id="META", ticket=1),
                row,
            ]
            with self.subTest(row=row), self.assertRaisesRegex(Eprj3BindingError, message):
                _parse_groups_text("\n".join(_serialize(item) for item in rows))

    def test_snapshot_delimiters_inside_header_and_payload_are_not_split(self):
        rows = [
            _dochead("DEVICE", "device-1"),
            _record("META", {"title": "value||inside"}, id="header||inside"),
        ]
        groups = _parse_groups_text("\ufeff" + "\n".join(_serialize(row) for row in rows))
        self.assertEqual(groups[0]["records"][1][0]["id"], "header||inside")
        self.assertEqual(groups[0]["records"][1][1]["title"], "value||inside")

    def test_binding_reads_replayed_source_without_mutating_input_logs(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            schematic = root / "schematic.eprj3"
            source = root / "reference.eprj3"
            output = root / "bound.eprj3"
            _write_schematic_project(schematic)
            _write_reference_project(source)
            pcb_path = next(source.rglob("*.epcb2"))
            native_rows = []
            for index, line in enumerate(pcb_path.read_text(encoding="utf-8").splitlines(), start=1):
                header_text, body_text = line.split("||", 1)
                header, body = json.loads(header_text), json.loads(body_text[:-1])
                header["ticket"] = index
                header.setdefault("id", "META" if header["type"] == "META" else f"record-{index}")
                native_rows.append({"header": header, "body": body})
            native_rows.extend([
                _record("COMPONENT", {"attrs": {}}, id="deleted-component", ticket=100),
                _attribute("deleted-component", "Designator", "DELETED"),
                _record("COMPONENT", "", id="deleted-component", ticket=102),
            ])
            native_rows[-2]["header"].update({"id": "deleted-designator", "ticket": 101})
            pcb_path.write_text("\n".join(_serialize(row) for row in native_rows), encoding="utf-8")
            before = pcb_path.read_bytes()

            result = bind_source_footprints_into_schematic_project(
                schematic, source, output, pcb_excluded_nonphysical_designators=["J2"],
            )

            self.assertEqual(result["bound_component_count"], 1)
            self.assertEqual(pcb_path.read_bytes(), before)
            self.assertFalse(list(output.rglob("*.epcb2")))

    def test_reused_device_footprint_pair_uses_its_own_clone_after_another_pair(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            schematic_project = root / "schematic.eprj3"
            source_project = root / "reference.eprj3"
            output_project = root / "bound.eprj3"
            _write_reused_pair_projects(schematic_project, source_project)

            bind_source_footprints_into_schematic_project(
                schematic_project, source_project, output_project
            )

            groups = _parse_document_groups(next(output_project.rglob("*.esch2")))
            page = next(group for group in groups if group["doc_type"] == "SCH_PAGE")
            devices = {group["uuid"]: group for group in groups if group["doc_type"] == "DEVICE"}
            component_rows = _component_rows_by_reference(page)
            clones = {}
            for reference, source_device, footprint in (
                ("A", "device-1", "footprint-1"),
                ("B", "device-2", "footprint-2"),
                ("C", "device-1", "footprint-1"),
            ):
                component = component_rows[reference]
                expected_clone = hashlib.sha256(
                    f"eprj3-sch-footprint-binding-v1:{source_device}:{footprint}".encode("utf-8")
                ).hexdigest()[:16]
                self.assertEqual(component["attrs"]["Device"], expected_clone)
                self.assertEqual(component["attrs"]["Footprint"], footprint)
                device_meta = next(body for header, body in devices[expected_clone]["records"]
                                   if header.get("type") == "META")
                self.assertEqual(device_meta["attributes"]["Footprint"], footprint)
                clones[reference] = expected_clone
            self.assertEqual(clones["A"], clones["C"])
            self.assertNotEqual(clones["A"], clones["B"])

    def test_exact_binding_copies_libraries_without_source_pcb_document(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            schematic_project = root / "schematic.eprj3"
            source_project = root / "reference.eprj3"
            output_project = root / "bound.eprj3"
            _write_schematic_project(schematic_project)
            _write_reference_project(source_project)

            result = bind_source_footprints_into_schematic_project(
                schematic_project,
                source_project,
                output_project,
                pcb_excluded_nonphysical_designators=["J2"],
            )

            self.assertEqual(result["bound_component_count"], 1)
            self.assertEqual(result["bound_device_document_count"], 1)
            self.assertEqual(result["embedded_footprint_document_count"], 1)
            self.assertFalse(result["reference_pcb_geometry_copied"])
            self.assertEqual(result["schematic_only_components_without_source_board_geometry"], ["J2"])
            self.assertEqual(result["nonphysical_symbols_excluded_from_pcb"], ["J2"])
            self.assertEqual(result["source_schematic_component_count"], 2)
            self.assertEqual(result["expected_physical_board_component_count"], 1)
            self.assertFalse(list(output_project.rglob("*.epcb2")))

            output_schematic = next(output_project.rglob("*.esch2"))
            groups = _parse_document_groups(output_schematic)
            group_types = [group["doc_type"] for group in groups]
            self.assertEqual(group_types.count("FOOTPRINT"), 1)
            self.assertEqual(group_types.count("DEVICE"), 3)
            page_group = next(group for group in groups if group["doc_type"] == "SCH_PAGE")
            component_ids_by_reference = {
                body["parentId"]: body["value"]
                for header, body in page_group["records"]
                if header.get("type") == "ATTR" and body.get("key") == "Designator"
            }
            component_ids_by_reference = {
                reference: component_id
                for component_id, reference in component_ids_by_reference.items()
            }
            components = {
                header["id"]: body
                for header, body in page_group["records"]
                if header.get("type") == "COMPONENT"
            }
            bound_attrs = components[component_ids_by_reference["J1"]]["attrs"]
            expected_device_uuid = hashlib.sha256(
                b"eprj3-sch-footprint-binding-v1:device-1:footprint-1"
            ).hexdigest()[:16]
            self.assertEqual(json.loads(bound_attrs["DeviceName"])["uuid"], expected_device_uuid)
            self.assertEqual(json.loads(bound_attrs["FootprintName"])["uuid"], "footprint-1")
            j2_id = component_ids_by_reference["J2"]
            j2_conversion = [body["value"] for header, body in page_group["records"]
                if header.get("type") == "ATTR" and body.get("parentId") == j2_id and
                body.get("key") == "Convert to PCB"]
            self.assertEqual(j2_conversion, ["no"])

    def test_convertible_no_footprint_symbol_requires_explicit_nonphysical_evidence(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            schematic_project = root / "schematic.eprj3"
            source_project = root / "reference.eprj3"
            output_project = root / "bound.eprj3"
            _write_schematic_project(schematic_project)
            _write_reference_project(source_project)

            with self.assertRaisesRegex(Eprj3BindingError, "explicitly verify it as a nonphysical"):
                bind_source_footprints_into_schematic_project(
                    schematic_project, source_project, output_project
                )

            self.assertFalse(output_project.exists())

    def test_nonphysical_exclusion_rejects_symbols_with_pins(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            schematic_project = root / "schematic.eprj3"
            source_project = root / "reference.eprj3"
            output_project = root / "bound.eprj3"
            _write_schematic_project(schematic_project, nonphysical_symbol_has_pin=True)
            _write_reference_project(source_project)

            with self.assertRaisesRegex(Eprj3BindingError, "electrical Symbol Pins"):
                bind_source_footprints_into_schematic_project(
                    schematic_project,
                    source_project,
                    output_project,
                    pcb_excluded_nonphysical_designators=["J2"],
                )

            self.assertFalse(output_project.exists())

    def test_explicit_nonphysical_allowlist_overrides_implicit_convert_yes_default(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            schematic_project = root / "schematic.eprj3"
            source_project = root / "reference.eprj3"
            output_project = root / "bound.eprj3"
            _write_schematic_project(schematic_project, omit_nonphysical_convert_attribute=True)
            _write_reference_project(source_project)

            result = bind_source_footprints_into_schematic_project(
                schematic_project,
                source_project,
                output_project,
                pcb_excluded_nonphysical_designators=["J2"],
            )

            output_schematic = next(output_project.rglob("*.esch2"))
            page_group = next(group for group in _parse_document_groups(output_schematic)
                              if group["doc_type"] == "SCH_PAGE")
            j2_component_id = next(
                body["parentId"] for header, body in page_group["records"]
                if header.get("type") == "ATTR" and body.get("key") == "Designator" and body.get("value") == "J2"
            )
            conversion = [body["value"] for header, body in page_group["records"]
                if header.get("type") == "ATTR" and body.get("parentId") == j2_component_id and
                body.get("key") == "Convert to PCB"]
            self.assertEqual(conversion, ["no"])
            self.assertEqual(result["expected_physical_board_component_count"], 1)

    def test_output_nested_in_input_is_rejected_before_copying(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            schematic_project = root / "schematic.eprj3"
            source_project = root / "reference.eprj3"
            _write_schematic_project(schematic_project)
            _write_reference_project(source_project)
            nested_output = schematic_project / "nested-output.eprj3"

            with self.assertRaisesRegex(Eprj3BindingError, "must not be nested"):
                bind_source_footprints_into_schematic_project(
                    schematic_project, source_project, nested_output
                )

            self.assertFalse(nested_output.exists())


def _write_schematic_project(
    project_root: Path,
    nonphysical_symbol_has_pin: bool = False,
    omit_nonphysical_convert_attribute: bool = False,
) -> None:
    page = [
        _dochead("SYMBOL", "symbol-1"),
        _record("META", {"title": "ConnectorSymbol", "attributes": {}}),
        _dochead("SYMBOL", "symbol-2"),
        _record("META", {"title": "NonphysicalSymbol", "attributes": {}}),
    ]
    if nonphysical_symbol_has_pin:
        page.append(_record("PIN", {"number": "1"}, id="nonphysical-pin"))
    page.extend([
        _dochead("DEVICE", "device-1"),
        _record("META", {"title": "ConnectorDevice", "attributes": {"Symbol": "symbol-1"}}),
        _dochead("DEVICE", "device-2"),
        _record("META", {"title": "NoFootprintDevice", "attributes": {"Symbol": "symbol-2"}}),
    ])
    page.extend([
        _dochead("SCH_PAGE", "sch-page-1"),
        _component("component-1", "J1", "device-1", "Connector_1x02"),
        _attribute("component-1", "Designator", "J1"),
        _attribute("component-1", "Device", "device-1"),
        _attribute("component-1", "Footprint", ""),
        _component("component-2", "J2", "device-2", None),
        _attribute("component-2", "Designator", "J2"),
        _attribute("component-2", "Device", "device-2"),
    ])
    if not omit_nonphysical_convert_attribute:
        page.append(_attribute("component-2", "Convert to PCB", "yes"))
    _write_project(project_root, pcb_uuid=None, schematic_records=page)


def _write_reused_pair_projects(schematic_root: Path, source_root: Path) -> None:
    schematic_records = [
        _dochead("SYMBOL", "symbol-1"), _record("META", {"title": "Symbol 1", "attributes": {}}),
        _dochead("SYMBOL", "symbol-2"), _record("META", {"title": "Symbol 2", "attributes": {}}),
        _dochead("DEVICE", "device-1"), _record("META", {"title": "Device 1", "attributes": {"Symbol": "symbol-1"}}),
        _dochead("DEVICE", "device-2"), _record("META", {"title": "Device 2", "attributes": {"Symbol": "symbol-2"}}),
        _dochead("SCH_PAGE", "sch-page-1"),
    ]
    source_records = [
        _dochead("DEVICE", "source-device-1"),
        _record("META", {"title": "Source Device 1", "attributes": {"Footprint": "footprint-1"}}),
        _dochead("DEVICE", "source-device-2"),
        _record("META", {"title": "Source Device 2", "attributes": {"Footprint": "footprint-2"}}),
        _dochead("FOOTPRINT", "footprint-1"), _record("META", {"title": "FP1", "attributes": {}}),
        _dochead("FOOTPRINT", "footprint-2"), _record("META", {"title": "FP2", "attributes": {}}),
        _dochead("PCB", "pcb-1"),
    ]
    for index, (reference, schematic_device, source_device, footprint_name, footprint_uuid) in enumerate((
        ("A", "device-1", "source-device-1", "FP1", "footprint-1"),
        ("B", "device-2", "source-device-2", "FP2", "footprint-2"),
        ("C", "device-1", "source-device-1", "FP1", "footprint-1"),
    ), start=1):
        component_id = f"sch-component-{reference}"
        schematic_records.extend([
            _component(component_id, reference, schematic_device, footprint_name),
            _attribute(component_id, "Designator", reference),
            _attribute(component_id, "Device", schematic_device),
            _attribute(component_id, "Footprint", ""),
            _attribute(component_id, "Convert to PCB", "yes"),
        ])
        pcb_component_id = f"pcb-component-{reference}"
        source_records.extend([
            _record("COMPONENT", {"attrs": {}}, id=pcb_component_id),
            _attribute(pcb_component_id, "Designator", reference),
            _attribute(pcb_component_id, "Device", source_device),
            _attribute(pcb_component_id, "Footprint", footprint_uuid),
        ])
    _write_project(schematic_root, pcb_uuid=None, schematic_records=schematic_records)
    _write_project(source_root, pcb_uuid="pcb-1", schematic_records=source_records)


def _component_rows_by_reference(page_group: dict) -> dict[str, dict]:
    components = {
        header.get("id"): body
        for header, body in page_group["records"]
        if header.get("type") == "COMPONENT"
    }
    attributes = {}
    for header, body in page_group["records"]:
        if header.get("type") == "ATTR":
            attributes.setdefault(body.get("parentId"), {})[body.get("key")] = body.get("value")
    return {
        values.get("Designator"): {"body": components[component_id], "attrs": values}
        for component_id, values in attributes.items()
        if component_id in components and values.get("Designator")
    }


def _parse_groups_text(text: str) -> list[dict]:
    with tempfile.TemporaryDirectory() as temporary_directory:
        path = Path(temporary_directory) / "fixture.esch2"
        path.write_text(text, encoding="utf-8")
        return _parse_document_groups(path)


def _write_reference_project(project_root: Path) -> None:
    records = [
        _dochead("DEVICE", "source-device-1"),
        _record("META", {"title": "ReferenceDevice", "attributes": {"Footprint": "footprint-1"}}),
        _dochead("FOOTPRINT", "footprint-1"),
        _record("META", {"title": "Connector_1x02", "attributes": {}}),
        _dochead("PCB", "pcb-1"),
        _record("COMPONENT", {"attrs": {}}, id="pcb-component-1"),
        _attribute("pcb-component-1", "Designator", "J1"),
        _attribute("pcb-component-1", "Device", "source-device-1"),
        _attribute("pcb-component-1", "Footprint", "footprint-1"),
        _record("TRACK", {"x1": 1, "y1": 2, "x2": 3, "y2": 4}),
    ]
    _write_project(project_root, pcb_uuid="pcb-1", schematic_records=records)


def _write_project(project_root: Path, pcb_uuid: str | None, schematic_records: list[dict]) -> None:
    project_root.mkdir(parents=True)
    schematic_uuid = "sch-1"
    profile = {
        "pcbs": {pcb_uuid: {}} if pcb_uuid else {},
        "schematics": {schematic_uuid: {}},
    }
    (project_root / "project.eprj3").write_text(
        json.dumps({"profile": profile}), encoding="utf-8"
    )
    sch_path = project_root / "sch" / "project.esch2"
    sch_path.parent.mkdir(parents=True)
    sch_path.write_text("\n".join(_serialize(row) for row in schematic_records) + "\n", encoding="utf-8")
    if pcb_uuid:
        pcb_path = project_root / "pcb" / "project.epcb2"
        pcb_path.parent.mkdir(parents=True)
        pcb_path.write_text("\n".join(_serialize(row) for row in schematic_records) + "\n", encoding="utf-8")


def _dochead(doc_type: str, uuid: str) -> dict:
    return _record("DOCHEAD", {"docType": doc_type, "uuid": uuid})


def _component(component_id: str, reference: str, device_uuid: str, footprint_name: str | None) -> dict:
    attrs = {
        "DeviceName": json.dumps({"uuid": device_uuid, "name": "Device"}),
    }
    if footprint_name:
        attrs["FootprintName"] = json.dumps({"uuid": "", "name": footprint_name})
    return _record("COMPONENT", {"attrs": attrs}, id=component_id)


def _attribute(parent_id: str, key: str, value: str) -> dict:
    return _record("ATTR", {"parentId": parent_id, "key": key, "value": value})


def _record(record_type: str, body: dict, **header_fields: str) -> dict:
    return {"header": {"type": record_type, **header_fields}, "body": body}


def _serialize(record: dict) -> str:
    return (
        json.dumps(record["header"], separators=(",", ":"))
        + "||"
        + json.dumps(record["body"], separators=(",", ":"))
        + "|"
    )


if __name__ == "__main__":
    unittest.main()
