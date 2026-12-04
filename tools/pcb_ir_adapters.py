"""Format adapters between native EDA documents and the shared PCB IR."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
from typing import Any, Iterable, Mapping

from pcb_ir import (
    Board, BoardLayer, ConstraintReference, ConversionAudit, Coordinate2D, Device, Diagnostic,
    DiagnosticLevel, EvidenceRef, EvidenceStatus, Footprint, FootprintPad, GeometryPrimitive,
    IR_SCHEMA_VERSION, LibraryPart, NativeDocument, NativeNetlistSnapshot, NativeRecord, NativeRuleRecord,
    NetlistComparison, PadNetFact, PcbComponent, PcbNet, PhysicalPad, PinPadBinding, Pose2D, ProjectIR, Quantity,
    Schematic, SchematicComponent, SchematicEndpoint, SchematicNet, SchematicPage,
    SchematicPin, ValidationStatus, VerificationResult, WireSegment, canonical_json_bytes,
    source_ref, validate_ir,
)


class AdapterError(ValueError):
    pass


def _decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        result = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return result if result.is_finite() else None


def _coord(value_x: Any, value_y: Any, source_unit: str, frame: str,
           status: EvidenceStatus = EvidenceStatus.OBSERVED) -> Coordinate2D | None:
    x, y = _decimal(value_x), _decimal(value_y)
    if x is None or y is None:
        return None
    return Coordinate2D(
        x=_length_to_mm(x, source_unit),
        y=_length_to_mm(y, source_unit),
        frame_id=frame,
        status=status,
    )


def _length_to_mm(value: Decimal, source_unit: str) -> Any:
    from pcb_ir import Quantity
    return Quantity.create(value, source_unit).to("mm")


def _evidence(source_sha256: str, raw: Mapping[str, Any] | None, *, doc_type: str | None = None,
              doc_uuid: str | None = None, record_type: str | None = None,
              record_id: Any = None, ticket: int | float | None = None) -> EvidenceRef:
    row = raw if isinstance(raw, Mapping) else {}
    return EvidenceRef(
        artifact_sha256=source_sha256,
        archive_member=row.get("archive_member"),
        line=row.get("line"),
        document_type=doc_type or row.get("doc_type"),
        document_uuid=doc_uuid or row.get("doc_uuid"),
        record_type=record_type or row.get("type"),
        record_id=str(record_id) if record_id is not None else None,
        ticket=ticket if ticket is not None else row.get("ticket"),
    )


def _attribute_map(records: Iterable[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = defaultdict(dict)
    for record in records:
        body = record.get("body")
        if not isinstance(body, Mapping):
            continue
        parent_id, key = body.get("parentId"), body.get("key")
        if isinstance(parent_id, str) and isinstance(key, str):
            result[parent_id][key] = body.get("value")
    return result


def _symbol_library(model: Mapping[str, Any], source_sha256: str) -> tuple[LibraryPart, ...]:
    result: list[LibraryPart] = []
    for symbol in model.get("libraries", {}).get("symbols", {}).values():
        doc_uuid = str(symbol.get("uuid"))
        record_groups = symbol.get("records_by_type", {})
        attrs = _attribute_map(record_groups.get("ATTR", []))
        pins: list[SchematicPin] = []
        for record in record_groups.get("PIN", []):
            body = record.get("body", {})
            pin_attrs = attrs.get(str(record.get("id")), {})
            pin_part = str(body.get("partId") or "")
            explicit_no_connect = _is_true_flag(pin_attrs.get("NO_CONNECT"))
            no_connect_record = next((item for item in record_groups.get("ATTR", [])
                                      if (item.get("body") or {}).get("parentId") == record.get("id")
                                      and (item.get("body") or {}).get("key") == "NO_CONNECT"), None)
            evidence = _evidence(source_sha256, record.get("evidence"), doc_type="SYMBOL",
                                 doc_uuid=doc_uuid, record_type="PIN", record_id=record.get("id"),
                                 ticket=record.get("ticket"))
            pins.append(SchematicPin(
                id=str(record.get("id") or ""), component_id="", reference=None,
                part_id=pin_part,
                number=_text(pin_attrs.get("Pin Number", body.get("number"))),
                name=_text(pin_attrs.get("Pin Name", body.get("name"))),
                electrical_type=_text(pin_attrs.get("Pin Type", body.get("pinType"))),
                local_position=_coord(body.get("x"), body.get("y"), "10mil", f"symbol:{doc_uuid}"),
                page_position=None,
                local_rotation_degrees=_decimal(body.get("rotation")),
                connection_status=EvidenceStatus.UNKNOWN,
                evidence=evidence,
                explicit_no_connect=explicit_no_connect,
                no_connect_evidence=(
                    _evidence(source_sha256, no_connect_record.get("evidence"), doc_type="SYMBOL",
                              doc_uuid=doc_uuid, record_type="ATTR", record_id=no_connect_record.get("id"),
                              ticket=no_connect_record.get("ticket"))
                    if explicit_no_connect and no_connect_record is not None else None
                ),
            ))
        parts = tuple({"id": row.get("id"), "body": row.get("body"), "evidence": row.get("evidence")}
                      for row in record_groups.get("PART", []))
        native = _native_document_lookup(model, "SYMBOL", doc_uuid)
        if native is None:
            continue
        result.append(LibraryPart(doc_uuid, _text((symbol.get("meta") or {}).get("title")), parts,
                                  tuple(pins), native))
    return tuple(result)


def _device_library(model: Mapping[str, Any]) -> tuple[Device, ...]:
    result: list[Device] = []
    for device in model.get("libraries", {}).get("devices", {}).values():
        meta = device.get("meta") or {}
        attrs = meta.get("attributes") if isinstance(meta.get("attributes"), Mapping) else {}
        native = _native_document_lookup(model, "DEVICE", str(device.get("uuid")))
        if native is None:
            continue
        result.append(Device(
            uuid=str(device.get("uuid")), title=_text(meta.get("title")),
            symbol_uuid=_text(attrs.get("Symbol")),
            default_footprint_uuid=_text(attrs.get("Footprint")),
            attributes=dict(attrs), native_document=native,
        ))
    return tuple(result)


def _footprint_library(model: Mapping[str, Any], source_sha256: str) -> tuple[Footprint, ...]:
    result: list[Footprint] = []
    for footprint in model.get("libraries", {}).get("footprints", {}).values():
        doc_uuid = str(footprint.get("uuid"))
        pads: list[FootprintPad] = []
        for record in footprint.get("records_by_type", {}).get("PAD", []):
            body = record.get("body", {})
            pads.append(FootprintPad(
                id=str(record.get("id") or ""), number=_text(body.get("num")),
                local_position=_coord(body.get("centerX"), body.get("centerY"), "mil", f"footprint:{doc_uuid}"),
                geometry=dict(body),
                evidence=_evidence(source_sha256, record.get("evidence"), doc_type="FOOTPRINT",
                                   doc_uuid=doc_uuid, record_type="PAD", record_id=record.get("id"),
                                   ticket=record.get("ticket")),
            ))
        native = _native_document_lookup(model, "FOOTPRINT", doc_uuid)
        if native is not None:
            result.append(Footprint(doc_uuid, _text((footprint.get("meta") or {}).get("title")),
                                    tuple(pads), native))
    return tuple(result)


def _native_document_lookup(model: Mapping[str, Any], doc_type: str, doc_uuid: str) -> NativeDocument | None:
    cache = model.get("_ir_native_document_map")
    if isinstance(cache, Mapping):
        return cache.get((doc_type, doc_uuid))
    return None


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _is_true_flag(value: Any) -> bool:
    return value is True or (type(value) is int and value == 1) or (
        isinstance(value, str) and value.strip().casefold() in {"yes", "true", "1"}
    )


def _pose(raw: Mapping[str, Any], unit: str, frame: str, *, schematic: bool,
          side: str | None = None) -> Pose2D | None:
    coordinate = _coord(raw.get("x"), raw.get("y"), unit, frame)
    if coordinate is None:
        return None
    source_angle = _decimal(raw.get("rotation" if schematic else "angle"))
    rotation = None if source_angle is None else (
        (Decimal(360) - source_angle) % Decimal(360) if schematic else source_angle % Decimal(360)
    )
    mirror_value = raw.get("isMirror") if schematic else False
    pose_status = EvidenceStatus.DERIVED if source_angle is not None and isinstance(mirror_value, bool) else EvidenceStatus.UNKNOWN
    return Pose2D(
        origin=coordinate,
        rotation_degrees=rotation,
        side=side,
        mirror_x=mirror_value if isinstance(mirror_value, bool) else None,
        status=pose_status if schematic else (EvidenceStatus.OBSERVED if source_angle is not None else EvidenceStatus.UNKNOWN),
        source_rotation=source_angle,
        source_angle_convention="file-clockwise-inverse-of-api" if schematic else "pcb-api-counterclockwise",
    )


@dataclass(frozen=True)
class _PageSource:
    uuid: str
    title: str | None
    components: tuple[SchematicComponent, ...]
    pins: tuple[SchematicPin, ...]
    wires: tuple[WireSegment, ...]
    wire_groups: Mapping[str, tuple[WireSegment, ...]]
    port_labels: Mapping[str, tuple[tuple[str, str], ...]]
    record_counts: Mapping[str, int]
    evidence: EvidenceRef


def _sch_pin_anchor(component: SchematicComponent, pin: SchematicPin) -> Coordinate2D | None:
    if component.pose is None or pin.local_position is None or component.pose.rotation_degrees is None:
        return None
    x = pin.local_position.x.to("mm").value
    y = pin.local_position.y.to("mm").value
    if component.pose.mirror_x:
        x = -x
    angle = component.pose.rotation_degrees
    rotations = {
        Decimal(0): (x, y),
        Decimal(90): (-y, x),
        Decimal(180): (-x, -y),
        Decimal(270): (y, -x),
    }
    offset = rotations.get(angle)
    if offset is None:
        return None
    origin = component.pose.origin.in_unit("mm")
    return Coordinate2D(
        origin.x.__class__(origin.x.value + offset[0], "mm"),
        origin.y.__class__(origin.y.value + offset[1], "mm"),
        frame_id=origin.frame_id,
        status=EvidenceStatus.CANDIDATE,
    )


def _component_port_label(component: SchematicComponent, symbol_title: str | None) -> str | None:
    attrs = component.attributes
    value = _text(attrs.get("Global Net Name")) or _text(attrs.get("NET"))
    if value:
        return value
    title = (symbol_title or "").casefold()
    if any(token in title for token in ("netport", "ground-", "power-")):
        value = _text(attrs.get("Name"))
        if value:
            return value
        if "ground-gnd" in title:
            return "GND"
        if "power-vcc" in title:
            return "VCC"
    return None


class Epro2Adapter:
    adapter_id = "jlceda-epro2-v3-readonly"

    def __init__(self, reader_module: Any | None = None):
        self.reader_module = reader_module

    def read(self, source: str | Path) -> ProjectIR:
        if self.reader_module is None:
            import epro2 as reader_module
        else:
            reader_module = self.reader_module

        path = Path(source)
        model = reader_module.read_project(path)
        source_info = model.get("source", {})
        source_sha = str(source_info.get("sha256") or "")
        if not re.fullmatch(r"[0-9a-f]{64}", source_sha):
            raise AdapterError("The parser returned no valid source archive SHA-256.")
        native_documents = _collect_native_documents(model, source_sha)
        native_map = {(doc.document_type, doc.document_uuid): doc for doc in native_documents}
        model_with_native_map = dict(model, _ir_native_document_map=native_map)
        symbols = _symbol_library(model_with_native_map, source_sha)
        devices = _device_library(model_with_native_map)
        footprints = _footprint_library(model_with_native_map, source_sha)
        diagnostics = [
            Diagnostic(DiagnosticLevel.WARNING, "source_format_warning", str(warning))
            for warning in model.get("warnings", [])
        ]
        for deletion in model.get("unsupported_deletions", []):
            diagnostics.append(Diagnostic(
                DiagnosticLevel.WARNING, "unsupported_document_deletion",
                "Source archive contains a document deletion operation whose semantics are preserved as unsupported.",
                (source_ref(source_sha, deletion.get("evidence")),),
            ))

        schematics = tuple(_schematic_ir(
            model_with_native_map, item, source_sha,
            model_with_native_map.get("libraries", {}).get("symbols", {}), diagnostics,
        ) for item in model.get("schematics", []))
        boards = tuple(_board_ir(model_with_native_map, item, schematics, footprints, source_sha, diagnostics)
                       for item in model.get("pcb", []))
        source_record_count = sum(
            sum(int(value) for value in (document.get("record_counts") or {}).values())
            + len(document.get("tombstones", []))
            for document in model.get("documents", []) if isinstance(document, Mapping)
        ) + len(model.get("unsupported_deletions", []))
        preserved_record_count = sum(
            len(document.records) + len(document.tombstones) for document in native_documents
        )
        record_reference_only_count = sum(
            not record.payload_present for document in native_documents for record in document.records
        )
        opaque_record_count = sum(
            1 for document in native_documents for record in document.records
            if record.record_type not in _SEMANTIC_RECORD_TYPES.get(document.document_type, set())
        )
        unsupported_deletion_count = len(model.get("unsupported_deletions", []))
        audit_status = ValidationStatus.PASS if source_record_count == preserved_record_count else ValidationStatus.FAIL
        unresolved_connectivity = any(
            pin.connection_status in {EvidenceStatus.UNKNOWN, EvidenceStatus.CANDIDATE}
            for schematic in schematics for page in schematic.pages for pin in page.pins
        )
        unresolved_rules = any(board.native_rules for board in boards)
        semantic_coverage = EvidenceStatus.DERIVED if (
            opaque_record_count == 0 and unsupported_deletion_count == 0
            and not unresolved_connectivity and not unresolved_rules
        ) else EvidenceStatus.UNKNOWN
        audit = ConversionAudit(
            status=audit_status,
            semantic_coverage=semantic_coverage,
            source_record_count=source_record_count,
            preserved_record_count=preserved_record_count,
            normalized_record_count=max(0, preserved_record_count - opaque_record_count),
            opaque_record_count=opaque_record_count,
            record_reference_only_count=record_reference_only_count,
            unsupported_deletion_count=unsupported_deletion_count,
            diagnostics=tuple(diagnostics),
        )
        native_payload = dict(model)
        native_source = dict(model.get("source", {}))
        native_source.pop("path", None)
        native_payload["source"] = native_source
        native_payload_sha256 = hashlib.sha256(canonical_json_bytes(native_payload)).hexdigest()
        conversion_result = VerificationResult(
            result_id="conversion-" + native_payload_sha256[:20],
            subject_type="project", subject_id=source_sha, status=audit_status,
            validator_id=self.adapter_id + ".record-preservation", validator_version="1",
            subject_sha256=source_sha, rule_pack_sha256=None,
            summary={"source_record_count": source_record_count,
                     "preserved_record_count": preserved_record_count,
                     "record_reference_only_count": record_reference_only_count,
                     "opaque_record_count": opaque_record_count},
            evidence=(EvidenceRef(source_sha, artifact_name=path.name, locator="source-preservation-audit"),),
        )
        project = ProjectIR(
            schema_version=IR_SCHEMA_VERSION,
            source_sha256=source_sha,
            source_name=path.name,
            source_bytes=int(source_info.get("archive_bytes") or path.stat().st_size),
            source_format="jlceda-epro2",
            source_editor_version=_text((model.get("project") or {}).get("editorVersion")),
            title=_text((model.get("project") or {}).get("title")),
            native_payload_sha256=native_payload_sha256,
            boards=boards,
            schematics=schematics,
            devices=devices,
            symbols=symbols,
            footprints=footprints,
            native_documents=native_documents,
            verification_results=(conversion_result,),
            native_payload=native_payload,
            audit=audit,
        )
        fatal = [item for item in validate_ir(project) if item.level == DiagnosticLevel.ERROR]
        if fatal:
            raise AdapterError(f"IR structural validation failed with {len(fatal)} error(s).")
        return project


def _collect_native_documents(model: Mapping[str, Any], source_sha: str) -> tuple[NativeDocument, ...]:
    docs: dict[tuple[str, str | None], dict[str, Any]] = {}

    def ensure(doc_type: str, doc_uuid: Any, header: Any = None, metadata: Any = None,
               header_evidence: Any = None) -> dict[str, Any]:
        key = (doc_type, str(doc_uuid) if doc_uuid is not None else None)
        item = docs.setdefault(key, {"header": {}, "metadata": None, "header_evidence": {},
                                     "groups": defaultdict(dict), "refs": [], "tombstones": [], "deletions": []})
        if isinstance(header, Mapping):
            item["header"] = dict(header)
        if isinstance(metadata, Mapping):
            item["metadata"] = dict(metadata)
        if isinstance(header_evidence, Mapping):
            item["header_evidence"] = dict(header_evidence)
        return item

    def add_groups(item: dict[str, Any], groups: Any) -> None:
        if not isinstance(groups, Mapping):
            return
        for record_type, rows in groups.items():
            if not isinstance(rows, list):
                continue
            for row in rows:
                if not isinstance(row, Mapping):
                    continue
                record_id = str(row["id"]) if row.get("id") is not None else None
                ticket = row.get("ticket")
                item["groups"][str(record_type)][(record_id, ticket)] = row

    for summary in model.get("documents", []):
        if not isinstance(summary, Mapping) or not isinstance(summary.get("doc_type"), str):
            continue
        item = ensure(summary["doc_type"], summary.get("uuid"), summary.get("header"),
                      summary.get("meta"), summary.get("header_evidence"))
        item["refs"].extend(summary.get("record_refs", []) if isinstance(summary.get("record_refs"), list) else [])
        item["tombstones"].extend(summary.get("tombstones", []) if isinstance(summary.get("tombstones"), list) else [])
        add_groups(item, summary.get("records_by_type"))

    for board in model.get("boards", []):
        if isinstance(board, Mapping):
            item = ensure("BOARD", board.get("uuid"), metadata=board.get("meta"),
                          header_evidence=board.get("header_evidence"))
            board_records: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
            for record in board.get("records", []):
                if isinstance(record, Mapping) and isinstance(record.get("type"), str):
                    board_records[record["type"]].append(record)
            add_groups(item, board_records)

    for schematic in model.get("schematics", []):
        if not isinstance(schematic, Mapping):
            continue
        ensure("SCH", schematic.get("uuid"), metadata=schematic.get("meta"),
               header_evidence=schematic.get("header_evidence"))
        for page in schematic.get("pages", []):
            if not isinstance(page, Mapping):
                continue
            item = ensure("SCH_PAGE", page.get("uuid"), metadata=page.get("meta"),
                          header_evidence=page.get("header_evidence"))
            item["refs"].extend(page.get("record_refs", []) if isinstance(page.get("record_refs"), list) else [])
            add_groups(item, page.get("records_by_type"))

    for library_kind, docs_by_id in model.get("libraries", {}).items():
        doc_type = {"symbols": "SYMBOL", "devices": "DEVICE", "footprints": "FOOTPRINT"}.get(library_kind)
        if not doc_type or not isinstance(docs_by_id, Mapping):
            continue
        for library in docs_by_id.values():
            if not isinstance(library, Mapping):
                continue
            item = ensure(doc_type, library.get("uuid"), library.get("header"), library.get("meta"),
                          library.get("header_evidence"))
            add_groups(item, library.get("records_by_type"))

    for pcb in model.get("pcb", []):
        if not isinstance(pcb, Mapping):
            continue
        item = ensure("PCB", pcb.get("uuid"), metadata=pcb.get("meta"),
                      header_evidence=pcb.get("header_evidence"))
        item["refs"].extend(pcb.get("record_refs", []) if isinstance(pcb.get("record_refs"), list) else [])
        add_groups(item, pcb.get("records_by_type"))

    for deletion in model.get("unsupported_deletions", []):
        if not isinstance(deletion, Mapping):
            continue
        evidence = deletion.get("evidence") if isinstance(deletion.get("evidence"), Mapping) else {}
        doc_type, doc_uuid = evidence.get("doc_type"), evidence.get("doc_uuid")
        if isinstance(doc_type, str):
            ensure(doc_type, doc_uuid)["deletions"].append(deletion)

    result: list[NativeDocument] = []
    for (doc_type, doc_uuid), item in docs.items():
        records: list[NativeRecord] = []
        seen: set[tuple[str, str | None, int | float | None]] = set()
        for record_type, rows in item["groups"].items():
            for (record_id, ticket), row in rows.items():
                seen.add((record_type, record_id, ticket))
                records.append(NativeRecord(
                    record_type=record_type, record_id=record_id, ticket=ticket, body=row.get("body"),
                    evidence=_evidence(source_sha, row.get("evidence"), doc_type, doc_uuid,
                                       record_type, record_id, ticket),
                ))
        tombstones: list[NativeRecord] = []
        for row in item["tombstones"]:
            if isinstance(row, Mapping):
                tombstones.append(NativeRecord(
                    record_type=str(row.get("type") or "UNKNOWN"),
                    record_id=str(row.get("id")) if row.get("id") is not None else None,
                    ticket=row.get("ticket"), body=row.get("body"),
                    evidence=_evidence(source_sha, row.get("evidence"), doc_type, doc_uuid,
                                       row.get("type"), row.get("id"), row.get("ticket")),
                ))
        for row in item["deletions"]:
            evidence = row.get("evidence") if isinstance(row.get("evidence"), Mapping) else {}
            records.append(NativeRecord(
                record_type="DELETE_DOC", record_id=None,
                ticket=evidence.get("ticket"), body=row.get("payload"),
                evidence=_evidence(source_sha, evidence, doc_type, doc_uuid,
                                   "DELETE_DOC", None, evidence.get("ticket")),
            ))
        ref_keys = {(str(ref.get("type") or "UNKNOWN"),
                     str(ref.get("id")) if ref.get("id") is not None else None,
                     ref.get("ticket")) for ref in item["refs"] if isinstance(ref, Mapping)}
        missing_refs = ref_keys - seen
        for record_type, record_id, ticket in missing_refs:
            ref = next((row for row in item["refs"] if isinstance(row, Mapping) and
                        str(row.get("type") or "UNKNOWN") == record_type and
                        (str(row.get("id")) if row.get("id") is not None else None) == record_id and
                        row.get("ticket") == ticket), {})
            records.append(NativeRecord(
                record_type=record_type, record_id=record_id, ticket=ticket, body=None,
                evidence=_evidence(source_sha, ref.get("evidence"), doc_type, doc_uuid,
                                   record_type, record_id, ticket),
                payload_present=False,
            ))
        records.sort(key=lambda row: (row.evidence.line or 0, row.record_type, row.record_id or ""))
        result.append(NativeDocument(
            document_type=doc_type, document_uuid=doc_uuid, header=item["header"],
            metadata=item["metadata"], records=tuple(records), tombstones=tuple(tombstones),
            evidence=_evidence(source_sha, item["header_evidence"], doc_type, doc_uuid),
        ))
    result.sort(key=lambda row: (row.document_type, row.document_uuid or ""))
    return tuple(result)


def _evidence(source_sha: str, raw: Any, doc_type: str | None = None, doc_uuid: str | None = None,
              record_type: Any = None, record_id: Any = None, ticket: Any = None) -> EvidenceRef:
    row = raw if isinstance(raw, Mapping) else {}
    return EvidenceRef(
        artifact_sha256=source_sha,
        archive_member=row.get("archive_member"),
        line=row.get("line"),
        document_type=doc_type or row.get("doc_type"),
        document_uuid=doc_uuid or row.get("doc_uuid"),
        record_type=str(record_type) if record_type is not None else None,
        record_id=str(record_id) if record_id is not None else None,
        ticket=ticket if isinstance(ticket, (int, float)) and not isinstance(ticket, bool) else row.get("ticket"),
    )


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value != "" else None


def _decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() else None


def _coord(x: Any, y: Any, unit: str, frame: str) -> Coordinate2D | None:
    x_value, y_value = _decimal(x), _decimal(y)
    if x_value is None or y_value is None:
        return None
    return Coordinate2D(Quantity.create(x_value, unit).to("mm"),
                        Quantity.create(y_value, unit).to("mm"), frame)


def _attribute_map(rows: Iterable[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = defaultdict(dict)
    for row in rows:
        body = row.get("body")
        if isinstance(body, Mapping) and isinstance(body.get("parentId"), str) and isinstance(body.get("key"), str):
            result[body["parentId"]][body["key"]] = body.get("value")
    return result


def _schematic_components_and_pins(page: Mapping[str, Any], symbols: Mapping[str, Any], source_sha: str,
                                   page_uuid: str) -> tuple[tuple[SchematicComponent, ...], tuple[SchematicPin, ...]]:
    components: list[SchematicComponent] = []
    pins: list[SchematicPin] = []
    device_documents = symbols.get("devices", {})
    symbol_documents = symbols.get("symbols", {})
    for raw in page.get("all_components", []):
        attrs = raw.get("attributes", {}) if isinstance(raw.get("attributes"), Mapping) else {}
        device_uuid = _text(attrs.get("Device"))
        device = device_documents.get(device_uuid) if device_uuid else None
        device_attrs = ((device.get("meta") or {}).get("attributes") or {}) if device else {}
        symbol_uuid = _text(attrs.get("Symbol")) or _text(device_attrs.get("Symbol"))
        symbol = symbol_documents.get(symbol_uuid) if symbol_uuid else None
        reference = _text(attrs.get("Designator"))
        source = _evidence(source_sha, raw.get("evidence"), "SCH_PAGE", page_uuid,
                           "COMPONENT", raw.get("id"), raw.get("ticket"))
        pose = _pose(raw.get("position") or {}, "10mil", f"schematic-page:{page_uuid}", schematic=True)
        component = SchematicComponent(
            id=str(raw.get("id") or ""), reference=reference, device_uuid=device_uuid,
            symbol_uuid=symbol_uuid, part_id=str(raw.get("part_id") or ""), pose=pose,
            attributes=dict(attrs), kind=str(raw.get("kind") or "unknown"), evidence=source,
        )
        components.append(component)
        if symbol is None:
            continue
        symbol_records = symbol.get("records_by_type", {})
        symbol_attrs = _attribute_map(symbol_records.get("ATTR", []))
        for pin in symbol_records.get("PIN", []):
            body = pin.get("body", {})
            if str(body.get("partId")) != str(raw.get("part_id")):
                continue
            pin_attrs = symbol_attrs.get(str(pin.get("id")), {})
            local = _coord(body.get("x"), body.get("y"), "10mil", f"symbol:{symbol_uuid}")
            local_rotation = _decimal(body.get("rotation"))
            page_pos = _schematic_anchor(pose, local)
            pins.append(SchematicPin(
                id=str(pin.get("id") or ""), component_id=component.id, reference=reference,
                part_id=str(body.get("partId") or ""),
                number=_text(pin_attrs.get("Pin Number", body.get("number"))),
                name=_text(pin_attrs.get("Pin Name", body.get("name"))),
                electrical_type=_text(pin_attrs.get("Pin Type", body.get("pinType"))),
                local_position=local, page_position=page_pos,
                local_rotation_degrees=local_rotation,
                connection_status=EvidenceStatus.UNKNOWN,
                evidence=_evidence(source_sha, pin.get("evidence"), "SYMBOL", symbol_uuid,
                                   "PIN", pin.get("id"), pin.get("ticket")),
                explicit_no_connect=_is_true_flag(pin_attrs.get("NO_CONNECT")),
                no_connect_evidence=next((
                    _evidence(source_sha, row.get("evidence"), "SYMBOL", symbol_uuid,
                              "ATTR", row.get("id"), row.get("ticket"))
                    for row in symbol_records.get("ATTR", [])
                    if (row.get("body") or {}).get("parentId") == pin.get("id")
                    and (row.get("body") or {}).get("key") == "NO_CONNECT"
                ), None),
            ))
    return tuple(components), tuple(pins)


def _schematic_anchor(pose: Pose2D | None, local: Coordinate2D | None) -> Coordinate2D | None:
    if pose is None or local is None or pose.rotation_degrees is None or pose.mirror_x is None:
        return None
    x, y = local.x.to("mm").value, local.y.to("mm").value
    if pose.mirror_x:
        x = -x
    rotations = {
        Decimal(0): (x, y), Decimal(90): (-y, x),
        Decimal(180): (-x, -y), Decimal(270): (y, -x),
    }
    offset = rotations.get(pose.rotation_degrees)
    if offset is None:
        return None
    origin = pose.origin.in_unit("mm")
    return Coordinate2D(Quantity.create(origin.x.value + offset[0], "mm"),
                        Quantity.create(origin.y.value + offset[1], "mm"),
                        origin.frame_id, EvidenceStatus.DERIVED)


def _wire_segments(page: Mapping[str, Any], source_sha: str, page_uuid: str,
                   diagnostics: list[Diagnostic]) -> tuple[tuple[WireSegment, ...], dict[str, tuple[WireSegment, ...]]]:
    wires = page.get("records_by_type", {}).get("WIRE", [])
    line_records = page.get("records_by_type", {}).get("LINE", [])
    wire_ids = {str(row.get("id")) for row in wires if row.get("id") is not None}
    grouped: dict[str, list[WireSegment]] = defaultdict(list)
    all_segments: list[WireSegment] = []
    for row in line_records:
        body = row.get("body", {})
        group = body.get("lineGroup")
        if not isinstance(group, str) or group not in wire_ids:
            continue
        start = _coord(body.get("startX"), body.get("startY"), "10mil", f"schematic-page:{page_uuid}")
        end = _coord(body.get("endX"), body.get("endY"), "10mil", f"schematic-page:{page_uuid}")
        if start is None or end is None:
            diagnostics.append(Diagnostic(
                DiagnosticLevel.WARNING, "wire_segment_coordinate_unknown",
                "Schematic wire segment has missing or invalid endpoint coordinates.",
                (_evidence(source_sha, row.get("evidence"), "SCH_PAGE", page_uuid, "LINE",
                           row.get("id"), row.get("ticket")),),
            ))
            continue
        segment = WireSegment(
            id=str(row.get("id") or ""), group_id=group, start=start, end=end,
            evidence=_evidence(source_sha, row.get("evidence"), "SCH_PAGE", page_uuid, "LINE",
                               row.get("id"), row.get("ticket")),
        )
        all_segments.append(segment)
        grouped[group].append(segment)
    for row in wires:
        wire_id = str(row.get("id") or "")
        if wire_id and wire_id not in grouped:
            diagnostics.append(Diagnostic(
                DiagnosticLevel.WARNING, "empty_wire_group",
                "Schematic WIRE group has no associated LINE segments.",
                (_evidence(source_sha, row.get("evidence"), "SCH_PAGE", page_uuid, "WIRE",
                           row.get("id"), row.get("ticket")),),
            ))
    return tuple(all_segments), {key: tuple(value) for key, value in grouped.items()}


def _point_on_segment(point: Coordinate2D | None, segment: WireSegment) -> bool:
    if point is None:
        return False
    p = point.in_unit("mm")
    a, b = segment.start.in_unit("mm"), segment.end.in_unit("mm")
    x, y = p.x.value, p.y.value
    x1, y1, x2, y2 = a.x.value, a.y.value, b.x.value, b.y.value
    if x1 == x2 == x:
        return min(y1, y2) <= y <= max(y1, y2)
    if y1 == y2 == y:
        return min(x1, x2) <= x <= max(x1, x2)
    return False


class _UnionFind:
    def __init__(self) -> None:
        self.parent: dict[Any, Any] = {}

    def find(self, value: Any) -> Any:
        self.parent.setdefault(value, value)
        if self.parent[value] != value:
            self.parent[value] = self.find(self.parent[value])
        return self.parent[value]

    def union(self, left: Any, right: Any) -> None:
        a, b = self.find(left), self.find(right)
        if a != b:
            self.parent[b] = a


def _labels_for_component(component: SchematicComponent, symbol_title: str | None) -> tuple[str, ...]:
    if component.kind == "design_component":
        return ()
    attrs = component.attributes
    title = (symbol_title or "").casefold()
    labels: list[str] = []
    for key in ("Global Net Name", "NET"):
        value = _text(attrs.get(key))
        if value and value not in labels:
            labels.append(value)
    if "netport" in title:
        value = _text(attrs.get("Name"))
        if value and value not in labels:
            labels.append(value)
    if any(token in title for token in ("ground-", "power-")):
        value = _text(attrs.get("Name"))
        if not value and "ground-gnd" in title:
            value = "GND"
        if not value and "power-vcc" in title:
            value = "VCC"
        if value and value not in labels:
            labels.append(value)
    return tuple(labels)


def _schematic_ir(model: Mapping[str, Any], schematic: Mapping[str, Any], source_sha: str,
                  symbols_by_id: Mapping[str, Any], diagnostics: list[Diagnostic]) -> Schematic:
    intermediate: list[dict[str, Any]] = []
    all_components: dict[str, SchematicComponent] = {}
    all_pins: dict[tuple[str, str], SchematicPin] = {}
    labels_by_pin: dict[tuple[str, str], tuple[str, ...]] = {}
    component_page: dict[str, str] = {}
    pin_wire_groups: dict[tuple[str, str], set[tuple[str, str, str]]] = defaultdict(set)
    union = _UnionFind()

    for page in schematic.get("pages", []):
        page_uuid = str(page.get("uuid") or "")
        evidence = _evidence(source_sha, page.get("header_evidence"), "SCH_PAGE", page_uuid)
        components, pins = _schematic_components_and_pins(
            page, model.get("libraries", {}), source_sha, page_uuid
        )
        segments, groups = _wire_segments(page, source_sha, page_uuid, diagnostics)
        for group_id, group_segments in groups.items():
            node = ("wire", page_uuid, group_id)
            union.find(node)
            for segment in group_segments:
                if segment.start.x.value != segment.end.x.value and segment.start.y.value != segment.end.y.value:
                    diagnostics.append(Diagnostic(
                        DiagnosticLevel.WARNING, "non_orthogonal_schematic_wire",
                        "A schematic wire segment is non-orthogonal and is excluded from geometric connection resolution.",
                        (segment.evidence,), "wire", segment.id,
                    ))
        group_ids = list(groups)
        for index, left in enumerate(group_ids):
            for right in group_ids[index + 1:]:
                joined = False
                for left_segment in groups[left]:
                    for point in (left_segment.start, left_segment.end):
                        if any(_point_on_segment(point, right_segment) for right_segment in groups[right]):
                            joined = True
                            break
                    if joined:
                        break
                if not joined:
                    for right_segment in groups[right]:
                        for point in (right_segment.start, right_segment.end):
                            if any(_point_on_segment(point, left_segment) for left_segment in groups[left]):
                                joined = True
                                break
                        if joined:
                            break
                if joined:
                    union.union(("wire", page_uuid, left), ("wire", page_uuid, right))

        component_by_id = {component.id: component for component in components}
        for component in components:
            all_components[component.id] = component
            component_page[component.id] = page_uuid
        for pin in pins:
            key = (pin.component_id, pin.id)
            all_pins[key] = pin
            union.find(("pin", *key))
            component = component_by_id[pin.component_id]
            labels = _labels_for_component(component, component.symbol_uuid and
                                           (symbols_by_id.get(component.symbol_uuid, {}).get("meta") or {}).get("title"))
            labels_by_pin[key] = labels
            for group_id, group_segments in groups.items():
                if any(_point_on_segment(pin.page_position, segment) for segment in group_segments):
                    wire_node = ("wire", page_uuid, group_id)
                    union.union(("pin", *key), wire_node)
                    pin_wire_groups[key].add(wire_node)

        intermediate.append({
            "uuid": page_uuid,
            "title": _text(page.get("title")),
            "components": components,
            "pins": pins,
            "segments": segments,
            "groups": groups,
            "evidence": evidence,
            "record_counts": dict(page.get("record_counts", {})),
        })

    # Direct pin-to-pin or pin-to-port attachment is a valid schematic connection
    # even when the editor stores no separate WIRE segment at that coordinate.
    pins_at_position: dict[tuple[str, Decimal, Decimal], list[tuple[str, str]]] = defaultdict(list)
    no_connect_pin_conflicts: set[tuple[str, str]] = set()
    for pin_key, pin in all_pins.items():
        if pin.page_position is None:
            continue
        point = pin.page_position.in_unit("mm")
        pins_at_position[(component_page[pin.component_id], point.x.value, point.y.value)].append(pin_key)
    for pin_keys in pins_at_position.values():
        no_connect_keys = [pin_key for pin_key in pin_keys if all_pins[pin_key].explicit_no_connect]
        if no_connect_keys and len(pin_keys) > 1:
            for pin_key in no_connect_keys:
                no_connect_pin = all_pins[pin_key]
                no_connect_pin_conflicts.add(pin_key)
                diagnostics.append(Diagnostic(
                    DiagnosticLevel.ERROR, "explicit_no_connect_pin_has_connection",
                    "A source-marked no-connect pin shares its anchor with another schematic pin.",
                    tuple(item for item in (no_connect_pin.evidence, no_connect_pin.no_connect_evidence) if item is not None),
                    "pin", no_connect_pin.id,
                ))
        connectable_pin_keys = [pin_key for pin_key in pin_keys if not all_pins[pin_key].explicit_no_connect]
        for pin_key in connectable_pin_keys[1:]:
            union.union(("pin", *connectable_pin_keys[0]), ("pin", *pin_key))

    # Named net ports are the explicit cross-sheet connection contract.
    by_label: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for pin_key, labels in labels_by_pin.items():
        if all_pins[pin_key].explicit_no_connect:
            continue
        for label in labels:
            by_label[label].append(pin_key)
    for label, pin_keys in by_label.items():
        first = ("pin", *pin_keys[0])
        for pin_key in pin_keys[1:]:
            union.union(first, ("pin", *pin_key))

    root_endpoints: dict[Any, list[SchematicEndpoint]] = defaultdict(list)
    root_evidence: dict[Any, list[EvidenceRef]] = defaultdict(list)
    root_labels: dict[Any, set[str]] = defaultdict(set)
    pin_status: dict[tuple[str, str], EvidenceStatus] = {}
    pin_roots: dict[tuple[str, str], Any] = {}
    for pin_key, pin in all_pins.items():
        root = union.find(("pin", *pin_key))
        pin_roots[pin_key] = root
        root_labels[root].update(labels_by_pin.get(pin_key, ()))

    for pin_key, pin in all_pins.items():
        root = pin_roots[pin_key]
        if pin.explicit_no_connect:
            connected = pin_key in no_connect_pin_conflicts or bool(pin_wire_groups.get(pin_key))
            if connected or root_labels[root]:
                pin_status[pin_key] = EvidenceStatus.CONFLICT
                diagnostics.append(Diagnostic(
                    DiagnosticLevel.ERROR, "explicit_no_connect_pin_has_connection",
                    "A source-marked no-connect pin is attached to schematic wire or net-label geometry.",
                    tuple(item for item in (pin.evidence, pin.no_connect_evidence) if item is not None),
                    "pin", pin.id,
                ))
            else:
                pin_status[pin_key] = EvidenceStatus.OBSERVED
            continue
        component = all_components[pin.component_id]
        labels = labels_by_pin.get(pin_key, ())
        connected = bool(pin_wire_groups.get(pin_key))
        has_label = bool(root_labels[root])
        status = EvidenceStatus.DERIVED if connected or has_label else EvidenceStatus.UNKNOWN
        pin_status[pin_key] = EvidenceStatus.CANDIDATE if status == EvidenceStatus.DERIVED else status
        endpoint = SchematicEndpoint(
            component_id=component.id, reference=component.reference, pin_id=pin.id,
            pin_number=pin.number, label=labels[0] if len(labels) == 1 else None,
            status=status, evidence=pin.evidence,
        )
        root_endpoints[root].append(endpoint)
        root_evidence[root].append(pin.evidence)

    nets: list[SchematicNet] = []
    for root, endpoints in root_endpoints.items():
        unique_endpoints = sorted({(e.component_id, e.pin_id): e for e in endpoints}.values(),
                                  key=lambda e: (e.reference or "", e.pin_number or "", e.component_id, e.pin_id))
        aliases = tuple(sorted(root_labels[root]))
        net_id_payload = {
            "endpoints": [(e.component_id, e.pin_id) for e in unique_endpoints],
            "aliases": aliases,
        }
        net_id = "sch-net-" + hashlib.sha256(canonical_json_bytes(net_id_payload)).hexdigest()[:24]
        if len(aliases) > 1:
            status = EvidenceStatus.CONFLICT
        elif any(endpoint.status == EvidenceStatus.CANDIDATE for endpoint in unique_endpoints) or aliases:
            status = EvidenceStatus.CANDIDATE
        else:
            status = EvidenceStatus.UNKNOWN
        if len(aliases) > 1:
            diagnostics.append(Diagnostic(DiagnosticLevel.WARNING, "conflicting_schematic_net_labels",
                                          "Connected schematic geometry carries multiple explicit net labels.",
                                          tuple(root_evidence[root]), "schematic_net", net_id))
        net = SchematicNet(net_id, aliases[0] if len(aliases) == 1 else None, aliases,
                           tuple(unique_endpoints), status, tuple(root_evidence[root]))
        nets.append(net)

    pages_out: list[SchematicPage] = []
    for page in intermediate:
        page_component_ids = {component.id for component in page["components"]}
        page_pin_ids = {(pin.component_id, pin.id) for pin in page["pins"]}
        updated_pins = tuple(replace(pin, connection_status=pin_status[(pin.component_id, pin.id)])
                             for pin in page["pins"])
        page_nets = []
        for net in nets:
            local_endpoints = tuple(endpoint for endpoint in net.endpoints if endpoint.component_id in page_component_ids)
            if local_endpoints:
                page_nets.append(replace(net, endpoints=local_endpoints))
        pages_out.append(SchematicPage(
            uuid=page["uuid"], title=page["title"], components=page["components"], pins=updated_pins,
            wire_segments=page["segments"], nets=tuple(page_nets), native_record_counts=page["record_counts"],
            evidence=page["evidence"],
        ))
    meta = schematic.get("meta") or {}
    uuid = str(schematic.get("uuid") or "")
    return Schematic(uuid, _text(schematic.get("title")), _text(meta.get("board")),
                     tuple(pages_out), tuple(nets),
                     _evidence(source_sha, schematic.get("header_evidence"), "SCH", uuid))


def _board_ir(model: Mapping[str, Any], pcb: Mapping[str, Any], schematics: tuple[Schematic, ...],
              footprints: tuple[Footprint, ...], source_sha: str,
              diagnostics: list[Diagnostic]) -> Board:
    pcb_uuid = str(pcb.get("uuid") or "")
    board_uuid = str(pcb.get("board_uuid") or "")
    schematic_matches = [item for item in schematics if item.board_uuid == board_uuid]
    schematic_uuid = schematic_matches[0].uuid if len(schematic_matches) == 1 else None
    if len(schematic_matches) != 1:
        diagnostics.append(Diagnostic(
            DiagnosticLevel.ERROR if not schematic_matches else DiagnosticLevel.WARNING,
            "schematic_board_association_ambiguous" if schematic_matches else "schematic_board_association_missing",
            "PCB document does not resolve to exactly one schematic through its Board identity.",
            (_evidence(source_sha, pcb.get("header_evidence"), "PCB", pcb_uuid),), "board", board_uuid,
        ))
    layer_by_id: dict[Any, Mapping[str, Any]] = {}
    layers: list[BoardLayer] = []
    for row in pcb.get("layers", []):
        layer_id = row.get("id")
        layer_by_id[layer_id] = row
        layers.append(BoardLayer(
            id=layer_id if isinstance(layer_id, (str, int)) or layer_id is None else str(layer_id),
            name=_text(row.get("name")), native_type=_text(row.get("layer_type")),
            enabled=row.get("enabled") if isinstance(row.get("enabled"), bool) else None,
            is_copper=bool(row.get("is_copper")),
            evidence=_evidence(source_sha, row.get("evidence"), "PCB", pcb_uuid,
                               "LAYER", row.get("record_id"), row.get("ticket")),
        ))
    component_rows = pcb.get("all_components", [])
    component_by_id: dict[str, PcbComponent] = {}
    components: list[PcbComponent] = []
    for row in component_rows:
        position = row.get("position") or {}
        layer = layer_by_id.get(position.get("layerId"))
        side = "top" if layer and layer.get("layer_type") == "TOP" else (
            "bottom" if layer and layer.get("layer_type") == "BOTTOM" else None
        )
        component = PcbComponent(
            id=str(row.get("id") or ""), reference=_text(row.get("designator")),
            device_uuid=_text(row.get("device_uuid")), footprint_uuid=_text(row.get("footprint_uuid")),
            pose=_pose(position, "mil", f"board:{board_uuid}", schematic=False, side=side),
            locked=row.get("locked") if isinstance(row.get("locked"), bool) else None,
            attributes=dict(row.get("attributes") or {}),
            evidence=_evidence(source_sha, row.get("evidence"), "PCB", pcb_uuid,
                               "COMPONENT", row.get("id"), row.get("ticket")),
        )
        components.append(component)
        component_by_id[component.id] = component

    footprints_by_id = {footprint.uuid: footprint for footprint in footprints}
    physical_pads: list[PhysicalPad] = []
    for row in pcb.get("pad_nets", []):
        component = component_by_id.get(str(row.get("component_id")))
        footprint = footprints_by_id.get(component.footprint_uuid) if component else None
        footprint_pad_id = _text(row.get("footprint_pad_id"))
        footprint_pad = next((pad for pad in footprint.pads if pad.id == footprint_pad_id), None) if footprint else None
        if footprint_pad_id and footprint_pad is None:
            diagnostics.append(Diagnostic(
                DiagnosticLevel.WARNING, "physical_pad_geometry_missing",
                "PAD_NET references a footprint pad ID without a matching footprint PAD record.",
                (_evidence(source_sha, row.get("evidence"), "PCB", pcb_uuid, "PAD_NET",
                           row.get("id"), row.get("ticket")),), "pad", footprint_pad_id,
            ))
        physical_pads.append(PhysicalPad(
            id=footprint_pad_id or str(row.get("id") or ""),
            pcb_component_id=str(row.get("component_id") or ""),
            reference=component.reference if component else None,
            logical_number=_text(row.get("pad_number") or (
                footprint_pad.number if footprint_pad is not None else None
            )), net_name=_text(row.get("net")),
            footprint_pad_id=footprint_pad_id,
            local_position=footprint_pad.local_position if footprint_pad else None,
            native_geometry=footprint_pad.geometry if footprint_pad else {},
            evidence=_evidence(source_sha, row.get("evidence"), "PCB", pcb_uuid, "PAD_NET",
                               row.get("id"), row.get("ticket")),
        ))

    nets: list[PcbNet] = []
    for row in pcb.get("nets", []):
        name = _net_name(row)
        if name is None:
            diagnostics.append(Diagnostic(DiagnosticLevel.WARNING, "pcb_net_name_unresolved",
                                          "Native NET record has no recoverable name.",
                                          (_evidence(source_sha, row.get("evidence"), "PCB", pcb_uuid,
                                                     "NET", row.get("id"), row.get("ticket")),), "board", board_uuid))
            continue
        nets.append(PcbNet(str(row.get("id") or name), name,
                           dict(row.get("body") or {}),
                           _evidence(source_sha, row.get("evidence"), "PCB", pcb_uuid,
                                     "NET", row.get("id"), row.get("ticket"))))

    geometry: list[GeometryPrimitive] = []
    native_rule_records: list[NativeRuleRecord] = []
    record_groups = pcb.get("records_by_type", {})
    excluded = {"DOCHEAD", "META", "ATTR", "COMPONENT", "PAD_NET", "NET", "LAYER", "LAYER_PHYS",
                "RULE", "RULE_SELECTOR", "RULE_TEMPLATE", "ACTIVE_LAYER", "PREFERENCE", "SILK_OPTS",
                "PANELIZE", "CANVAS"}
    for record_type, records in record_groups.items():
        for row in records:
            body = row.get("body")
            if record_type in {"RULE", "RULE_SELECTOR", "RULE_TEMPLATE"}:
                native_rule_records.append(NativeRuleRecord(
                    str(row.get("id")) if row.get("id") is not None else None, record_type, body,
                    EvidenceStatus.UNKNOWN,
                    _evidence(source_sha, row.get("evidence"), "PCB", pcb_uuid, record_type,
                              row.get("id"), row.get("ticket")),
                ))
                continue
            if record_type in excluded:
                continue
            body_map = body if isinstance(body, Mapping) else {}
            normalized, semantic_status = _pcb_geometry(record_type, body_map, board_uuid)
            geometry.append(GeometryPrimitive(
                id=str(row.get("id")) if row.get("id") is not None else None,
                kind=record_type,
                layer_id=body_map.get("layerId"),
                net_name=_text(body_map.get("netName")),
                geometry=normalized,
                evidence=_evidence(source_sha, row.get("evidence"), "PCB", pcb_uuid,
                                   record_type, row.get("id"), row.get("ticket")),
                semantic_status=semantic_status,
            ))

    pcb_schematic = next((item for item in schematics if item.uuid == schematic_uuid), None)
    bindings = _pin_pad_bindings(pcb_schematic, components, physical_pads, source_sha, board_uuid, diagnostics)
    stackup_records = tuple(
        NativeRecord("LAYER_PHYS", str(row.get("id")) if row.get("id") is not None else None,
                     row.get("ticket"), row.get("body"),
                     _evidence(source_sha, row.get("evidence"), "PCB", pcb_uuid, "LAYER_PHYS",
                                row.get("id"), row.get("ticket")))
        for row in record_groups.get("LAYER_PHYS", [])
    )
    return Board(
        uuid=board_uuid, title=_text((pcb.get("meta") or {}).get("title")),
        pcb_document_uuid=pcb_uuid, schematic_uuid=schematic_uuid,
        components=tuple(components), pads=tuple(physical_pads), nets=tuple(nets),
        layers=tuple(layers), physical_stackup_records=stackup_records,
        manufacturing_stackup_status=EvidenceStatus.UNKNOWN,
        geometry=tuple(geometry), native_rules=tuple(native_rule_records),
        constraints=tuple(ConstraintReference(
            constraint_id=f"jlceda:{rule.record_type}:{rule.id or rule.evidence.ticket or 'unknown'}",
            rule_pack_id=None, constraint_class="unknown", target_type="board", target_id=board_uuid,
            applicability_status=EvidenceStatus.UNKNOWN, source=rule.evidence,
            native_record_id=rule.id,
        ) for rule in native_rule_records),
        pin_pad_bindings=tuple(bindings), native_record_counts=dict(pcb.get("record_counts", {})),
        source_status=EvidenceStatus.OBSERVED,
        evidence=_evidence(source_sha, pcb.get("header_evidence"), "PCB", pcb_uuid),
    )


def _net_name(row: Mapping[str, Any]) -> str | None:
    composite = _parse_composite_id(row.get("id"))
    if composite and len(composite) > 1:
        return _text(composite[1])
    return _text((row.get("body") or {}).get("name")) if isinstance(row.get("body"), Mapping) else None


def _pcb_geometry(record_type: str, body: Mapping[str, Any], board_uuid: str
                  ) -> tuple[Mapping[str, Any], EvidenceStatus]:
    native = dict(body)
    if record_type in {"LINE", "ARC"}:
        start = _coord(body.get("startX"), body.get("startY"), "mil", f"board:{board_uuid}")
        end = _coord(body.get("endX"), body.get("endY"), "mil", f"board:{board_uuid}")
        width = _decimal(body.get("width"))
        if start is None or end is None or width is None:
            return {"native": native, "coordinate_unit_known": False}, EvidenceStatus.UNKNOWN
        geometry: dict[str, Any] = {
            "start": start,
            "end": end,
            "width": Quantity.create(width, "mil").to("mm"),
            "native": native,
        }
        if record_type == "ARC":
            angle = _decimal(body.get("angle"))
            if angle is None:
                return {"native": native, "coordinate_unit_known": True}, EvidenceStatus.UNKNOWN
            geometry["sweep_degrees"] = angle
            geometry["arc_type"] = _text(body.get("arcType"))
        return geometry, EvidenceStatus.DERIVED
    if record_type == "VIA":
        center = _coord(body.get("centerX"), body.get("centerY"), "mil", f"board:{board_uuid}")
        hole, diameter = _decimal(body.get("holeDiameter")), _decimal(body.get("viaDiameter"))
        if center is None or hole is None or diameter is None:
            return {"native": native, "coordinate_unit_known": False}, EvidenceStatus.UNKNOWN
        return {
            "center": center,
            "hole_diameter": Quantity.create(hole, "mil").to("mm"),
            "diameter": Quantity.create(diameter, "mil").to("mm"),
            "via_type": _text(body.get("viaType")),
            "native": native,
        }, EvidenceStatus.DERIVED
    return {"native": native, "geometry_unit_status": "unresolved"}, EvidenceStatus.UNKNOWN


def _parse_composite_id(value: Any) -> list[Any] | None:
    if not isinstance(value, str) or not value.startswith("["):
        return None
    try:
        decoded = json.loads(value)
    except (json.JSONDecodeError, RecursionError):
        return None
    return decoded if isinstance(decoded, list) else None


def _pin_pad_bindings(schematic: Schematic | None, components: list[PcbComponent],
                      pads: list[PhysicalPad], source_sha: str, board_uuid: str,
                      diagnostics: list[Diagnostic]) -> list[PinPadBinding]:
    if schematic is None:
        return []
    pcb_by_ref: dict[str, list[PcbComponent]] = defaultdict(list)
    for component in components:
        if component.reference:
            pcb_by_ref[component.reference].append(component)
    pads_by_component_number: dict[tuple[str, str], list[PhysicalPad]] = defaultdict(list)
    for pad in pads:
        if pad.logical_number is not None:
            pads_by_component_number[(pad.pcb_component_id, pad.logical_number)].append(pad)
    bindings: list[PinPadBinding] = []
    matched_references: set[str] = set()
    for page in schematic.pages:
        pins_by_component: dict[str, list[SchematicPin]] = defaultdict(list)
        for pin in page.pins:
            pins_by_component[pin.component_id].append(pin)
        for component in page.components:
            if not component.reference or component.kind != "design_component":
                continue
            matches = pcb_by_ref.get(component.reference, [])
            if len(matches) != 1:
                diagnostics.append(Diagnostic(
                    DiagnosticLevel.ERROR if not matches else DiagnosticLevel.WARNING,
                    "schematic_component_pcb_match_missing" if not matches else "duplicate_pcb_reference",
                    "Schematic design component does not resolve to exactly one PCB component by reference.",
                    (component.evidence,), "component", component.reference,
                ))
                continue
            pcb_component = matches[0]
            matched_references.add(component.reference)
            if component.device_uuid and pcb_component.device_uuid and component.device_uuid != pcb_component.device_uuid:
                diagnostics.append(Diagnostic(DiagnosticLevel.ERROR, "device_identity_mismatch",
                                              "Schematic and PCB instances reference different Device UUIDs.",
                                              (component.evidence, pcb_component.evidence), "component", component.reference))
            for pin in pins_by_component.get(component.id, []):
                if pin.number is None:
                    diagnostics.append(Diagnostic(DiagnosticLevel.WARNING, "symbol_pin_number_unknown",
                                                  "Symbol pin has no resolved Pin Number attribute.",
                                                  (pin.evidence,), "pin", pin.id))
                    continue
                candidates = pads_by_component_number.get((pcb_component.id, pin.number), [])
                if not candidates:
                    if pin.explicit_no_connect:
                        continue
                    diagnostics.append(Diagnostic(DiagnosticLevel.ERROR, "physical_pad_match_missing",
                                                  "No physical PCB pad has the schematic pin's logical number on this component.",
                                                  (pin.evidence, pcb_component.evidence), "pin", pin.id))
                    continue
                for pad in candidates:
                    bindings.append(PinPadBinding(
                        schematic_id=schematic.uuid, board_uuid=board_uuid,
                        reference=component.reference, pin_id=pin.id, pin_number=pin.number,
                        physical_pad_id=pad.id, pad_number=pad.logical_number or "",
                        method="same_logical_number", status=EvidenceStatus.CANDIDATE,
                        evidence=(pin.evidence, pad.evidence),
                    ))
    for reference, matches in pcb_by_ref.items():
        if reference not in matched_references:
            diagnostics.append(Diagnostic(DiagnosticLevel.WARNING, "pcb_component_without_schematic_reference",
                                          "PCB reference has no unique design-component match in the associated schematic.",
                                          tuple(component.evidence for component in matches), "component", reference))
    return bindings


@dataclass(frozen=True)
class NetlistComparison:
    status: ValidationStatus
    source_sha256: str
    native_netlist_sha256: str
    board_uuid: str
    source_pad_instances: int
    native_pad_instances: int
    matched_instances: int
    missing_instances: int
    extra_instances: int
    mismatch_samples: tuple[Mapping[str, Any], ...]


class JlcProNetlistAdapter:
    adapter_id = "jlceda-pro-json-netlist-v2"

    def read(self, source: str | Path | bytes) -> NativeNetlistSnapshot:
        if isinstance(source, bytes):
            raw = source
        else:
            raw = Path(source).read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        try:
            payload = json.loads(raw.decode("utf-8-sig"), parse_constant=lambda token: (_ for _ in ()).throw(ValueError(token)))
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            raise AdapterError("JLCEDA netlist is not valid strict JSON.") from exc
        if not isinstance(payload, Mapping) or not isinstance(payload.get("components"), Mapping):
            raise AdapterError("JLCEDA netlist has no component dictionary.")
        facts: list[PadNetFact] = []
        for component_id, component in payload["components"].items():
            if not isinstance(component, Mapping):
                raise AdapterError("JLCEDA netlist contains a malformed component entry.")
            props = component.get("props") if isinstance(component.get("props"), Mapping) else {}
            reference = _text(props.get("Designator"))
            pin_map = component.get("pinInfoMap")
            if reference is None or not isinstance(pin_map, Mapping):
                raise AdapterError("JLCEDA netlist component lacks Designator or pinInfoMap.")
            for native_pin_id, pin in pin_map.items():
                if not isinstance(pin, Mapping) or _text(pin.get("number")) is None:
                    raise AdapterError("JLCEDA netlist contains a malformed physical pad entry.")
                facts.append(PadNetFact(reference, str(pin["number"]), _text(pin.get("net")),
                                        str(component_id), str(native_pin_id)))
        return NativeNetlistSnapshot(
            format="JLCEDA-Pro-JSON-Netlist", version=_text(payload.get("version")),
            project_id=_text(payload.get("projectId")), source_sha256=digest,
            facts=tuple(facts), native_payload=payload,
        )


def compare_board_to_jlc_netlist(board: Board, source_sha256: str,
                                 native: NativeNetlistSnapshot, *, sample_limit: int = 20) -> NetlistComparison:
    source = Counter((pad.reference, pad.logical_number, pad.net_name) for pad in board.pads)
    target = Counter((fact.reference, fact.pad_number, fact.net_name) for fact in native.facts)
    matched = sum((source & target).values())
    missing = source - target
    extra = target - source
    samples: list[Mapping[str, Any]] = []
    for kind, items in (("missing_from_native", missing), ("extra_in_native", extra)):
        for (reference, pad_number, net_name), count in items.items():
            if len(samples) >= sample_limit:
                break
            samples.append({"kind": kind, "reference": reference, "pad_number": pad_number,
                            "net_name": net_name, "count": count})
    status = ValidationStatus.PASS if not missing and not extra and sum(source.values()) == sum(target.values()) else ValidationStatus.FAIL
    return NetlistComparison(
        status=status, source_sha256=source_sha256, native_netlist_sha256=native.source_sha256,
        board_uuid=board.uuid, source_pad_instances=sum(source.values()), native_pad_instances=sum(target.values()),
        matched_instances=matched, missing_instances=sum(missing.values()), extra_instances=sum(extra.values()),
        mismatch_samples=tuple(samples),
    )


def compare_schematic_netlist_to_board(project: ProjectIR, board_uuid: str,
                                       native: NativeNetlistSnapshot, capture_receipt: Mapping[str, Any],
                                       native_bytes: int, *, sample_limit: int = 20) -> dict[str, Any]:
    board = next((item for item in project.boards if item.uuid == board_uuid), None)
    if board is None:
        raise AdapterError("Requested Board UUID is not present in the IR project.")
    schematic = next((item for item in project.schematics if item.uuid == board.schematic_uuid), None)
    if schematic is None:
        raise AdapterError("Board has no unique associated schematic in the IR project.")

    receipt_fields = {
        "capture_format", "capture_version", "action_script_sha256", "kind", "project_uuid", "document_uuid",
        "source_document_sha256", "pcb_uuid", "schematic_uuid", "units", "editor_version",
        "captured_at_utc", "native_netlist",
    }
    if set(capture_receipt) != receipt_fields:
        raise AdapterError("Schematic netlist capture receipt has an unsupported shape.")
    if (capture_receipt.get("capture_format") != "jlceda-native-netlist-capture" or
            type(capture_receipt.get("capture_version")) is not int or capture_receipt["capture_version"] != 1):
        raise AdapterError("Schematic netlist capture receipt version is unsupported.")
    action_script_sha256 = capture_receipt.get("action_script_sha256")
    if not isinstance(action_script_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", action_script_sha256):
        raise AdapterError("Schematic netlist capture action hash is invalid.")
    if capture_receipt.get("kind") != "schematic" or capture_receipt.get("units") != "10mil":
        raise AdapterError("Capture receipt does not describe a schematic netlist.")

    identity_fields = ("project_uuid", "document_uuid", "pcb_uuid", "schematic_uuid", "captured_at_utc")
    if any(not isinstance(capture_receipt.get(key), str) or not capture_receipt[key] for key in identity_fields):
        raise AdapterError("Schematic netlist capture identity is incomplete.")
    source_digest = capture_receipt.get("source_document_sha256")
    if not isinstance(source_digest, str) or not re.fullmatch(r"[0-9a-f]{64}", source_digest):
        raise AdapterError("Schematic page source digest is invalid.")
    try:
        captured_at = datetime.fromisoformat(capture_receipt["captured_at_utc"].replace("Z", "+00:00"))
    except ValueError as exc:
        raise AdapterError("Schematic netlist capture timestamp is invalid.") from exc
    if captured_at.tzinfo is None:
        raise AdapterError("Schematic netlist capture timestamp must include a timezone.")
    editor_version = capture_receipt.get("editor_version")
    if editor_version is not None and not isinstance(editor_version, str):
        raise AdapterError("Schematic netlist capture editor version is invalid.")

    native_meta = capture_receipt.get("native_netlist")
    if not isinstance(native_meta, Mapping) or set(native_meta) != {"format", "sha256", "bytes"}:
        raise AdapterError("Schematic netlist capture metadata is invalid.")
    if (native_meta.get("format") != "JLCEDA" or native_meta.get("sha256") != native.source_sha256 or
            type(native_meta.get("bytes")) is not int or native_meta["bytes"] != native_bytes or
            native.project_id != capture_receipt["project_uuid"]):
        raise AdapterError("Schematic netlist bytes do not match their capture receipt.")
    if (board.pcb_document_uuid != capture_receipt["pcb_uuid"] or
            board.schematic_uuid != capture_receipt["schematic_uuid"] or
            not any(page.uuid == capture_receipt["document_uuid"] for page in schematic.pages)):
        raise AdapterError("Captured schematic page and Board identities do not match the selected archive.")

    comparison = compare_board_to_jlc_netlist(board, project.source_sha256, native,
                                               sample_limit=sample_limit)
    return {
        "status": comparison.status.value,
        "comparison_scope": "native schematic pin/net declarations against archive PCB physical pad/net declarations",
        "source_sha256": comparison.source_sha256,
        "native_netlist_sha256": comparison.native_netlist_sha256,
        "capture_kind": "schematic",
        "project_uuid": capture_receipt["project_uuid"],
        "board_uuid": board.uuid,
        "pcb_document_uuid": board.pcb_document_uuid,
        "schematic_uuid": schematic.uuid,
        "schematic_page_uuid": capture_receipt["document_uuid"],
        "editor_version": editor_version,
        "captured_at_utc": capture_receipt["captured_at_utc"],
        "source_document_sha256": source_digest,
        "source_pad_instances": comparison.source_pad_instances,
        "native_pin_instances": comparison.native_pad_instances,
        "matched_instances": comparison.matched_instances,
        "missing_instances": comparison.missing_instances,
        "extra_instances": comparison.extra_instances,
        "mismatch_samples": list(comparison.mismatch_samples),
        "geometric_candidate_status": compare_schematic_to_pcb(project, board_uuid)["status"],
    }


def summarize_ir(project: ProjectIR, board_uuid: str | None = None) -> dict[str, Any]:
    selected = [board for board in project.boards if board_uuid is None or board.uuid == board_uuid]
    if board_uuid is not None and not selected:
        raise AdapterError("Requested board UUID is not present in the IR project.")
    diagnostics = validate_ir(project)
    return {
        "ir_schema_version": project.schema_version,
        "source_sha256": project.source_sha256,
        "source_format": project.source_format,
        "source_editor_version": project.source_editor_version,
        "conversion_status": project.audit.status.value,
        "semantic_coverage": project.audit.semantic_coverage.value,
        "source_records": project.audit.source_record_count,
        "preserved_records": project.audit.preserved_record_count,
        "opaque_records": project.audit.opaque_record_count,
        "record_reference_only_count": project.audit.record_reference_only_count,
        "native_payload_sha256": project.native_payload_sha256,
        "verification_result_count": len(project.verification_results),
        "unmapped_rules": sum(len(board.native_rules) for board in selected),
        "native_document_count": len(project.native_documents),
        "diagnostic_count": len(diagnostics),
        "error_count": sum(item.level == DiagnosticLevel.ERROR for item in diagnostics),
        "boards": [{
            "board_uuid": board.uuid, "pcb_document_uuid": board.pcb_document_uuid,
            "schematic_uuid": board.schematic_uuid, "enabled_layers": sum(layer.enabled is True and layer.is_copper for layer in board.layers),
            "component_count": len(board.components), "pad_net_instance_count": len(board.pads),
            "net_count": len(board.nets), "geometry_record_count": len(board.geometry),
            "unmapped_rule_record_count": len(board.native_rules),
            "candidate_pin_pad_bindings": len(board.pin_pad_bindings),
        } for board in selected],
        "schematics": [{
            "schematic_uuid": schematic.uuid, "board_uuid": schematic.board_uuid,
            "page_count": len(schematic.pages), "component_count": sum(len(page.components) for page in schematic.pages),
            "symbol_pin_count": sum(len(page.pins) for page in schematic.pages),
            "schematic_net_group_count": len(schematic.nets),
            "candidate_net_count": sum(net.status == EvidenceStatus.CANDIDATE for net in schematic.nets),
            "unresolved_pin_count": sum(pin.connection_status == EvidenceStatus.UNKNOWN
                                         for page in schematic.pages for pin in page.pins),
            "candidate_pin_count": sum(pin.connection_status == EvidenceStatus.CANDIDATE
                                         for page in schematic.pages for pin in page.pins),
        } for schematic in project.schematics if board_uuid is None or schematic.board_uuid == board_uuid],
    }


def compare_schematic_to_pcb(project: ProjectIR, board_uuid: str) -> dict[str, Any]:
    board = next((item for item in project.boards if item.uuid == board_uuid), None)
    if board is None:
        raise AdapterError("Requested Board UUID is not present in the IR project.")
    schematic = next((item for item in project.schematics if item.uuid == board.schematic_uuid), None)
    if schematic is None:
        raise AdapterError("Board has no unique associated schematic in the IR project.")

    pin_to_nets: dict[tuple[str, str], set[str]] = defaultdict(set)
    conflicting_keys: set[tuple[str, str]] = set()
    for net in schematic.nets:
        for endpoint in net.endpoints:
            if not endpoint.reference or not endpoint.pin_number or endpoint.status not in {
                EvidenceStatus.DERIVED, EvidenceStatus.CANDIDATE,
            }:
                continue
            key = (endpoint.reference, endpoint.pin_number)
            if net.status == EvidenceStatus.CONFLICT:
                conflicting_keys.add(key)
            else:
                pin_to_nets[key].add(net.id)
    pcb_pad_nets: dict[tuple[str, str], set[str]] = defaultdict(set)
    for pad in board.pads:
        if pad.reference and pad.logical_number and pad.net_name:
            pcb_pad_nets[(pad.reference, pad.logical_number)].add(pad.net_name)
    common_keys = sorted(set(pin_to_nets) & set(pcb_pad_nets))
    missing_schematic = sorted(set(pcb_pad_nets) - set(pin_to_nets))
    missing_pcb = sorted(set(pin_to_nets) - set(pcb_pad_nets))
    ambiguous = [key for key in common_keys if key in conflicting_keys or
                 len(pin_to_nets[key]) != 1 or len(pcb_pad_nets[key]) != 1]
    comparable = [key for key in common_keys if key not in set(ambiguous)]
    pair_agreement = pair_conflicts = 0
    for index, left in enumerate(comparable):
        for right in comparable[index + 1:]:
            if ((next(iter(pin_to_nets[left])) == next(iter(pin_to_nets[right]))) ==
                    (next(iter(pcb_pad_nets[left])) == next(iter(pcb_pad_nets[right])))):
                pair_agreement += 1
            else:
                pair_conflicts += 1
    if missing_schematic or missing_pcb or ambiguous:
        status = ValidationStatus.PARTIAL
    elif pair_conflicts:
        status = ValidationStatus.PARTIAL
    elif any(pin.connection_status in {EvidenceStatus.UNKNOWN, EvidenceStatus.CANDIDATE}
             for page in schematic.pages for pin in page.pins):
        status = ValidationStatus.PARTIAL
    else:
        status = ValidationStatus.PASS
    return {
        "status": status.value,
        "board_uuid": board.uuid,
        "schematic_uuid": schematic.uuid,
        "matched_reference_pin_keys": len(common_keys),
        "comparable_reference_pin_keys": len(comparable),
        "missing_schematic_keys": len(missing_schematic),
        "missing_pcb_keys": len(missing_pcb),
        "ambiguous_keys": len(ambiguous),
        "pairwise_net_partition_agreements": pair_agreement,
        "pairwise_net_partition_conflicts": pair_conflicts,
        "candidate_schematic_pin_count": sum(
            pin.connection_status == EvidenceStatus.CANDIDATE
            for page in schematic.pages for pin in page.pins
        ),
        "unresolved_schematic_pin_count": sum(
            pin.connection_status == EvidenceStatus.UNKNOWN
            for page in schematic.pages for pin in page.pins
        ),
        "evidence": "Schematic nets are geometrically derived from SCH_PAGE WIRE/LINE, symbol pin anchors and named net ports. PCB nets are declared PAD_NET values.",
    }


_SEMANTIC_RECORD_TYPES = {
    "BOARD": {"META"}, "SCH": {"META"},
    "SCH_PAGE": {"META", "COMPONENT", "ATTR", "WIRE", "LINE"},
    "SYMBOL": {"META", "ATTR", "PART", "PIN"},
    "DEVICE": {"META"}, "FOOTPRINT": {"META", "PAD"},
    "PCB": {"META", "COMPONENT", "PAD_NET", "NET", "LAYER", "LAYER_PHYS", "LINE", "ARC", "VIA"},
}
