"""Bind exact source-PCB Footprint library documents into a schematic-only EPRJ3 copy.

The source PCB contributes only embedded Footprint/Device library records and
the exact designator-to-footprint identity crosswalk. PCB placement and copper
records are never copied into the target project.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from typing import Any

try:
    from tools.epro2 import Epro2Error, MAX_MEMBER_BYTES, _document_records, _split_log_record
except ModuleNotFoundError:
    from epro2 import Epro2Error, MAX_MEMBER_BYTES, _document_records, _split_log_record


class Eprj3BindingError(ValueError):
    """The two EPRJ3 inputs do not provide an exact safe library crosswalk."""


def bind_source_footprints_into_schematic_project(
    schematic_project: str | Path,
    source_project: str | Path,
    output_project: str | Path,
    *,
    pcb_excluded_nonphysical_designators: list[str] | tuple[str, ...] = (),
) -> dict[str, Any]:
    """Create a new schematic-only EPRJ3 with exact per-instance footprints.

    `source_project` is read only. The new tree contains its FOOTPRINT library
    documents and per-symbol/per-footprint Device associations, but contains
    no source PCB document, component pose, route, via, or copper record.
    """
    schematic_root = Path(schematic_project)
    source_root = Path(source_project)
    requested_output_root = Path(output_project)
    if not schematic_root.is_dir() or not source_root.is_dir():
        raise Eprj3BindingError("Both source EPRJ3 project directories must exist.")
    if requested_output_root.exists() or requested_output_root.is_symlink():
        raise Eprj3BindingError("The new output EPRJ3 destination already exists.")
    schematic_root = schematic_root.resolve(strict=True)
    source_root = source_root.resolve(strict=True)
    output_root = requested_output_root.resolve(strict=False)
    if output_root in (schematic_root, source_root):
        raise Eprj3BindingError("The output EPRJ3 directory must be distinct from both inputs.")
    if _path_is_within(output_root, schematic_root) or _path_is_within(output_root, source_root):
        raise Eprj3BindingError("The output EPRJ3 directory must not be nested inside either input project.")

    schematic_index = _one_index(schematic_root)
    source_index = _one_index(source_root)
    schematic_profile = _read_project_profile(schematic_index)
    source_profile = _read_project_profile(source_index)
    if not isinstance(schematic_profile.get("profile"), dict) or not isinstance(source_profile.get("profile"), dict):
        raise Eprj3BindingError("An EPRJ3 project index has no embedded profile object.")
    if schematic_profile["profile"].get("pcbs"):
        raise Eprj3BindingError("The target must be a schematic-only EPRJ3 with no PCB documents.")
    if len(schematic_profile["profile"].get("schematics", {})) != 1:
        raise Eprj3BindingError("The target must contain exactly one schematic.")
    if len(source_profile["profile"].get("pcbs", {})) != 1:
        raise Eprj3BindingError("The read-only source must contain exactly one PCB document.")

    schematic_pages = _single_project_file(schematic_root, ".esch2")
    source_pcb = _single_project_file(source_root, ".epcb2")
    schematic_docs = _parse_document_groups(schematic_pages)
    pcb_docs = _parse_document_groups(source_pcb)
    page_groups = [group for group in schematic_docs if group["doc_type"] == "SCH_PAGE"]
    pcb_groups = [group for group in pcb_docs if group["doc_type"] == "PCB"]
    if len(page_groups) != 1 or len(pcb_groups) != 1:
        raise Eprj3BindingError("Each input must have exactly one active SCH page or PCB document.")

    sch_symbols = {
        group["uuid"]: group for group in schematic_docs if group["doc_type"] == "SYMBOL"
    }
    sch_devices = {
        group["uuid"]: group for group in schematic_docs if group["doc_type"] == "DEVICE"
    }
    source_footprints = {
        group["uuid"]: group for group in pcb_docs if group["doc_type"] == "FOOTPRINT"
    }
    source_devices = {
        group["uuid"]: group for group in pcb_docs if group["doc_type"] == "DEVICE"
    }
    if not sch_devices or not source_footprints or not source_devices:
        raise Eprj3BindingError("The source libraries do not contain the exact Device/Footprint documents.")

    source_footprint_name_by_uuid = {
        footprint_uuid: _first_meta(group).get("title")
        for footprint_uuid, group in source_footprints.items()
    }
    source_device_footprint_by_uuid = {}
    for device_uuid, group in source_devices.items():
        attributes = _first_meta(group).get("attributes")
        source_footprint_uuid = attributes.get("Footprint") if isinstance(attributes, dict) else None
        if isinstance(source_footprint_uuid, str) and source_footprint_uuid:
            source_device_footprint_by_uuid[device_uuid] = source_footprint_uuid

    source_components = _component_rows(pcb_groups[0])
    source_by_reference = _unique_index(source_components, "reference", "source PCB component")
    schematic_components = _component_rows(page_groups[0])
    schematic_by_reference = _unique_index(schematic_components, "reference", "schematic component")
    excluded_nonphysical = _validate_nonphysical_exclusions(
        schematic_by_reference,
        source_by_reference,
        sch_devices,
        sch_symbols,
        pcb_excluded_nonphysical_designators,
    )

    device_clones: dict[tuple[str, str], dict[str, Any]] = {}
    footprint_documents: dict[str, dict[str, Any]] = {}
    component_patches: dict[str, dict[str, str]] = {}
    matched_references = []
    unbound_physical_references = []
    for component in schematic_components:
        reference = component["reference"]
        named_footprint = component["footprint_name"]
        if named_footprint is None:
            if reference not in excluded_nonphysical and _convert_to_pcb(
                component.get("attrs", {}).get("Convert to PCB")
            ) is not False:
                raise Eprj3BindingError(
                    f"Schematic component {reference} has no exact Footprint and is not explicitly excluded. "
                    "Resolve it or explicitly verify it as a nonphysical source symbol."
                )
            continue
        source_component = source_by_reference.get(reference)
        if source_component is None:
            raise Eprj3BindingError(
                f"Schematic component {reference} names a footprint but has no exact source PCB component."
            )
        source_device_uuid = source_component["device_uuid"]
        footprint_uuid = source_component["footprint_uuid"]
        observed_name = source_footprint_name_by_uuid.get(footprint_uuid)
        pcb_device_footprint = source_device_footprint_by_uuid.get(source_device_uuid)
        if (not isinstance(source_device_uuid, str) or source_device_uuid not in source_devices or
                not isinstance(footprint_uuid, str) or footprint_uuid not in source_footprints or
                observed_name != named_footprint or pcb_device_footprint != footprint_uuid):
            raise Eprj3BindingError(
                f"Schematic component {reference} does not have an exact Device/Footprint/name match on the source PCB."
            )

        schematic_device_uuid = component["device_uuid"]
        device_group = sch_devices.get(schematic_device_uuid)
        if device_group is None:
            raise Eprj3BindingError(f"Schematic component {reference} has no embedded Device document.")
        device_meta = _first_meta(device_group)
        device_attributes = device_meta.get("attributes")
        if not isinstance(device_attributes, dict):
            raise Eprj3BindingError(f"Schematic Device for {reference} has no metadata attributes.")
        symbol_uuid = device_attributes.get("Symbol")
        if not isinstance(symbol_uuid, str) or symbol_uuid not in sch_symbols:
            raise Eprj3BindingError(f"Schematic Device for {reference} has no exact embedded Symbol identity.")

        key = (schematic_device_uuid, footprint_uuid)
        clone = device_clones.get(key)
        if clone is None:
            clone_uuid = hashlib.sha256(
                f"eprj3-sch-footprint-binding-v1:{schematic_device_uuid}:{footprint_uuid}".encode("utf-8")
            ).hexdigest()[:16]
            if clone_uuid in sch_devices or clone_uuid in device_clones:
                raise Eprj3BindingError("A deterministic Device UUID collides with an existing project library item.")
            clone = _clone_device_with_footprint(
                device_group, clone_uuid, footprint_uuid, named_footprint, symbol_uuid
            )
            device_clones[key] = clone
            footprint_documents[footprint_uuid] = source_footprints[footprint_uuid]
        clone_uuid = clone["uuid"]
        component_patches[component["component_id"]] = {
            "device_uuid": clone_uuid,
            "source_device_uuid": schematic_device_uuid,
            "symbol_uuid": symbol_uuid,
            "footprint_uuid": footprint_uuid,
            "footprint_name": named_footprint,
        }
        matched_references.append(reference)

    for component in schematic_components:
        if component["footprint_name"] is None and component["reference"] not in source_by_reference:
            unbound_physical_references.append(component["reference"])

    if not matched_references:
        raise Eprj3BindingError("No schematic components could be bound to exact source PCB Footprint documents.")
    excluded_component_ids = {
        row["component_id"] for reference, row in schematic_by_reference.items()
        if reference in excluded_nonphysical
    }
    patched_page = _patch_page_group(page_groups[0], component_patches, excluded_component_ids)
    _validate_bound_component_bindings(
        patched_page,
        schematic_components,
        component_patches,
        {group["uuid"]: group for group in schematic_docs if group["doc_type"] == "DEVICE"}
        | {group["uuid"]: group for group in device_clones.values()},
    )
    output_docs = []
    output_docs.extend(group for group in schematic_docs if group["doc_type"] == "SYMBOL")
    output_docs.extend(footprint_documents[key] for key in sorted(footprint_documents))
    output_docs.extend(group for group in schematic_docs if group["doc_type"] == "DEVICE")
    output_docs.extend(device_clones[key] for key in sorted(device_clones))
    output_docs.extend(
        group for group in schematic_docs
        if group["doc_type"] not in {"SYMBOL", "DEVICE", "SCH_PAGE"}
    )
    output_docs.append(patched_page)

    output_root.parent.mkdir(parents=True, exist_ok=True)
    stage_root = Path(tempfile.mkdtemp(prefix=f".{output_root.name}.", dir=output_root.parent))
    stage_project = stage_root / output_root.name
    try:
        shutil.copytree(schematic_root, stage_project)
        stage_schematic = stage_project / schematic_pages.relative_to(schematic_root)
        serialized = "\n".join(_serialize_group(group) for group in output_docs) + "\n"
        stage_schematic.write_text(serialized, encoding="utf-8", newline="\n")
        files = _file_manifest(stage_project)
        if any(item["path"].casefold().endswith(".epcb2") for item in files):
            raise Eprj3BindingError("The schematic-only target unexpectedly contains a PCB document.")
        try:
            stage_project.rename(output_root)
        except OSError as exc:
            raise Eprj3BindingError("The new bound EPRJ3 output could not be committed atomically.") from exc
    finally:
        if stage_root.exists():
            shutil.rmtree(stage_root)

    return {
        "status": "schematic_footprint_bindings_created",
        "schematic_source_sha256": _file_sha256(schematic_pages),
        "source_pcb_library_sha256": _file_sha256(source_pcb),
        "source_pcb_components_used": len(matched_references),
        "schematic_only_components_without_source_board_geometry": sorted(unbound_physical_references),
        "bound_component_count": len(matched_references),
        "bound_device_document_count": len(device_clones),
        "embedded_footprint_document_count": len(footprint_documents),
        "nonphysical_symbols_excluded_from_pcb": sorted(excluded_nonphysical),
        "source_schematic_component_count": len(schematic_components),
        "expected_physical_board_component_count": len(matched_references),
        "output_project": str(output_root),
        "output_files": files,
        "reference_pcb_geometry_copied": False,
        "limitations": [
            "Footprint and Device bindings come from the exact reference PCB component identities and local library documents.",
            "The EPRJ3 still requires Pro native SCH import and G0 component/physical-Pad/Net comparison.",
            "Source PCB placements, routes, vias, zones, outline and PCB document are not copied to the target project.",
        ],
    }


def _convert_to_pcb(value: Any) -> bool | None:
    if value is True or isinstance(value, str) and value.strip().casefold() in {"yes", "true", "1"}:
        return True
    if value is False or isinstance(value, str) and value.strip().casefold() in {"no", "false", "0"}:
        return False
    return None


def _validate_nonphysical_exclusions(
    schematic_by_reference: dict[str, dict[str, Any]],
    source_by_reference: dict[str, dict[str, Any]],
    schematic_devices: dict[str, dict[str, Any]],
    schematic_symbols: dict[str, dict[str, Any]],
    requested: list[str] | tuple[str, ...],
) -> set[str]:
    if not isinstance(requested, (list, tuple)) or any(not isinstance(reference, str) or not reference for reference in requested):
        raise Eprj3BindingError("Explicit nonphysical designators must be a list of exact nonempty strings.")
    if len(requested) != len(set(requested)):
        raise Eprj3BindingError("Explicit nonphysical designators must not be duplicated.")

    excluded = set(requested)
    for reference in excluded:
        component = schematic_by_reference.get(reference)
        if component is None:
            raise Eprj3BindingError(f"Explicit nonphysical schematic designator {reference} is absent or ambiguous.")
        if reference in source_by_reference:
            raise Eprj3BindingError(f"Explicit nonphysical designator {reference} exists on the source PCB.")
        if component.get("footprint_name") or component.get("attrs", {}).get("Footprint"):
            raise Eprj3BindingError(f"Explicit nonphysical designator {reference} already has a Footprint binding.")
        if _convert_to_pcb(component.get("attrs", {}).get("Convert to PCB")) is False:
            raise Eprj3BindingError(f"Explicit nonphysical designator {reference} is already explicitly excluded from PCB conversion.")

        device = schematic_devices.get(component.get("device_uuid"))
        if device is None:
            raise Eprj3BindingError(f"Explicit nonphysical designator {reference} has no embedded Device document.")
        device_attributes = _first_meta(device).get("attributes")
        if not isinstance(device_attributes, dict) or device_attributes.get("Footprint"):
            raise Eprj3BindingError(f"Explicit nonphysical designator {reference} has a Device-level Footprint binding.")
        symbol_uuid = device_attributes.get("Symbol")
        if not isinstance(symbol_uuid, str) or symbol_uuid not in schematic_symbols:
            raise Eprj3BindingError(f"Explicit nonphysical designator {reference} has no exact embedded Symbol identity.")
        symbol_group = schematic_symbols.get(symbol_uuid)
        if symbol_group is None:
            raise Eprj3BindingError(f"Explicit nonphysical designator {reference} has no embedded Symbol document.")
        if any(header.get("type") == "PIN" for header, _ in symbol_group["records"]):
            raise Eprj3BindingError(f"Explicit nonphysical designator {reference} has electrical Symbol Pins.")

    return excluded


def _one_index(project_root: Path) -> Path:
    paths = list(project_root.glob("*.eprj3"))
    if len(paths) != 1 or not paths[0].is_file():
        raise Eprj3BindingError("Each EPRJ3 directory must contain exactly one project index file.")
    return paths[0]


def _path_is_within(path: Path, directory: Path) -> bool:
    try:
        path.relative_to(directory)
    except ValueError:
        return False
    return True


def _single_project_file(project_root: Path, suffix: str) -> Path:
    paths = list(project_root.rglob(f"*{suffix}"))
    if len(paths) != 1 or not paths[0].is_file():
        raise Eprj3BindingError(f"Each project must contain exactly one {suffix} file.")
    return paths[0]


def _read_project_profile(index_path: Path) -> dict[str, Any]:
    try:
        value = json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise Eprj3BindingError("An EPRJ3 index is not readable JSON.") from exc
    if not isinstance(value, dict) or not isinstance(value.get("profile"), dict):
        raise Eprj3BindingError("An EPRJ3 index has an unsupported schema.")
    return value


def _parse_document_groups(path: Path) -> list[dict[str, Any]]:
    """Read a snapshot or replay native log history without reviving deleted records."""
    groups: list[dict[str, Any]] = []
    current = None
    parsed_rows: dict[int, tuple[dict[str, Any], Any]] = {}
    seen_documents = set()
    seen_records = set()
    needs_replay = False
    try:
        if path.stat().st_size > MAX_MEMBER_BYTES:
            raise Eprj3BindingError("An EPRJ3 design file exceeds the local byte limit.")
        raw = path.read_bytes()
        if len(raw) > MAX_MEMBER_BYTES:
            raise Eprj3BindingError("An EPRJ3 design file exceeds the local byte limit.")
        lines = raw.decode("utf-8-sig").splitlines()
    except (OSError, UnicodeError) as exc:
        raise Eprj3BindingError("An EPRJ3 design file is not readable UTF-8 text.") from exc
    for number, line in enumerate(lines, start=1):
        if not line:
            continue
        try:
            header, body, _, _ = _split_log_record(
                line, path.name, number, allow_missing_final_bar=number == len(lines),
            )
        except Epro2Error as exc:
            raise Eprj3BindingError(f"An EPRJ3 record at line {number} is malformed: {exc}") from exc
        parsed_rows[number] = (header, body)
        if header["type"] == "DELETE_DOC":
            raise Eprj3BindingError("EPRJ3 document-deletion semantics are not verified for library binding.")
        if not isinstance(body, dict) and body != "":
            raise Eprj3BindingError(f"An EPRJ3 record at line {number} has no object payload.")
        if header["type"] == "DOCHEAD":
            if current is not None:
                groups.append(current)
            doc_type = body.get("docType") if isinstance(body, dict) else None
            doc_uuid = body.get("uuid") if isinstance(body, dict) else None
            if not isinstance(doc_type, str) or not doc_type or not isinstance(doc_uuid, str) or not doc_uuid:
                raise Eprj3BindingError("A DOCHEAD record lacks an exact document type or UUID.")
            identity = (doc_type, doc_uuid)
            needs_replay = needs_replay or identity in seen_documents
            seen_documents.add(identity)
            seen_records = set()
            current = {"doc_type": doc_type, "uuid": doc_uuid, "records": [(header, body)]}
        elif current is None:
            raise Eprj3BindingError("A design file begins with a record before its first DOCHEAD.")
        else:
            # Legacy stateless snapshots may omit record IDs/tickets. They are
            # preserved as-is; any actual history must pass the native resolver.
            if header.get("id") is not None or header["type"] == "META":
                key = (header["type"], json.dumps(header.get("id"), sort_keys=True))
                needs_replay = needs_replay or key in seen_records
                seen_records.add(key)
            needs_replay = needs_replay or body == ""
            current["records"].append((header, body))
    if current is not None:
        groups.append(current)
    if not groups:
        raise Eprj3BindingError("A design file contains no documents.")
    if not needs_replay:
        return groups
    try:
        documents, deletions, _ = _document_records(
            raw, path.name, reject_ambiguous_conflicts=True,
        )
    except Epro2Error as exc:
        raise Eprj3BindingError(f"EPRJ3 native history cannot be resolved exactly: {exc}") from exc
    if deletions:
        raise Eprj3BindingError("EPRJ3 document-deletion semantics are not verified for library binding.")
    # Preserve each winning original header, including unknown native fields,
    # rather than rebuilding it from the resolver's normalized inventory.
    return [
        {
            "doc_type": document["doc_type"],
            "uuid": document["uuid"],
            "records": [parsed_rows[document["header_evidence"]["line"]]] + [
                parsed_rows[record["evidence"]["line"]] for record in document["records"]
            ],
        }
        for document in documents
    ]


def _first_meta(group: dict[str, Any]) -> dict[str, Any]:
    rows = [body for header, body in group["records"] if header.get("type") == "META"]
    if len(rows) != 1:
        raise Eprj3BindingError(f"Embedded {group['doc_type']} document {group['uuid']} must contain one META record.")
    return rows[0]


def _component_rows(group: dict[str, Any]) -> list[dict[str, Any]]:
    attributes: dict[str, dict[str, Any]] = {}
    components = []
    for header, body in group["records"]:
        if header.get("type") == "COMPONENT":
            component_id = header.get("id")
            component_attrs = body.get("attrs")
            if not isinstance(component_id, str) or not component_id or not isinstance(component_attrs, dict):
                raise Eprj3BindingError("A schematic or PCB COMPONENT record is malformed.")
            components.append((component_id, body))
        elif header.get("type") == "ATTR":
            parent = body.get("parentId")
            key = body.get("key")
            if isinstance(parent, str) and isinstance(key, str):
                attributes.setdefault(parent, {})[key] = body.get("value")
    rows = []
    for component_id, body in components:
        attrs = attributes.get(component_id, {})
        reference = attrs.get("Designator")
        if not isinstance(reference, str) or not reference:
            continue
        if group["doc_type"] == "SCH_PAGE":
            component_footprint = body["attrs"].get("FootprintName")
            try:
                footprint = json.loads(component_footprint) if isinstance(component_footprint, str) and component_footprint else None
            except json.JSONDecodeError as exc:
                raise Eprj3BindingError(f"Schematic component {reference} has malformed FootprintName data.") from exc
            footprint_name = footprint.get("name") if isinstance(footprint, dict) else None
        else:
            footprint_name = None
        rows.append({
            "component_id": component_id,
            "reference": reference,
            "device_uuid": attrs.get("Device"),
            "footprint_uuid": attrs.get("Footprint"),
            "footprint_name": footprint_name,
            "body": body,
            "attrs": attrs,
        })
    return rows


def _unique_index(rows: list[dict[str, Any]], key: str, label: str) -> dict[str, dict[str, Any]]:
    result = {}
    for row in rows:
        value = row.get(key)
        if not isinstance(value, str) or not value or value in result:
            raise Eprj3BindingError(f"The {label} identity {key} is missing or duplicated.")
        result[value] = row
    return result


def _clone_device_with_footprint(
    group: dict[str, Any], device_uuid: str, footprint_uuid: str,
    footprint_name: str, symbol_uuid: str,
) -> dict[str, Any]:
    cloned = json.loads(json.dumps(group, ensure_ascii=False))
    for header, body in cloned["records"]:
        if header.get("type") == "DOCHEAD":
            body["uuid"] = device_uuid
        elif header.get("type") == "META":
            attributes = body.get("attributes")
            if not isinstance(attributes, dict) or attributes.get("Symbol") != symbol_uuid:
                raise Eprj3BindingError("Schematic Device Symbol association changed before cloning.")
            attributes["Footprint"] = footprint_uuid
            attributes["FootprintName"] = json.dumps(
                {"uuid": footprint_uuid, "name": footprint_name, "source": ""},
                ensure_ascii=False, separators=(",", ":"),
            )
            body["title"] = footprint_name
    cloned["uuid"] = device_uuid
    return cloned


def _patch_page_group(
    group: dict[str, Any],
    patches: dict[str, dict[str, str]],
    excluded_nonphysical_component_ids: set[str],
) -> dict[str, Any]:
    cloned = json.loads(json.dumps(group, ensure_ascii=False))
    seen = set()
    excluded_seen = set()
    existing_attribute_keys = set()
    attribute_templates = {}
    next_ticket = max((header.get("ticket", 0) for header, _ in cloned["records"]
                       if type(header.get("ticket")) is int), default=0) + 1
    existing_record_ids = {header.get("id") for header, _ in cloned["records"] if isinstance(header.get("id"), str)}
    for header, body in cloned["records"]:
        if header.get("type") == "COMPONENT":
            component_id = header.get("id")
            patch = patches.get(component_id)
            if patch is None:
                continue
            seen.add(component_id)
            attributes = body.get("attrs")
            if not isinstance(attributes, dict):
                raise Eprj3BindingError("Schematic component lost its native component attributes.")
            device_name = attributes.get("DeviceName")
            try:
                device_name_value = json.loads(device_name) if isinstance(device_name, str) else {}
            except json.JSONDecodeError as exc:
                raise Eprj3BindingError("Schematic DeviceName data is malformed.") from exc
            if not isinstance(device_name_value, dict):
                raise Eprj3BindingError("Schematic DeviceName data is not an object.")
            device_name_value["uuid"] = patch["device_uuid"]
            attributes["DeviceName"] = json.dumps(device_name_value, ensure_ascii=False, separators=(",", ":"))
            attributes["FootprintName"] = json.dumps(
                {"uuid": patch["footprint_uuid"], "name": patch["footprint_name"], "source": ""},
                ensure_ascii=False, separators=(",", ":"),
            )
        elif header.get("type") == "ATTR":
            parent_id = body.get("parentId")
            if parent_id in excluded_nonphysical_component_ids:
                existing_attribute_keys.add((parent_id, body.get("key")))
                if body.get("key") in {"Footprint", "Device", "Value"}:
                    attribute_templates[parent_id] = body
                if body.get("key") == "Convert to PCB":
                    excluded_seen.add(parent_id)
                    body["value"] = "no"
            component_patch = patches.get(body.get("parentId"))
            if component_patch is None:
                continue
            if body.get("key") == "Device":
                body["value"] = component_patch["device_uuid"]
            elif body.get("key") == "Footprint":
                body["value"] = component_patch["footprint_uuid"]
    if seen != set(patches):
        raise Eprj3BindingError("The exact schematic page did not preserve all bound component identities.")
    for component_id in sorted(excluded_nonphysical_component_ids):
        if component_id not in excluded_seen:
            template = attribute_templates.get(component_id)
            if not isinstance(template, dict):
                raise Eprj3BindingError("An explicit nonphysical component has no native property template for Convert to PCB.")
            header_id = hashlib.sha256(f"{component_id}:Convert to PCB:no".encode("utf-8")).hexdigest()[:16]
            if header_id in existing_record_ids:
                raise Eprj3BindingError("A deterministic nonphysical-property record ID collides with a native record.")
            new_header = {"type": "ATTR", "ticket": next_ticket, "id": header_id}
            new_body = dict(template)
            new_body["key"] = "Convert to PCB"
            new_body["value"] = "no"
            next_ticket += 1
            cloned["records"].append((new_header, new_body))
            excluded_seen.add(component_id)
    if excluded_seen != excluded_nonphysical_component_ids:
        raise Eprj3BindingError("The exact schematic page did not preserve every explicit nonphysical component property.")
    return cloned


def _validate_bound_component_bindings(
    page_group: dict[str, Any],
    source_components: list[dict[str, Any]],
    patches: dict[str, dict[str, str]],
    device_groups: dict[str, dict[str, Any]],
) -> None:
    """Fail closed if any page instance points at a mismatched Device clone."""
    source_by_id = {component["component_id"]: component for component in source_components}
    component_records = {
        header.get("id"): body
        for header, body in page_group["records"]
        if header.get("type") == "COMPONENT"
    }
    attributes_by_parent: dict[str, dict[str, list[Any]]] = {}
    for header, body in page_group["records"]:
        if header.get("type") != "ATTR":
            continue
        parent_id, key = body.get("parentId"), body.get("key")
        if isinstance(parent_id, str) and isinstance(key, str):
            attributes_by_parent.setdefault(parent_id, {}).setdefault(key, []).append(body.get("value"))

    pair_to_clone: dict[tuple[str, str], str] = {}
    clone_to_pair: dict[str, tuple[str, str]] = {}
    for component_id, patch in patches.items():
        source = source_by_id.get(component_id)
        component_record = component_records.get(component_id)
        attrs = component_record.get("attrs") if isinstance(component_record, dict) else None
        if source is None or not isinstance(attrs, dict):
            raise Eprj3BindingError("A bound schematic instance lost its exact source/component identity.")

        pair = (patch["source_device_uuid"], patch["footprint_uuid"])
        expected_clone_uuid = hashlib.sha256(
            f"eprj3-sch-footprint-binding-v1:{pair[0]}:{pair[1]}".encode("utf-8")
        ).hexdigest()[:16]
        if patch["device_uuid"] != expected_clone_uuid:
            raise Eprj3BindingError("A schematic component references the wrong deterministic Device clone.")
        previous_pair = clone_to_pair.get(expected_clone_uuid)
        if previous_pair is not None and previous_pair != pair:
            raise Eprj3BindingError("Two Device/Footprint pairs collide on one clone identity.")
        clone_to_pair[expected_clone_uuid] = pair
        pair_to_clone[pair] = expected_clone_uuid

        device_values = attributes_by_parent.get(component_id, {})
        if (device_values.get("Device") != [expected_clone_uuid] or
                device_values.get("Footprint") != [patch["footprint_uuid"]]):
            raise Eprj3BindingError("Schematic ATTR Device/Footprint values differ from the selected clone pair.")
        try:
            device_name = json.loads(attrs.get("DeviceName", "{}"))
            footprint_name = json.loads(attrs.get("FootprintName", "{}"))
        except (TypeError, json.JSONDecodeError) as exc:
            raise Eprj3BindingError("Schematic component DeviceName or FootprintName is malformed.") from exc
        if (not isinstance(device_name, dict) or device_name.get("uuid") != expected_clone_uuid or
                not isinstance(footprint_name, dict) or footprint_name.get("uuid") != patch["footprint_uuid"]):
            raise Eprj3BindingError("Schematic component embedded Device/Footprint identities differ from its ATTR records.")

        device_group = device_groups.get(expected_clone_uuid)
        if device_group is None:
            raise Eprj3BindingError("A schematic component references a missing Device clone document.")
        device_attributes = _first_meta(device_group).get("attributes")
        if (not isinstance(device_attributes, dict) or
                device_attributes.get("Footprint") != patch["footprint_uuid"] or
                device_attributes.get("Symbol") != patch["symbol_uuid"]):
            raise Eprj3BindingError("Device clone Symbol/Footprint metadata differs from its schematic component instance.")


def _serialize_group(group: dict[str, Any]) -> str:
    return "\n".join(
        json.dumps(header, ensure_ascii=False, separators=(",", ":")) + "||" +
        json.dumps(body, ensure_ascii=False, separators=(",", ":")) + "|"
        for header, body in group["records"]
    )


def _file_manifest(project_root: Path) -> list[dict[str, Any]]:
    result = []
    for path in sorted(item for item in project_root.rglob("*") if item.is_file()):
        data = path.read_bytes()
        result.append({"path": path.relative_to(project_root).as_posix(),
            "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    return result


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
