"""Extract exact schematic-to-pad declarations from EAGLE XML projects."""
from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any, Mapping
import xml.etree.ElementTree as ET


def extract_eagle_schematic_connectivity(path: str | Path) -> dict[str, Any]:
    """Resolve EAGLE net pinrefs through each device's explicit Pin-to-Pad map."""
    source_path = Path(path)
    source_bytes = source_path.read_bytes()
    source_sha256 = hashlib.sha256(source_bytes).hexdigest()
    root = ET.fromstring(source_bytes)
    schematic = root.find("./drawing/schematic")
    if schematic is None:
        raise ValueError(f"{source_path.name}: EAGLE schematic node is absent.")

    libraries = _library_index(schematic)
    diagnostics: list[str] = []
    net_name_by_pin: dict[tuple[str, str, str], str] = {}
    endpoints_by_net: dict[str, set[tuple[str, str, str]]] = {}
    for net in schematic.findall("./sheets/sheet/nets/net"):
        net_name = net.get("name")
        if not net_name:
            diagnostics.append("EAGLE schematic contains a Net without a name.")
            continue
        endpoints = endpoints_by_net.setdefault(net_name, set())
        for pinref in net.findall("./segment/pinref"):
            reference = pinref.get("part")
            gate = pinref.get("gate")
            pin_name = pinref.get("pin")
            if not all((reference, gate, pin_name)):
                diagnostics.append("EAGLE pinref lacks an exact part, gate, or pin name.")
                continue
            endpoint = (reference, gate, pin_name)
            previous = net_name_by_pin.get(endpoint)
            if previous is not None and previous != net_name:
                diagnostics.append(
                    f"EAGLE pin {reference}/{gate}/{pin_name} appears on multiple Nets."
                )
                continue
            net_name_by_pin[endpoint] = net_name
            endpoints.add(endpoint)

    net_ids = {
        name: "net:" + hashlib.sha256(json.dumps(
            {
                "name": name,
                "endpoints": [list(item) for item in sorted(endpoints)],
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")).hexdigest()[:24]
        for name, endpoints in endpoints_by_net.items()
    }

    components = []
    unresolved_pad_mappings: list[dict[str, Any]] = []
    unresolved_on_board_pins: list[dict[str, Any]] = []
    physical_pad_mapping_count = 0
    part_references: set[str] = set()
    for part in schematic.findall("./parts/part"):
        reference = part.get("name")
        library_name = part.get("library")
        deviceset_name = part.get("deviceset")
        device_name = part.get("device") or ""
        if not all((reference, library_name, deviceset_name)):
            diagnostics.append("EAGLE part lacks an exact reference, library, or deviceset.")
            continue
        if reference in part_references:
            diagnostics.append(f"EAGLE schematic repeats part reference {reference}.")
            continue
        part_references.add(reference)

        library = libraries.get(library_name)
        deviceset = _named_child(library, "devicesets/deviceset", deviceset_name)
        device = _named_child(deviceset, "devices/device", device_name)
        if library is None or deviceset is None or device is None:
            diagnostics.append(
                f"EAGLE part {reference} does not resolve to an exact library device definition."
            )
            components.append({
                "reference": reference,
                "schematic_component_id": reference,
                "value": part.get("value"),
                "library": library_name,
                "deviceset": deviceset_name,
                "device": device_name,
                "footprint": None,
                "on_board": False,
                "pins": [],
                "physical_pad_map": [],
                "device_resolution_status": "unresolved",
            })
            continue

        package_name = device.get("package") or None
        footprint_id = f"{library_name}:{package_name}" if package_name else None
        package = _named_child(library, "packages/package", package_name) if package_name else None
        package_pad_names = {
            pad.get("name")
            for tag in ("pad", "smd")
            for pad in (package.findall(f"./{tag}") if package is not None else [])
            if pad.get("name")
        }
        if package_name and package is None:
            diagnostics.append(
                f"EAGLE Device package {library_name}:{package_name} is unresolved for {reference}."
            )
        gate_symbols: dict[str, str] = {}
        for gate in deviceset.findall("./gates/gate"):
            gate_name = gate.get("name")
            symbol_name = gate.get("symbol")
            if not gate_name or not symbol_name:
                diagnostics.append(f"EAGLE deviceset for {reference} has an incomplete Gate mapping.")
                continue
            if gate_name in gate_symbols:
                diagnostics.append(f"EAGLE deviceset for {reference} repeats Gate {gate_name}.")
                continue
            gate_symbols[gate_name] = symbol_name
        symbol_pins: dict[tuple[str, str], dict[str, Any]] = {}
        for gate_name, symbol_name in gate_symbols.items():
            symbol = _named_child(library, "symbols/symbol", symbol_name)
            if symbol is None:
                diagnostics.append(
                    f"EAGLE gate {reference}/{gate_name} has no exact Symbol definition."
                )
                continue
            for pin in symbol.findall("./pin"):
                pin_name = pin.get("name")
                if not pin_name:
                    diagnostics.append(f"EAGLE Symbol pin on {reference}/{gate_name} has no name.")
                    continue
                pin_key = (gate_name, pin_name)
                if pin_key in symbol_pins:
                    diagnostics.append(f"EAGLE Symbol repeats Pin {reference}/{gate_name}/{pin_name}.")
                    continue
                symbol_pins[pin_key] = {
                    "gate": gate_name,
                    "name": pin_name,
                    "direction": pin.get("direction"),
                }

        pad_names_by_pin: dict[tuple[str, str], list[str]] = {}
        for connection in device.findall("./connects/connect"):
            gate_name = connection.get("gate")
            pin_name = connection.get("pin")
            pad_names = (connection.get("pad") or "").split()
            if not gate_name or not pin_name or not pad_names:
                diagnostics.append(f"EAGLE device mapping for {reference} is incomplete.")
                continue
            if len(pad_names) != len(set(pad_names)):
                diagnostics.append(
                    f"EAGLE device mapping repeats a physical Pad for {reference}/{gate_name}/{pin_name}."
                )
                continue
            key = (gate_name, pin_name)
            if key in pad_names_by_pin:
                diagnostics.append(
                    f"EAGLE device mapping repeats Pin {reference}/{gate_name}/{pin_name}."
                )
                continue
            pad_names_by_pin[key] = pad_names
            if key not in symbol_pins:
                diagnostics.append(
                    f"EAGLE device mapping references an absent Symbol pin {reference}/{gate_name}/{pin_name}."
                )
            for pad_name in pad_names:
                if pad_name not in package_pad_names:
                    diagnostics.append(
                        f"EAGLE device mapping references absent package Pad {reference}/{pad_name}."
                    )

        logical_pins = []
        physical_pad_map: dict[str, dict[str, Any]] = {}
        for key, pin in sorted(symbol_pins.items()):
            net_name = net_name_by_pin.get((reference, key[0], key[1]))
            mapped_pads = pad_names_by_pin.get(key, [])
            explicit_no_connect = str(pin.get("direction") or "").casefold() == "nc"
            if package_name and net_name is None and not explicit_no_connect:
                unresolved_on_board_pins.append({
                    "reference": reference,
                    "gate": key[0],
                    "pin": key[1],
                    "pad_names": list(mapped_pads),
                })
            if package_name and net_name is not None and explicit_no_connect:
                diagnostics.append(
                    f"EAGLE pin {reference}/{key[0]}/{key[1]} is both connected and marked no-connect."
                )
            if package_name and net_name is not None and not mapped_pads:
                diagnostics.append(
                    f"Connected EAGLE pin {reference}/{key[0]}/{key[1]} has no Device-to-Pad mapping."
                )
            status = (
                "connected" if net_name is not None
                else "explicit_no_connect" if explicit_no_connect
                else "unresolved_unconnected"
            )
            logical_pins.append({
                **pin,
                "net_id": net_ids.get(net_name),
                "net_names": [net_name] if net_name is not None else [],
                "status": status,
                "pad_names": list(mapped_pads),
            })
            if package_name and not mapped_pads:
                continue
            for pad_name in mapped_pads:
                entry = physical_pad_map.setdefault(pad_name, {
                    "number": pad_name,
                    "logical_pins": [],
                    "net_id": net_ids.get(net_name),
                    "net_names": [net_name] if net_name is not None else [],
                    "status": status,
                })
                if entry["net_id"] != net_ids.get(net_name):
                    diagnostics.append(
                        f"EAGLE physical Pad {reference}/{pad_name} maps to incompatible Nets."
                    )
                entry["logical_pins"].append({"gate": key[0], "pin": key[1]})
                physical_pad_mapping_count += 1
                if status == "unresolved_unconnected":
                    unresolved_pad_mappings.append({
                        "reference": reference,
                        "pad": pad_name,
                        "logical_pin": {"gate": key[0], "pin": key[1]},
                    })

        components.append({
            "reference": reference,
            "schematic_component_id": reference,
            "value": part.get("value"),
            "library": library_name,
            "deviceset": deviceset_name,
            "device": device_name,
            "footprint": footprint_id,
            "on_board": package_name is not None,
            "pins": logical_pins,
            "physical_pad_map": [
                physical_pad_map[name] for name in sorted(physical_pad_map)
            ],
            "device_resolution_status": "observed",
        })

    known_pinrefs = {
        (component["reference"], pin["gate"], pin["name"])
        for component in components
        for pin in component["pins"]
    }
    for reference, gate_name, pin_name in sorted(set(net_name_by_pin) - known_pinrefs):
        diagnostics.append(
            f"EAGLE Net pinref {reference}/{gate_name}/{pin_name} does not resolve to a logical Pin."
        )

    nets = [
        {
            "net_id": net_ids[name],
            "name": name,
            "endpoints": [list(endpoint) for endpoint in sorted(endpoints)],
        }
        for name, endpoints in sorted(endpoints_by_net.items())
    ]
    if unresolved_on_board_pins:
        diagnostics.append(
            f"{len(unresolved_on_board_pins)} on-board logical pins have no Net and no explicit no-connect declaration."
        )
    return {
        "status": "observed" if not diagnostics else "incomplete",
        "format": "EAGLE",
        "source_id": source_path.as_posix(),
        "source_sha256": source_sha256,
        "component_count": len(components),
        "logical_pin_count": sum(len(component["pins"]) for component in components),
        "physical_pad_mapping_count": physical_pad_mapping_count,
        "unconnected_physical_pad_mapping_count": len(unresolved_pad_mappings),
        "unconnected_physical_pad_mappings": unresolved_pad_mappings,
        "unconnected_on_board_pin_count": len(unresolved_on_board_pins),
        "unconnected_on_board_pins": unresolved_on_board_pins,
        "net_count": len(nets),
        "components": components,
        "nets": nets,
        "diagnostics": diagnostics,
        "source_scope": "EAGLE parts, device/gate/pin definitions, explicit Device-to-Pad mappings, and schematic Net pinrefs",
    }


def extract_eagle_footprint_geometry(path: str | Path) -> dict[str, Any]:
    """Read EAGLE package-local physical pads and signal names, excluding placed poses."""
    source_path = Path(path)
    source_bytes = source_path.read_bytes()
    source_sha256 = hashlib.sha256(source_bytes).hexdigest()
    root = ET.fromstring(source_bytes)
    board = root.find("./drawing/board")
    if board is None:
        raise ValueError(f"{source_path.name}: EAGLE board node is absent.")

    libraries = _library_index(board)
    diagnostics: list[str] = []
    geometry_diagnostics: list[dict[str, Any]] = []
    active_copper_layers = _eagle_active_copper_layers(board)
    net_by_pad: dict[tuple[str, str], str] = {}
    for signal in board.findall("./signals/signal"):
        net_name = signal.get("name")
        if not net_name:
            diagnostics.append("EAGLE board contains a signal without a name.")
            continue
        for contact in signal.findall("./contactref"):
            reference = contact.get("element")
            pad_name = contact.get("pad")
            if not reference or not pad_name:
                diagnostics.append("EAGLE board contactref lacks an exact element or pad.")
                continue
            key = (reference, pad_name)
            previous = net_by_pad.get(key)
            if previous is not None and previous != net_name:
                diagnostics.append(f"EAGLE board Pad {reference}/{pad_name} appears on multiple signals.")
                continue
            net_by_pad[key] = net_name

    footprints = []
    for element in board.findall("./elements/element"):
        reference = element.get("name")
        library_name = element.get("library")
        package_name = element.get("package")
        if not all((reference, library_name, package_name)):
            diagnostics.append("EAGLE board element lacks an exact reference/library/package identity.")
            continue
        library = libraries.get(library_name)
        package = _named_child(library, "packages/package", package_name)
        if package is None:
            diagnostics.append(f"EAGLE package {library_name}:{package_name} is unresolved for {reference}.")
            footprints.append({
                "reference": reference,
                "schematic_component_id": reference,
                "lib_id": f"{library_name}:{package_name}",
                "footprint_instance_id": f"{reference}:{library_name}:{package_name}",
                "geometry_status": "unknown",
                "geometry_reason": "Package definition is unavailable in the board library table.",
                "pads": [],
                "source_id": source_path.as_posix(),
                "source_sha256": source_sha256,
            })
            continue

        pads = []
        occurrences: dict[tuple[str, str], int] = {}
        for pad in list(package.findall("./pad")) + list(package.findall("./smd")):
            pad_name = pad.get("name")
            if not pad_name:
                diagnostics.append(f"EAGLE package {library_name}:{package_name} has an unnamed physical pad.")
                continue
            kind = "thru_hole" if pad.tag == "pad" else "smd"
            occurrence_key = (kind, pad_name)
            occurrence = occurrences.get(occurrence_key, 0)
            occurrences[occurrence_key] = occurrence + 1
            width = _optional_float(pad.get("diameter") if kind == "thru_hole" else pad.get("dx"))
            height = width if kind == "thru_hole" else _optional_float(pad.get("dy"))
            x = _optional_float(pad.get("x"))
            y = _optional_float(pad.get("y"))
            net_name = net_by_pad.get((reference, pad_name))
            shape = _eagle_pad_shape(pad, kind)
            if shape == "unknown":
                width = None
                height = None
            layer = pad.get("layer") if kind == "smd" else None
            drill = _optional_float(pad.get("drill")) if kind == "thru_hole" else None
            rotation = _eagle_rotation(pad.get("rot"))
            geometry_issues = []
            if None in (width, height, x, y):
                geometry_issues.append("local position or pad dimensions are not numeric")
            if (width is not None and width <= 0) or (height is not None and height <= 0):
                geometry_issues.append("pad dimensions are not positive")
                width = None
                height = None
            if shape == "unknown":
                geometry_issues.append("pad shape is unsupported or invalid")
            if rotation is None:
                geometry_issues.append("pad rotation contains unsupported mirror/spin syntax")
            if kind == "thru_hole" and drill is None:
                geometry_issues.append("through-hole drill diameter is not numeric")
            elif drill is not None and drill <= 0:
                geometry_issues.append("through-hole drill diameter is not positive")
                drill = None
            if kind == "thru_hole" and active_copper_layers is None:
                geometry_issues.append("active copper layer stack is unavailable or invalid")
            if kind == "smd" and layer not in {"1", "16"}:
                geometry_issues.append("SMD copper layer is not a recognized outer copper layer")
            if geometry_issues:
                geometry_diagnostics.append({
                    "reference": reference,
                    "pad": pad_name,
                    "reasons": geometry_issues,
                })
            copper_layers = []
            if kind == "thru_hole":
                copper_layers = active_copper_layers or []
            elif layer in {"1", "16"}:
                copper_layers = [_eagle_copper_layer(layer)]
            pads.append({
                "primitive_id": f"{reference}:{kind}:{pad_name}:{occurrence}",
                "number": pad_name,
                "type": kind,
                "shape": shape,
                "local_x_mm": x,
                "local_y_mm": y,
                "width_mm": width,
                "height_mm": height,
                "local_rotation_degrees": rotation,
                "local_rotation_raw": pad.get("rot"),
                "hole_diameter_mm": drill,
                "plated": kind == "thru_hole",
                "layers": copper_layers,
                "net_name": net_name,
                "geometry_status": "observed" if not geometry_issues else "unknown",
                "geometry_is_conservative": shape == "custom",
            })

        footprints.append({
            "reference": reference,
            "schematic_component_id": reference,
            "lib_id": f"{library_name}:{package_name}",
            "footprint_instance_id": f"{reference}:{library_name}:{package_name}",
            "geometry_status": "unknown",
            "geometry_reason": "EAGLE package data does not define a verified placement courtyard.",
            "pads": pads,
            "source_id": source_path.as_posix(),
            "source_sha256": source_sha256,
            "source_scope": "Package-local pad geometry and declared signal names only; element x/y/rotation and routes are not read",
        })

    return {
        "status": "observed" if not diagnostics else "incomplete",
        "pad_geometry_status": "observed" if not geometry_diagnostics else "incomplete",
        "format": "EAGLE",
        "source_id": source_path.as_posix(),
        "source_sha256": source_sha256,
        "component_count": len(footprints),
        "physical_pad_count": sum(len(item["pads"]) for item in footprints),
        "copper_layers": active_copper_layers,
        "components": footprints,
        "diagnostics": diagnostics,
        "pad_geometry_diagnostics": geometry_diagnostics,
        "source_scope": "EAGLE board element identities, package-local physical pads and signal-to-pad declarations; no placed poses or route geometry",
    }


def compare_eagle_schematic_to_board(
    schematic: Mapping[str, Any],
    board: Mapping[str, Any],
) -> dict[str, Any]:
    """Check EAGLE Device.connect Pin-to-Pad mappings against board signal contacts."""
    result: dict[str, Any] = {
        "status": "fail",
        "mapped_pad_connectivity_status": "fail",
        "inventory_status": "incomplete",
        "missing_components": [],
        "extra_components": [],
        "unresolved_schematic_connections": [],
        "unresolved_schematic_pins": [],
        "identity_mismatches": [],
        "package_mismatches": [],
        "missing_pads": [],
        "extra_pads": [],
        "pad_net_mismatches": [],
        "net_partition_mismatches": [],
        "unresolved_device_mappings": [],
        "unconnected_mapped_pad_count": 0,
        "schematic_diagnostics": list(schematic.get("diagnostics", [])),
        "board_diagnostics": list(board.get("diagnostics", [])),
        "diagnostics": list(board.get("diagnostics", [])),
    }
    schematic_components = _unique_index(
        schematic.get("components", []), "reference", "EAGLE schematic"
    )
    board_components = _unique_index(
        board.get("components", []), "reference", "EAGLE board"
    )
    expected = {
        reference: component
        for reference, component in schematic_components.items()
        if component.get("on_board") is True
    }
    expected_refs = set(expected)
    board_refs = set(board_components)
    result["missing_components"] = sorted(expected_refs - board_refs)
    result["extra_components"] = sorted(board_refs - expected_refs)
    result["unresolved_schematic_connections"] = list(
        schematic.get("unconnected_physical_pad_mappings", [])
    )
    result["unresolved_schematic_pins"] = list(
        schematic.get("unconnected_on_board_pins", [])
    )
    result["unresolved_schematic_connections"] = list(
        schematic.get("unconnected_physical_pad_mappings", [])
    )

    source_net_by_pad: dict[tuple[str, str], str | None] = {}
    board_net_by_pad: dict[tuple[str, str], str | None] = {}
    for reference in sorted(expected_refs & board_refs):
        source_component = expected[reference]
        board_component = board_components[reference]
        if source_component.get("schematic_component_id") != board_component.get("schematic_component_id"):
            result["identity_mismatches"].append({"reference": reference})
        source_package = source_component.get("footprint")
        board_package = board_component.get("lib_id")
        if source_package != board_package:
            result["package_mismatches"].append({
                "reference": reference,
                "schematic_package": source_package,
                "board_package": board_package,
            })

        source_pads = source_component.get("physical_pad_map", [])
        source_by_number: dict[str, list[dict[str, Any]]] = {}
        for pad in source_pads:
            source_by_number.setdefault(pad["number"], []).append(pad)
        board_pads = board_component.get("pads", [])
        board_by_number: dict[str, list[dict[str, Any]]] = {}
        for pad in board_pads:
            board_by_number.setdefault(pad["number"], []).append(pad)
        for number in sorted(set(source_by_number) - set(board_by_number)):
            result["missing_pads"].append({"reference": reference, "number": number})
        for number in sorted(set(board_by_number) - set(source_by_number)):
            result["extra_pads"].append({"reference": reference, "number": number})
        for number in sorted(set(source_by_number) & set(board_by_number)):
            source_rows = source_by_number[number]
            expected_net_ids = {row.get("net_id") for row in source_rows}
            expected_net_names = {
                name
                for row in source_rows
                for name in row.get("net_names", [])
            }
            if len(expected_net_ids) != 1:
                result["diagnostics"].append(
                    f"EAGLE schematic Pad {reference}/{number} maps to multiple Nets."
                )
                continue
            expected_net_id = next(iter(expected_net_ids))
            expected_net_name = next(iter(expected_net_names)) if len(expected_net_names) == 1 else None
            actual_rows = board_by_number[number]
            actual_net_names = {row.get("net_name") for row in actual_rows}
            if len(actual_net_names) != 1:
                result["diagnostics"].append(
                    f"EAGLE board Pad {reference}/{number} has inconsistent physical Net assignments."
                )
                continue
            actual_net_name = next(iter(actual_net_names))
            if expected_net_id is None:
                result["unconnected_mapped_pad_count"] += len(actual_rows)
                if actual_net_name is not None:
                    result["pad_net_mismatches"].append({
                        "reference": reference,
                        "number": number,
                        "schematic_net": None,
                        "board_net": actual_net_name,
                    })
            elif expected_net_name is None or actual_net_name != expected_net_name:
                result["pad_net_mismatches"].append({
                    "reference": reference,
                    "number": number,
                    "schematic_net": expected_net_name,
                    "board_net": actual_net_name,
                })
            for occurrence, _ in enumerate(actual_rows):
                endpoint = (reference, number, str(occurrence))
                source_net_by_pad[endpoint] = expected_net_id
                board_net_by_pad[endpoint] = actual_net_name

        for pin in source_component.get("pins", []):
            if pin.get("net_id") is not None and not pin.get("pad_names"):
                result["unresolved_device_mappings"].append({
                    "reference": reference,
                    "gate": pin.get("gate"),
                    "pin": pin.get("name"),
                    "net_names": pin.get("net_names", []),
                })

    connected = [
        endpoint for endpoint, net_id in source_net_by_pad.items()
        if net_id is not None and board_net_by_pad.get(endpoint) is not None
    ]
    for index, left in enumerate(connected):
        for right in connected[index + 1:]:
            same_source = source_net_by_pad[left] == source_net_by_pad[right]
            same_board = board_net_by_pad[left] == board_net_by_pad[right]
            if same_source != same_board:
                result["net_partition_mismatches"].append({
                    "endpoints": [list(left[:2]), list(right[:2])],
                    "schematic_same_net": same_source,
                    "board_same_net": same_board,
                })

    mapping_errors = any(result[key] for key in (
        "identity_mismatches", "package_mismatches", "missing_pads",
        "pad_net_mismatches", "net_partition_mismatches", "unresolved_device_mappings",
        "diagnostics",
    ))
    result["mapped_pad_connectivity_status"] = "pass" if not mapping_errors else "fail"
    result["circuit_completeness_status"] = (
        "pass"
        if schematic.get("status") == "observed"
        and not schematic.get("diagnostics")
        and not result["unresolved_schematic_connections"]
        and not result["unresolved_schematic_pins"]
        else "incomplete"
    )
    result["inventory_status"] = (
        "complete"
        if not result["missing_components"] and not result["extra_components"]
        and not result["extra_pads"]
        else "incomplete"
    )
    result["status"] = (
        "pass"
        if result["mapped_pad_connectivity_status"] == "pass"
        and result["circuit_completeness_status"] == "pass"
        and result["inventory_status"] == "complete"
        else "fail"
    )
    result["counts"] = {
        "schematic_components": len(schematic_components),
        "expected_on_board_components": len(expected),
        "board_components": len(board_components),
        "schematic_logical_pins": schematic.get("logical_pin_count", 0),
        "unresolved_schematic_connections": len(result["unresolved_schematic_connections"]),
        "unresolved_schematic_pins": len(result["unresolved_schematic_pins"]),
        "expected_physical_pad_mappings": sum(
            len(component.get("physical_pad_map", []))
            for component in expected.values()
        ),
        "board_physical_pad_instances": sum(
            len(component.get("pads", [])) for component in board_components.values()
        ),
    }
    return result


def _library_index(section: ET.Element) -> dict[str, ET.Element]:
    result = {}
    for library in section.findall("./libraries/library"):
        name = library.get("name")
        if not name or name in result:
            raise ValueError("EAGLE library table has a missing or duplicate library name.")
        result[name] = library
    return result


def _named_child(parent: ET.Element | None, path: str, name: str) -> ET.Element | None:
    if parent is None:
        return None
    return next((item for item in parent.findall(f"./{path}") if item.get("name") == name), None)


def _unique_index(rows: Any, key: str, label: str) -> dict[str, dict[str, Any]]:
    if not isinstance(rows, list):
        raise ValueError(f"{label} requires an exact component list.")
    result = {}
    for row in rows:
        value = row.get(key) if isinstance(row, dict) else None
        if not isinstance(value, str) or not value or value in result:
            raise ValueError(f"{label} has a missing or duplicate {key}.")
        result[value] = row
    return result


def _optional_float(value: str | None) -> float | None:
    if value is None or not value:
        return None
    try:
        parsed = float(value)
        return parsed if math.isfinite(parsed) else None
    except ValueError:
        return None


def _eagle_rotation(value: str | None) -> float | None:
    if not value:
        return 0.0
    match = re.fullmatch(r"R([+-]?(?:\d+(?:\.\d*)?|\.\d+))", value)
    if match is None:
        return None
    return _optional_float(match.group(1))


def _eagle_pad_shape(pad: ET.Element, kind: str) -> str:
    if kind == "smd":
        roundness = _optional_float(pad.get("roundness", "0"))
        if roundness is None or not 0 <= roundness <= 100:
            return "unknown"
        return "custom" if roundness > 0 else "rect"
    shape = (pad.get("shape") or "round").lower()
    if shape == "round":
        return "circle"
    if shape == "square":
        return "rect"
    if shape in {"long", "offset"}:
        return "unknown"
    if shape == "octagon":
        return "custom"
    return "unknown"


def _eagle_copper_layer(value: str) -> str:
    if value == "1":
        return "F.Cu"
    if value == "16":
        return "B.Cu"
    return f"EAGLE layer {value}"


def _eagle_active_copper_layers(board: ET.Element) -> list[str] | None:
    parameters = [
        param for param in board.findall("./designrules/param")
        if param.get("name") == "layerSetup"
    ]
    if len(parameters) != 1:
        return None
    value = parameters[0].get("value") or ""
    match = re.fullmatch(r"\(\s*(\d+(?:\s*\*\s*\d+)*)\s*\)", value)
    if match is None:
        return None
    identifiers = [part.strip() for part in match.group(1).split("*")]
    if (
        len(identifiers) < 2
        or identifiers[0] != "1"
        or identifiers[-1] != "16"
        or len(set(identifiers)) != len(identifiers)
        or any(not 1 <= int(identifier) <= 16 for identifier in identifiers)
    ):
        return None
    return [_eagle_copper_layer(identifier) for identifier in identifiers]
