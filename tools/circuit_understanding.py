"""Evidence-aware functional-role inference from schematic and pad-net graphs."""
from __future__ import annotations

from collections import defaultdict
import re
from typing import Any, Mapping, Sequence


def infer_functional_roles(
    schematic: Mapping[str, Any],
    footprints: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Infer topology-backed role candidates without using reference designators."""
    if schematic.get("status") != "observed":
        raise ValueError("Functional inference requires a fully parsed schematic net graph.")
    components = schematic.get("components")
    if not isinstance(components, list):
        raise ValueError("Schematic model must contain component records.")
    component_by_reference = {}
    footprint_by_reference = {}
    for component in components:
        reference = component.get("reference") if isinstance(component, dict) else None
        if not isinstance(reference, str) or not reference or reference in component_by_reference:
            raise ValueError("Schematic component references must be exact and unique.")
        component_by_reference[reference] = component
    for footprint in footprints:
        reference = footprint.get("reference") if isinstance(footprint, dict) else None
        if not isinstance(reference, str) or not reference or reference in footprint_by_reference:
            raise ValueError("Footprint references must be exact and unique.")
        footprint_by_reference[reference] = footprint
    if set(component_by_reference) != set(footprint_by_reference):
        raise ValueError("Functional analysis requires matching schematic and footprint identities.")

    pins_by_component = {
        reference: component.get("pins", [])
        for reference, component in component_by_reference.items()
    }
    pin_count = {reference: len(pins) for reference, pins in pins_by_component.items()}
    connected_pins = {
        reference: [pin for pin in pins if pin.get("net_id") is not None]
        for reference, pins in pins_by_component.items()
    }
    neighbors = {reference: defaultdict(int) for reference in component_by_reference}
    net_members = defaultdict(set)
    net_names = defaultdict(set)
    for reference, pins in pins_by_component.items():
        for pin in pins:
            net_id = pin.get("net_id")
            if net_id is None:
                continue
            net_members[net_id].add(reference)
            net_names[net_id].update(pin.get("net_names", []))
    for members in net_members.values():
        for left in members:
            for right in members - {left}:
                neighbors[left][right] += 1

    main_controller_candidates = []
    for reference, component in component_by_reference.items():
        library_id = str(component.get("library_symbol_id") or "")
        if "microcontroller" in library_id.casefold() and pin_count[reference] >= 20:
            main_controller_candidates.append(reference)
    main_controller_candidates.sort(key=lambda ref: (
        -pin_count[ref],
        -len(connected_pins[ref]),
        ref,
    ))
    primary_controller = main_controller_candidates[0] if main_controller_candidates else None

    roles = {reference: [] for reference in component_by_reference}
    for reference in main_controller_candidates:
        roles[reference].append(_role(
            "controller_candidate",
            ("The embedded symbol library class identifies a microcontroller, and the schematic graph shows a high-pin-count device."),
            (reference,),
        ))

    flash_candidates = []
    clock_candidates = []
    regulator_candidates = []
    power_support_candidates = []
    external_interface_candidates = []
    analog_candidates = []
    high_speed_candidates = []

    for reference, component in component_by_reference.items():
        pins = pins_by_component[reference]
        pin_names = {
            _normalize(pin.get("pin_name"))
            for pin in pins
            if isinstance(pin.get("pin_name"), str) and pin.get("pin_name").strip()
        }
        net_labels = {
            name
            for pin in pins
            for name in pin.get("net_names", [])
            if isinstance(name, str)
        }
        library_id = str(component.get("library_symbol_id") or "")
        footprint = footprint_by_reference[reference]
        pad_rows = footprint.get("pads", [])
        shared_with_controller = (
            neighbors[reference].get(primary_controller, 0)
            if primary_controller is not None and reference != primary_controller else 0
        )

        serial_signals = sum(bool(_matches_serial_signal(name)) for name in pin_names)
        if primary_controller and pin_count[reference] >= 6 and serial_signals >= 3 and shared_with_controller >= 3:
            role = _role(
                "serial_memory_candidate",
                "A multi-pin component shares at least three nets with the inferred controller and its symbol pin roles match a serial-memory bus topology.",
                (reference, primary_controller),
            )
            roles[reference].append(role)
            flash_candidates.append(reference)

        clock_pin_count = sum(bool(_matches_clock_signal(name)) for name in pin_names)
        is_timing_library = "frequency_timing" in library_id.casefold() or "crystal" in library_id.casefold()
        if primary_controller and is_timing_library and 2 <= pin_count[reference] <= 6 and (
            clock_pin_count >= 2 or shared_with_controller >= 2
        ):
            roles[reference].append(_role(
                "clock_source_candidate",
                "The component has multiple oscillator/clock signal endpoints and shares clock connectivity with the inferred controller.",
                (reference, primary_controller),
            ))
            clock_candidates.append(reference)

        power_input_count = sum(
            str(pin.get("electrical_type", "")).casefold() in {"power_in", "power input"}
            for pin in pins
        )
        power_output_count = sum(
            str(pin.get("electrical_type", "")).casefold() in {"power_out", "power output"}
            for pin in pins
        )
        power_role_pins = sum(bool(_matches_power_role(name)) for name in pin_names)
        connected_label_set = {_normalize(name) for name in net_labels}
        has_power_net = any(
            label in {"gnd", "vcc", "vdd", "vbus"}
            or label.startswith("+")
            for label in connected_label_set
        )
        normalized_library = _normalize(library_id)
        is_power_library = "integratedcircuits" in normalized_library and "power" in normalized_library
        if is_power_library and pin_count[reference] >= 3 and (
            power_output_count >= 1 and power_input_count >= 1
            or power_role_pins >= 2 and len(connected_label_set) >= 2 and has_power_net
        ):
            roles[reference].append(_role(
                "power_conversion_candidate",
                "The symbol exposes power-input/output or regulator role pins connected to multiple identified supply nets.",
                (reference,),
            ))
            regulator_candidates.append(reference)

        ground_pins = [pin for pin in connected_pins[reference] if _is_ground_pin(pin)]
        rail_pins = [pin for pin in connected_pins[reference] if _is_supply_pin(pin)]
        is_capacitor_library = "capacitor" in library_id.casefold()
        if (is_capacitor_library and pin_count[reference] == 2
                and len(ground_pins) == 1 and len(rail_pins) == 1
                and ground_pins[0]["net_id"] != rail_pins[0]["net_id"]):
            peers = sorted(neighbors[reference])
            supply_peers = [peer for peer in peers if any(
                _is_supply_terminal(pin)
                for pin in pins_by_component[peer]
                if pin.get("net_id") == rail_pins[0].get("net_id")
            )]
            roles[reference].append(_role(
                "rail_support_capacitor_candidate",
                "A two-pin capacitor symbol has one Ground pin and one supply pin on nets also used by power-pin components.",
                (reference, *supply_peers),
            ))
            power_support_candidates.append(reference)

        physical_pad_count = len(pad_rows)
        drilled_pad_count = sum(pad.get("hole_diameter_mm") is not None for pad in pad_rows)
        externally_shared = sum(
            1 for net_id in {pin.get("net_id") for pin in pins if pin.get("net_id") is not None}
            if len(net_members[net_id]) >= 2
        )
        is_connector_library = "connectors" in library_id.casefold()
        if is_connector_library and physical_pad_count >= 2 and externally_shared >= 1:
            roles[reference].append(_role(
                "external_interface_candidate",
                "The exact physical package has a multi-contact mechanical pattern and the schematic exposes multiple inter-component interface nets.",
                (reference, *sorted(neighbors[reference])),
            ))
            external_interface_candidates.append(reference)

        analog_signals = sum(bool(_matches_analog_signal(name)) for name in pin_names)
        if analog_signals >= 1:
            roles[reference].append(_role(
                "analog_sensitive_pin_candidate",
                "The embedded symbol pin roles include an ADC/analog input function.",
                (reference,),
            ))
            analog_candidates.append(reference)

        speed_nets = {
            net_id for net_id in {pin.get("net_id") for pin in pins if pin.get("net_id") is not None}
            if any(_matches_high_speed_name(name) for name in net_names[net_id])
        }
        if speed_nets:
            roles[reference].append(_role(
                "high_speed_interface_candidate",
                "The schematic net labels identify USB or QSPI-class signals.",
                (reference, *sorted({member for net_id in speed_nets for member in net_members[net_id]})),
            ))
            high_speed_candidates.append(reference)

    return {
        "status": "derived",
        "source_id": schematic.get("source_id"),
        "source_sha256": schematic.get("source_sha256"),
        "component_roles": [
            {"reference": reference, "roles": roles[reference]}
            for reference in sorted(roles)
        ],
        "candidate_blocks": {
            "controller": main_controller_candidates,
            "serial_memory": flash_candidates,
            "clock_source": clock_candidates,
            "power_conversion": regulator_candidates,
            "rail_support_capacitor": power_support_candidates,
            "external_interface": external_interface_candidates,
            "analog_sensitive": analog_candidates,
            "high_speed_interface": high_speed_candidates,
        },
        "network_topology": {
            "component_count": len(component_by_reference),
            "connected_net_count": len(net_members),
            "inter_component_edge_count": sum(len(values) for values in neighbors.values()) // 2,
        },
        "limitations": [
            "Role labels are topology- and library-class-derived candidates, not datasheet-verified functional declarations.",
            "No role is inferred from reference designator alone.",
            "Analog, high-speed, power and clock roles require dedicated constraints before they become hard layout rules.",
        ],
    }


def infer_soft_placement_relations(
    schematic,
    functional_analysis,
    board_outline_mm,
    placement_notes=(),
):
    """Infer transparent, soft relative-placement preferences from graph evidence."""
    if schematic.get("status") != "observed":
        raise ValueError("Placement-relation inference requires an observed schematic graph.")
    components = _index_components(schematic.get("components"))
    analysis_rows = functional_analysis.get("component_roles")
    if not isinstance(analysis_rows, list):
        raise ValueError("Functional analysis lacks role rows for relation inference.")
    role_map = {
        row["reference"]: row["roles"]
        for row in analysis_rows
        if isinstance(row, dict) and isinstance(row.get("roles"), list)
    }
    component_nets = defaultdict(set)
    for reference, component in components.items():
        for pin in component.get("pins", []):
            net_id = pin.get("net_id")
            if net_id is not None:
                component_nets[reference].add(net_id)

    controller_refs = functional_analysis.get("candidate_blocks", {}).get("controller", [])
    controller = controller_refs[0] if controller_refs else None
    controller_nets = component_nets.get(controller, set())

    references_by_role = defaultdict(list)
    for reference, roles in role_map.items():
        for role in roles:
            if role.get("status") == "derived":
                references_by_role[role.get("name")].append(reference)

    related_pairs = {}

    def add_pair(left, right, role_name, shared_nets, explanation):
        if left == right or not shared_nets:
            return
        pair = tuple(sorted((left, right)))
        prior = related_pairs.get(pair)
        if prior is None:
            related_pairs[pair] = {
                "role_names": set(),
                "shared_nets": set(),
                "explanations": set(),
            }
            prior = related_pairs[pair]
        prior["role_names"].add(role_name)
        prior["shared_nets"].update(shared_nets)
        prior["explanations"].add(explanation)

    for role_name in ("serial_memory_candidate", "clock_source_candidate"):
        for reference in references_by_role.get(role_name, []):
            shared = component_nets[reference] & controller_nets
            add_pair(
                reference,
                controller,
                role_name,
                shared,
                "Graph-connected support block and controller share exact schematic net endpoints.",
            )

    for connector in references_by_role.get("external_interface_candidate", []):
        shared = {
            net_id for net_id in component_nets[connector] & controller_nets
            if not _is_supply_or_ground_net(components, net_id)
        }
        add_pair(
            connector,
            controller,
            "external_interface_candidate",
            shared,
            "Connector candidate shares declared interface nets with the inferred controller; proximity is a soft wiring-cost prior.",
        )
    relations = []
    outline = [_point_pair(point) for point in board_outline_mm]
    width = max(point[0] for point in outline) - min(point[0] for point in outline)
    height = max(point[1] for point in outline) - min(point[1] for point in outline)
    heuristic_distance_mm = max(2.0, min(width, height) * 0.15)
    for (left, right), evidence in sorted(related_pairs.items()):
        role_names = sorted(evidence["role_names"])
        shared_names = sorted({
            label
            for net_id in evidence["shared_nets"]
            for label in _net_labels(components, net_id)
        })
        net_locator = ", ".join(shared_names) if shared_names else f"{len(evidence['shared_nets'])} unlabeled shared nets"
        relations.append({
            "relation_id": f"soft-near:{left}:{right}",
            "kind": "near",
            "components": [left, right],
            "maximum_distance_mm": heuristic_distance_mm,
            "hard": False,
            "status": "derived",
            "evidence": {
                "status": "derived",
                "source_id": schematic["source_id"],
                "locator": f"shared schematic nets: {net_locator}; role: {', '.join(role_names)}",
                "sha256": schematic["source_sha256"],
            },
            "rationale": sorted(evidence["explanations"]),
            "shared_net_ids": sorted(evidence["shared_nets"]),
            "heuristic_scale_mm": heuristic_distance_mm,
        })

    supply_pins_by_net = defaultdict(list)
    for role in ("controller_candidate", "power_conversion_candidate", "serial_memory_candidate"):
        for reference in references_by_role.get(role, []):
            for pin in components[reference]["pins"]:
                if pin.get("net_id") is not None and _is_supply_terminal(pin):
                    supply_pins_by_net[pin["net_id"]].append((reference, pin["number"]))
    for capacitor in sorted(references_by_role.get("rail_support_capacitor_candidate", [])):
        for pin in components[capacitor]["pins"]:
            net_id = pin.get("net_id")
            if net_id is None or not _is_supply_pin(pin):
                continue
            peers = sorted({endpoint for endpoint in supply_pins_by_net[net_id] if endpoint[0] != capacitor})
            if not peers:
                continue
            labels = ", ".join(sorted(_net_labels(components, net_id))) or net_id
            relations.append({
                "relation_id": f"soft-rail-support:{capacitor}:{pin['number']}",
                "kind": "near",
                "components": sorted({capacitor, *(reference for reference, _ in peers)}),
                "maximum_distance_mm": 0.0,
                "hard": False,
                "status": "derived",
                "evidence": {
                    "status": "derived",
                    "source_id": schematic["source_id"],
                    "locator": f"shared schematic supply net: {labels}",
                    "sha256": schematic["source_sha256"],
                },
                "rationale": ["Prefer the shortest distance to a candidate supply pin on the shared rail."],
                "shared_net_ids": [net_id],
                "pin_groups": [[(capacitor, pin["number"])], peers],
            })
    relations.extend(_relations_from_placement_notes(
        placement_notes,
        components,
        role_map,
        heuristic_distance_mm,
    ))
    return relations


def _relations_from_placement_notes(placement_notes, components, role_map, heuristic_distance_mm):
    if not isinstance(placement_notes, (list, tuple)):
        raise ValueError("Schematic placement notes must be a list.")

    references_by_value = defaultdict(list)
    for reference, component in components.items():
        value = component.get("value")
        if isinstance(value, str) and value.strip():
            references_by_value[value.strip().casefold()].append(reference)

    relation_rows = []
    for note_index, note in enumerate(placement_notes):
        if not isinstance(note, Mapping):
            raise ValueError("Schematic placement note records must be objects.")
        text = note.get("text")
        source_id = note.get("source_id")
        source_sha256 = note.get("source_sha256")
        if (not isinstance(text, str) or not text.strip()
                or not isinstance(source_id, str) or not source_id
                or not isinstance(source_sha256, str)
                or re.fullmatch(r"[0-9a-f]{64}", source_sha256) is None):
            raise ValueError("Schematic placement notes require exact text and hash-bound source evidence.")
        match = re.fullmatch(
            r"Make sure (?P<sources>[A-Za-z][A-Za-z0-9]*(?:\s+and\s+[A-Za-z][A-Za-z0-9]*)*)\s+"
            r"(?:is|are)\s+close to (?:(?:pin\s+(?P<pin>\d+)\s+of\s+)?(?P<target>.+))",
            text.strip(),
            flags=re.IGNORECASE,
        )
        if match is None:
            continue

        target_name = match.group("target").strip().rstrip(".")
        if target_name in components:
            target_reference = target_name
        else:
            value_matches = references_by_value.get(target_name.casefold(), [])
            if len(value_matches) != 1:
                continue
            target_reference = value_matches[0]
        target_pin = match.group("pin")
        target_pin_row = None
        if target_pin is not None:
            target_pin_rows = [
                pin for pin in components[target_reference].get("pins", [])
                if pin.get("number") == target_pin
            ]
            if len(target_pin_rows) != 1 or target_pin_rows[0].get("net_id") is None:
                continue
            target_pin_row = target_pin_rows[0]

        note_id = note.get("note_id")
        note_identity = note_id if isinstance(note_id, str) and note_id else f"{source_sha256[:12]}-{note_index}"
        note_evidence = {
            "status": "observed",
            "source_id": source_id,
            "locator": f"KiCad placement text {note_identity}",
            "sha256": source_sha256,
        }
        source_references = [
            item.strip() for item in re.split(r"\s+and\s+", match.group("sources"))
        ]
        for source_reference in source_references:
            if source_reference not in components or source_reference == target_reference:
                continue
            pin_groups = []
            shared_net_ids = []
            if target_pin_row is not None:
                target_net_id = target_pin_row["net_id"]
                source_pins = [
                    pin for pin in components[source_reference].get("pins", [])
                    if pin.get("net_id") == target_net_id
                ]
                if not source_pins:
                    continue
                pin_groups = [
                    [(source_reference, pin["number"]) for pin in source_pins],
                    [(target_reference, target_pin_row["number"])],
                ]
                shared_net_ids = [target_net_id]
            else:
                pin_bound_source = _usb_controller_series_element_pins(
                    source_reference,
                    target_reference,
                    components,
                    role_map,
                )
                if pin_bound_source is not None:
                    source_pin, controller_pin = pin_bound_source
                    pin_groups = [
                        [(source_reference, source_pin["number"])],
                        [(target_reference, controller_pin["number"])],
                    ]
                    shared_net_ids = [controller_pin["net_id"]]
            relation = {
                "relation_id": f"placement-note:{note_identity}:{source_reference}:{target_reference}",
                "kind": "near",
                "components": [source_reference, target_reference],
                "maximum_distance_mm": 0.0 if pin_groups else heuristic_distance_mm,
                "hard": False,
                "status": "observed",
                "evidence": note_evidence,
                "rationale": [f"Source schematic requests proximity: {text.strip()}"],
                "shared_net_ids": shared_net_ids,
                "source_note": {"note_id": note_identity, "text": text.strip()},
                **({"pin_groups": pin_groups} if pin_groups else {}),
            }
            relation_rows.append(relation)
    return relation_rows


def _usb_controller_series_element_pins(
    source_reference,
    target_reference,
    components,
    role_map,
):
    source_pins = components[source_reference].get("pins", [])
    controller_pins = components[target_reference].get("pins", [])
    source_value = components[source_reference].get("value")
    source_symbol = components[source_reference].get("library_symbol_id")
    if (not isinstance(source_value, str) or source_value.strip() not in {"27", "27R", "27Ω", "27 ohm"}
            or not isinstance(source_symbol, str) or "resistor" not in source_symbol.casefold()):
        return None
    if (len(source_pins) != 2 or any(
        pin.get("electrical_type") != "passive" or pin.get("net_id") is None
        or not isinstance(pin.get("number"), str)
        for pin in source_pins
    )):
        return None
    if source_pins[0]["net_id"] == source_pins[1]["net_id"]:
        return None
    usb_pins = [
        pin for pin in controller_pins
        if pin.get("electrical_type") in {"bidirectional", "passive"}
        and pin.get("net_id") is not None
        and _is_usb_data_pin(pin.get("pin_name"))
    ]
    external_references = {
        reference
        for reference, roles in role_map.items()
        if any(role.get("name") == "external_interface_candidate" for role in roles)
    }
    matches = []
    for controller_pin in usb_pins:
        source_side = [pin for pin in source_pins if pin["net_id"] == controller_pin["net_id"]]
        if len(source_side) != 1:
            continue
        other_net = next(pin["net_id"] for pin in source_pins if pin is not source_side[0])
        if any(
            reference not in {source_reference, target_reference}
            and reference in external_references
            and any(pin.get("net_id") == other_net for pin in component.get("pins", []))
            for reference, component in components.items()
        ):
            matches.append((source_side[0], controller_pin))
    return matches[0] if len(matches) == 1 else None


def _is_usb_data_pin(value):
    if not isinstance(value, str):
        return False
    normalized = re.sub(r"\s+", "", value.casefold())
    return normalized in {"usb_dp", "usb_dm", "usb_d+", "usb_d-"}


def _role(name, explanation, members):
    return {
        "name": name,
        "status": "derived",
        "members": list(dict.fromkeys(members)),
        "explanation": explanation,
    }


def _index_components(rows):
    if not isinstance(rows, list):
        raise ValueError("Schematic component records are absent.")
    result = {}
    for row in rows:
        reference = row.get("reference") if isinstance(row, dict) else None
        if not isinstance(reference, str) or not reference or reference in result:
            raise ValueError("Schematic component references must be exact and unique.")
        result[reference] = row
    return result


def _net_labels(components, net_id):
    return {
        name
        for component in components.values()
        for pin in component.get("pins", [])
        if pin.get("net_id") == net_id
        for name in pin.get("net_names", [])
    }


def _is_supply_or_ground_net(components, net_id):
    return any(
        pin.get("net_id") == net_id
        and (_is_ground_pin(pin) or _is_supply_pin(pin))
        for component in components.values()
        for pin in component.get("pins", [])
    )


def _point_pair(value):
    if isinstance(value, (list, tuple)) and len(value) == 2:
        return float(value[0]), float(value[1])
    if isinstance(value, dict) and "x_mm" in value and "y_mm" in value:
        return float(value["x_mm"]), float(value["y_mm"])
    raise ValueError("Board outline must contain normalized two-dimensional points.")


def _normalize(value):
    return "".join(character for character in value.casefold() if character.isalnum())


def _matches_serial_signal(value):
    return any(token in value for token in ("io0", "io1", "io2", "io3", "qspi", "miso", "mosi", "sclk", "sck", "cs"))


def _matches_clock_signal(value):
    return any(token in value for token in ("xin", "xout", "xtal", "osc", "clock", "clk"))


def _matches_power_role(value):
    return any(token in value for token in ("vdd", "vcc", "vin", "vout", "gnd", "vreg", "avdd", "iovdd"))


def _is_ground_pin(pin):
    pin_name = _normalize(str(pin.get("pin_name") or ""))
    return pin_name in {"gnd", "ground", "vss"} or any(
        _normalize(name) in {"gnd", "ground", "vss"}
        for name in pin.get("net_names", [])
    )


def _is_supply_pin(pin):
    if _is_ground_pin(pin):
        return False
    if pin.get("electrical_type") in {"power_in", "power_out"}:
        return True
    return any(
        name.strip().startswith("+") or _normalize(name) in {"vcc", "vdd", "vbus", "3v3", "5v"}
        for name in pin.get("net_names", [])
    )


def _is_supply_terminal(pin):
    return pin.get("electrical_type") in {"power_in", "power_out"} and not _is_ground_pin(pin)


def _matches_analog_signal(value):
    return any(token in value for token in ("adc", "ain", "analog", "vref", "comp"))


def _matches_high_speed_name(name):
    normalized = _normalize(name)
    return normalized.startswith("usb") or normalized.startswith("qspi") or normalized.startswith("d+") or normalized.startswith("d-")
