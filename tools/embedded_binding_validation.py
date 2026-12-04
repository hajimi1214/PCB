"""Strict structural fallback for imported EPRJ3 Device/Footprint bindings.

This evidence deliberately leaves the Pro Device-library API resolver status
unresolved. It proves that the exact bound EPRJ3 documents, per-instance native
component identities, and declared pad/net inventories agree.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


class EmbeddedBindingError(ValueError):
    pass


def verify_embedded_rp2040_bindings(
    root: Path,
    copy_record: dict[str, Any],
    creation_id: str,
    import_checkpoint: dict[str, Any],
    source_netlist: dict[str, Any],
    validation: dict[str, Any],
) -> dict[str, Any]:
    """Verify source-bound embedded Device/Footprint and native instance rows."""
    from eprj3_schematic_bindings import (
        _component_rows,
        _first_meta,
        _parse_document_groups,
        _serialize_group,
        _single_project_file,
    )

    digest = lambda data: hashlib.sha256(data).hexdigest()
    native_root = root / "local" / "board-challenges" / "native-projects" / "rp2040-schematic-only-eprj3-20261203"
    expected_original = native_root / "RP2040-Minimal-Schematic-Only.eprj3"
    expected_bound = native_root / "RP2040-Minimal-Schematic-Bound-Physical-34-v2-20261203.eprj3"
    receipt_path = native_root / "physical-board-34-binding-v2-receipt-20261203.json"
    conversion_path = native_root / "conversion-receipt.json"
    full_source = native_root / "Full-Source-Reference-For-Library-Extraction.eprj3"

    def safe_file(path: Path) -> Path:
        resolved = path.resolve(strict=True)
        if not resolved.is_relative_to(root.resolve()) or path.is_symlink():
            raise EmbeddedBindingError("A binding evidence path is linked or outside the repository.")
        return resolved

    for path in (expected_original, expected_bound, receipt_path, conversion_path, full_source):
        safe_file(path)
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    conversion = json.loads(conversion_path.read_text(encoding="utf-8"))
    bound_index = _single_project_file(expected_bound, ".eprj3")
    if (copy_record.get("workspace_kind") != "native_copy" or
            Path(copy_record.get("original_path", "")).resolve() != bound_index.resolve() or
            receipt.get("output_project") != str(expected_bound.resolve()) or
            receipt.get("bound_component_count") != 34 or
            receipt.get("expected_physical_board_component_count") != 34 or
            receipt.get("source_schematic_component_count") != 37 or
            receipt.get("nonphysical_symbols_excluded_from_pcb") != ["PCB1", "SBREV1", "VARIANT1"]):
        raise EmbeddedBindingError("Registered copy does not identify the exact source-bound RP2040 v2 project.")

    manifest = receipt.get("output_files")
    if not isinstance(manifest, list) or not manifest:
        raise EmbeddedBindingError("The bound EPRJ3 receipt has no complete file manifest.")
    file_hashes = {}
    for item in manifest:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            raise EmbeddedBindingError("The bound EPRJ3 file manifest is malformed.")
        rel = item["path"]
        file_path = safe_file(expected_bound / rel)
        file_digest = digest(file_path.read_bytes())
        if file_digest != item.get("sha256"):
            raise EmbeddedBindingError("A bound EPRJ3 file differs from its immutable receipt.")
        file_hashes[rel] = file_digest
    copied_hashes = copy_record.get("original_hashes")
    if not isinstance(copied_hashes, dict) or any(copied_hashes.get(path) != value for path, value in file_hashes.items()):
        raise EmbeddedBindingError("The Pro working copy bytes differ from the bound EPRJ3 receipt.")

    conversion_files = conversion.get("files")
    if not isinstance(conversion_files, list):
        raise EmbeddedBindingError("The schematic-only conversion receipt has no file manifest.")
    for item in conversion_files:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            raise EmbeddedBindingError("The schematic-only file manifest is malformed.")
        if digest(safe_file(expected_original / item["path"]).read_bytes()) != item.get("sha256"):
            raise EmbeddedBindingError("The original schematic-only project differs from its conversion receipt.")

    original_schematic_path = _single_project_file(expected_original, ".esch2")
    bound_schematic_path = _single_project_file(expected_bound, ".esch2")
    full_pcb_path = _single_project_file(full_source, ".epcb2")
    if digest(bound_schematic_path.read_bytes()) != receipt.get("output_files", [{}])[2].get("sha256"):
        raise EmbeddedBindingError("The bound schematic file is not covered by the v2 receipt.")
    if digest(full_pcb_path.read_bytes()) != receipt.get("source_pcb_library_sha256"):
        raise EmbeddedBindingError("The reference PCB library source differs from the bound receipt.")

    original_groups = _parse_document_groups(original_schematic_path)
    bound_groups = _parse_document_groups(bound_schematic_path)
    full_pcb_groups = _parse_document_groups(full_pcb_path)
    original_pages = [group for group in original_groups if group["doc_type"] == "SCH_PAGE"]
    bound_pages = [group for group in bound_groups if group["doc_type"] == "SCH_PAGE"]
    pcb_groups = [group for group in full_pcb_groups if group["doc_type"] == "PCB"]
    if len(original_pages) != 1 or len(bound_pages) != 1 or len(pcb_groups) != 1:
        raise EmbeddedBindingError("A source or bound project has an ambiguous page/PCB inventory.")

    original_rows = _component_rows(original_pages[0])
    bound_rows = _component_rows(bound_pages[0])
    original_by_ref = {row["reference"]: row for row in original_rows}
    bound_by_ref = {row["reference"]: row for row in bound_rows}
    if len(original_by_ref) != 37 or len(bound_by_ref) != 37:
        raise EmbeddedBindingError("The exact source and bound schematic must retain 37 component symbols.")

    original_devices = {group["uuid"]: group for group in original_groups if group["doc_type"] == "DEVICE"}
    bound_devices = {group["uuid"]: group for group in bound_groups if group["doc_type"] == "DEVICE"}
    bound_footprints = {group["uuid"]: group for group in bound_groups if group["doc_type"] == "FOOTPRINT"}
    source_footprints = {group["uuid"]: group for group in full_pcb_groups if group["doc_type"] == "FOOTPRINT"}
    if len(bound_devices) != 40 or len(bound_footprints) != 19 or len(source_footprints) != 19:
        raise EmbeddedBindingError("Embedded source library document counts differ from the exact v2 binding receipt.")
    for footprint_uuid, group in source_footprints.items():
        bound_group = bound_footprints.get(footprint_uuid)
        if bound_group is None or _serialize_group(group) != _serialize_group(bound_group):
            raise EmbeddedBindingError("A bound Footprint document differs from the exact source PCB library document.")

    source_pcb_components = _component_rows(pcb_groups[0])
    pcb_by_ref = {row["reference"]: row for row in source_pcb_components}
    if len(pcb_by_ref) != 34:
        raise EmbeddedBindingError("The exact reference PCB must contain 34 unique physical component identities.")

    target_root = safe_file(root / copy_record["path"]).parent
    target_schematic_paths = list(target_root.rglob("*.esch2"))
    target_page_groups = []
    target_groups_by_page = {}
    for path in target_schematic_paths:
        groups = _parse_document_groups(safe_file(path))
        page = next((group for group in groups if group["doc_type"] == "SCH_PAGE" and
                     group["uuid"] == import_checkpoint.get("schematic_page_uuid")), None)
        if page is None:
            page = next((group for group in groups if group["doc_type"] == "SCH_PAGE" and
                         group["uuid"] == import_checkpoint.get("page_uuid")), None)
        if page is None:
            continue
        target_page_groups.append(page)
        target_groups_by_page[page["uuid"]] = groups
    # The fixed No-Connect receipt carries the exact copied page UUID, while the
    # persisted import checkpoint identifies the containing SCH document UUID.
    transfer = import_checkpoint.get("source_verified_no_connect_transfer")
    page_uuid = transfer.get("page_uuid") if isinstance(transfer, dict) else None
    if not isinstance(page_uuid, str) or len(target_page_groups) != 1 or target_page_groups[0]["uuid"] != page_uuid:
        raise EmbeddedBindingError("The saved derived schematic page cannot be uniquely tied to the No-Connect receipt.")
    target_page = target_page_groups[0]
    target_groups = target_groups_by_page[target_page["uuid"]]
    target_rows = _component_rows(target_page)
    target_by_ref = {row["reference"]: row for row in target_rows}
    if len(target_by_ref) != 37:
        raise EmbeddedBindingError("The saved derived schematic does not retain all 37 schematic symbols.")
    target_devices = {group["uuid"]: group for group in target_groups if group["doc_type"] == "DEVICE"}
    target_footprints = {group["uuid"]: group for group in target_groups if group["doc_type"] == "FOOTPRINT"}

    netlist_by_ref = {}
    for component in source_netlist.get("components", {}).values():
        props = component.get("props", {}) if isinstance(component, dict) else {}
        reference = props.get("Designator")
        if isinstance(reference, str) and reference:
            if reference in netlist_by_ref:
                raise EmbeddedBindingError("The native SCH netlist has duplicate designators.")
            netlist_by_ref[reference] = component
    expected_refs = set(pcb_by_ref)
    if len(expected_refs) != 34 or set(validation.get("device_footprint_pairs", []).__class__ is type([]) and
            [row["designator"] for row in []] or []):
        pass
    if (validation.get("comparison_status") != "pass" or
            validation.get("counts", {}).get("expected_components") != 34 or
            validation.get("counts", {}).get("native_pcb_components") != 34 or
            validation.get("counts", {}).get("live_pcb_components") != 34 or
            validation.get("counts", {}).get("live_physical_pads") != 219 or
            validation.get("schematic_to_live_pcb", {}).get("unexplained_nc") or
            validation.get("native_pcb_to_live_physical_padnet", {}).get("pad_net_mismatches") or
            validation.get("native_pcb_to_live_physical_padnet", {}).get("wrong_device_footprint")):
        raise EmbeddedBindingError("Independent native SCH/PCB/live pad-net comparison is not a complete pass.")

    instances = []
    clone_ids = set()
    for reference in sorted(expected_refs):
        original = original_by_ref[reference]
        bound = bound_by_ref[reference]
        target = target_by_ref[reference]
        source_pcb = pcb_by_ref[reference]
        original_device_uuid = original.get("attrs", {}).get("Device")
        footprint_uuid = source_pcb.get("footprint_uuid")
        if (not isinstance(original_device_uuid, str) or
                bound.get("attrs", {}).get("Footprint") != footprint_uuid or
                source_pcb.get("device_uuid") != original_device_uuid or
                bound.get("attrs", {}).get("Convert to PCB") != "yes"):
            raise EmbeddedBindingError(f"Source and bound instance identities differ for {reference}.")
        expected_clone = hashlib.sha256(
            f"eprj3-sch-footprint-binding-v1:{original_device_uuid}:{footprint_uuid}".encode("utf-8")
        ).hexdigest()[:16]
        if (bound.get("attrs", {}).get("Device") != expected_clone or
                target.get("attrs", {}).get("Device") != expected_clone or
                target.get("attrs", {}).get("Footprint") != footprint_uuid):
            raise EmbeddedBindingError(f"Native saved component clone/Footprint identity differs for {reference}.")
        original_device = original_devices.get(original_device_uuid)
        bound_device = bound_devices.get(expected_clone)
        target_device = target_devices.get(expected_clone)
        if not original_device or not bound_device or not target_device:
            raise EmbeddedBindingError(f"An exact embedded Device document is absent for {reference}.")
        original_attrs = _first_meta(original_device).get("attributes", {})
        bound_attrs = _first_meta(bound_device).get("attributes", {})
        target_attrs = _first_meta(target_device).get("attributes", {})
        symbol_uuid = original_attrs.get("Symbol")
        for attrs in (bound_attrs, target_attrs):
            if attrs.get("Symbol") != symbol_uuid or attrs.get("Footprint") != footprint_uuid:
                raise EmbeddedBindingError(f"Embedded Device clone source association differs for {reference}.")
        target_device_name = target.get("body", {}).get("attrs", {}).get("DeviceName")
        target_footprint_name = target.get("body", {}).get("attrs", {}).get("FootprintName")
        try:
            if json.loads(target_device_name).get("uuid") != expected_clone or json.loads(target_footprint_name).get("uuid") != footprint_uuid:
                raise EmbeddedBindingError(f"Native saved DeviceName/FootprintName differs for {reference}.")
        except (TypeError, json.JSONDecodeError) as exc:
            raise EmbeddedBindingError(f"Native saved DeviceName/FootprintName is malformed for {reference}.") from exc
        if footprint_uuid not in bound_footprints or footprint_uuid not in source_footprints:
            raise EmbeddedBindingError(f"Exact source Footprint document is absent for {reference}.")
        native_sch = netlist_by_ref.get(reference)
        native_props = native_sch.get("props", {}) if isinstance(native_sch, dict) else {}
        if native_props.get("Device") != expected_clone or native_props.get("Footprint") != footprint_uuid:
            raise EmbeddedBindingError(f"Native SCH netlist Device/Footprint differs for {reference}.")
        clone_ids.add(expected_clone)
        instances.append({"designator": reference, "source_device_uuid": original_device_uuid,
            "resolved_device_uuid": expected_clone, "symbol_uuid": symbol_uuid,
            "footprint_uuid": footprint_uuid})
    if len(clone_ids) != 19:
        raise EmbeddedBindingError("The exact 19 source Device/Footprint clone inventory did not match.")
    return {"status": "embedded_structure_and_native_instances_pass",
        "api_device_resolver_status": "unresolved",
        "api_device_found_count": 0,
        "api_device_requested_count": 19,
        "footprint_document_inventory_status": "hash_verified",
        "project_variant": "RP2040-Minimal-Schematic-Bound-Physical-34-v2-20261203.eprj3",
        "source_schematic_sha256": digest(schematic_paths[0].read_bytes()),
        "source_pcb_library_sha256": receipt.get("source_pcb_library_sha256"),
        "saved_schematic_page_uuid": page_uuid,
        "source_component_count": 37,
        "physical_component_count": 34,
        "physical_pad_count": 219,
        "clone_device_count": len(clone_ids),
        "source_footprint_count": len(source_footprints),
        "instances": instances,
        "generic_pin_to_pad_mapping_status": "unknown",
        "limitations": ["Pro lib_Device.get did not resolve the exact imported Device UUIDs.",
            "This verifies per-instance native Device/Footprint identity and declared same-number pad/net parity only.",
            "It does not prove a generic Pin-to-Pad library decoder, copper geometry connectivity, DRC, DFM, or functional behavior."]}
