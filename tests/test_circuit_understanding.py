"""Tests for graph- and library-structure-based functional role candidates."""
from __future__ import annotations

from copy import deepcopy
import unittest

from tools.circuit_understanding import infer_functional_roles, infer_soft_placement_relations


def component(reference, library_class, pins):
    return {
        "reference": reference,
        "value": "part",
        "footprint": "Test:ExactPackage",
        "library_symbol_id": library_class,
        "schematic_component_id": f"symbol-{reference}",
        "pins": pins,
    }


def pin(number, name, net_id, net_name=None, electrical_type="passive"):
    return {
        "number": str(number),
        "pin_name": name,
        "electrical_type": electrical_type,
        "net_id": net_id,
        "net_names": [net_name] if net_name else [],
        "no_connect": False,
        "status": "connected",
    }


def model():
    controller_pins = [
        pin(index + 1, f"GPIO{index}", f"io{index}",
            ("QSPI_SS", "QSPI_SD1", "QSPI_SD2", "QSPI_SD0", "QSPI_SCLK", "QSPI_SD3")[index]
            if index < 6 else f"IO{index}", "bidirectional")
        for index in range(20)
    ]
    controller_pins.extend([
        pin(21, "IOVDD", "rail", "+3V3", "power_in"),
        pin(22, "GND", "ground", "GND", "power_in"),
        pin(23, "XIN", "xin", "XIN", "input"),
        pin(24, "XOUT", "xout", "XOUT", "output"),
    ])
    flash_pins = [
        pin(1, "~CS~", "io0", "QSPI_SS", "input"),
        pin(2, "DO_IO1", "io1", "QSPI_SD1", "bidirectional"),
        pin(3, "DI_IO0", "io2", "QSPI_SD2", "bidirectional"),
        pin(4, "CLK", "io3", "QSPI_SD0", "input"),
        pin(5, "IO2", "io4", "QSPI_SCLK", "bidirectional"),
        pin(6, "IO3", "io5", "QSPI_SD3", "bidirectional"),
        pin(7, "VCC", "rail", "+3V3", "power_in"),
        pin(8, "GND", "ground", "GND", "power_in"),
    ]
    crystal_pins = [
        pin(1, "1", "xin", "XIN"),
        pin(2, "2", "ground", "GND", "power_in"),
        pin(3, "3", "xout", "XOUT"),
    ]
    regulator_pins = [
        pin(1, "VIN", "input-rail", "VBUS", "power_in"),
        pin(2, "GND", "ground", "GND", "power_in"),
        pin(3, "VOUT", "rail", "+3V3", "power_out"),
        pin(4, "VOUT_SENSE", "rail", "+3V3", "power_out"),
    ]
    cap_pins = [pin(1, "1", "rail", "+3V3"), pin(2, "2", "ground", "GND")]
    connector_pins = [pin(index + 1, f"P{index + 1}", f"io{index}", f"IO{index}")
                      for index in range(4)]
    components = [
        component("U1", "Test:Integrated_Circuits:Microcontrollers", controller_pins),
        component("U2", "Test:Integrated_Circuits:Memory:Serial_Flash", flash_pins),
        component("Y1", "Test:Frequency_Timing:Crystals", crystal_pins),
        component("P1", "Test:Integrated_Circuits:Power:LDO", regulator_pins),
        component("C1", "Test:Capacitors:MLCC", cap_pins),
        component("J1", "Test:Connectors:Through_Hole_Header", connector_pins),
    ]
    footprints = []
    for row in components:
        pads = [
            {"number": item["number"], "type": "thru_hole" if row["reference"] == "J1" else "smd",
             "hole_diameter_mm": 0.8 if row["reference"] == "J1" else None}
            for item in row["pins"]
        ]
        footprints.append({"reference": row["reference"], "pads": pads})
    return {
        "schematic": {"status": "observed", "source_id": "fixture.kicad_sch",
                      "source_sha256": "a" * 64, "components": components},
        "footprints": footprints,
    }


class CircuitUnderstandingTests(unittest.TestCase):
    def test_infers_topology_supported_functional_candidates(self):
        source = model()
        result = infer_functional_roles(source["schematic"], source["footprints"])

        self.assertEqual(result["candidate_blocks"]["controller"], ["U1"])
        self.assertEqual(result["candidate_blocks"]["serial_memory"], ["U2"])
        self.assertEqual(result["candidate_blocks"]["clock_source"], ["Y1"])
        self.assertEqual(result["candidate_blocks"]["power_conversion"], ["P1"])
        self.assertEqual(result["candidate_blocks"]["rail_support_capacitor"], ["C1"])
        self.assertEqual(result["candidate_blocks"]["external_interface"], ["J1"])
        self.assertIn("U1", result["candidate_blocks"]["high_speed_interface"])
        self.assertTrue(all(role["status"] == "derived"
                            for row in result["component_roles"] for role in row["roles"]))

    def test_soft_relative_relations_use_shared_net_evidence_and_remain_soft(self):
        source = model()
        analysis = infer_functional_roles(source["schematic"], source["footprints"])
        relations = infer_soft_placement_relations(
            source["schematic"],
            analysis,
            [[0, 0], [60, 0], [60, 40], [0, 40], [0, 0]],
        )
        by_members = {tuple(item["components"]): item for item in relations}

        memory = by_members[("U1", "U2")]
        crystal = by_members[("U1", "Y1")]

        self.assertFalse(memory["hard"])
        self.assertEqual(memory["status"], "derived")
        self.assertTrue(memory["shared_net_ids"])
        self.assertIn("serial_memory_candidate", memory["evidence"]["locator"])
        self.assertFalse(crystal["hard"])
        self.assertEqual(crystal["status"], "derived")
        supply = next(
            row for row in relations
            if row["relation_id"] == "soft-rail-support:C1:1"
        )
        self.assertEqual(supply["shared_net_ids"], ["rail"])
        self.assertEqual(supply["pin_groups"], [[("C1", "1")], [
            ("P1", "3"), ("P1", "4"), ("U1", "21"), ("U2", "7"),
        ]])

    def test_connector_controller_near_relation_ignores_only_supply_and_ground_nets(self):
        source = model()
        connector = next(
            row for row in source["schematic"]["components"]
            if row["reference"] == "J1"
        )
        connector["pins"] = [
            pin("1", "GND", "ground", "GND", "power_in"),
            pin("2", "GND", "ground", "GND", "power_in"),
        ]
        footprint = next(
            row for row in source["footprints"]
            if row["reference"] == "J1"
        )
        footprint["pads"] = [
            {"number": "1", "type": "thru_hole", "hole_diameter_mm": 0.8},
            {"number": "2", "type": "thru_hole", "hole_diameter_mm": 0.8},
        ]

        analysis = infer_functional_roles(source["schematic"], source["footprints"])
        ground_only = infer_soft_placement_relations(
            source["schematic"],
            analysis,
            [[0, 0], [60, 0], [60, 40], [0, 40]],
        )

        self.assertIn("J1", analysis["candidate_blocks"]["external_interface"])
        self.assertFalse(any(row["relation_id"] == "soft-near:J1:U1" for row in ground_only))
        self.assertTrue(any(row["relation_id"] == "soft-rail-support:C1:1" for row in ground_only))

        connector["pins"][1] = pin("2", "IO0", "io0", "IO0", "bidirectional")
        mixed_analysis = infer_functional_roles(source["schematic"], source["footprints"])
        mixed = infer_soft_placement_relations(
            source["schematic"],
            mixed_analysis,
            [[0, 0], [60, 0], [60, 40], [0, 40]],
        )
        connector_relation = next(
            row for row in mixed
            if row["relation_id"] == "soft-near:J1:U1"
        )
        self.assertEqual(connector_relation["shared_net_ids"], ["io0"])

    def test_explicit_schematic_proximity_notes_bind_exact_pin_and_component_identities(self):
        source_sha256 = "b" * 64
        schematic = {
            "status": "observed",
            "source_id": "fixture.kicad_sch",
            "source_sha256": source_sha256,
            "components": [
                {"reference": "U1", "value": "RP2040", "pins": [
                    pin("44", "VREG_VOUT", "rail-1v1", "+1V1", "power_out"),
                    pin("45", "USB_VDD", "rail-3v3", "+3V3", "power_in"),
                    pin("46", "USB_DM", "usb-dm-chip" , electrical_type="bidirectional"),
                    pin("47", "USB_DP", "usb-dp-chip", electrical_type="bidirectional"),
                ]},
                {"reference": "C8", "value": "1u", "pins": [
                    pin("1", "1", "rail-3v3", "+3V3"),
                    pin("2", "2", "ground", "GND"),
                ]},
                {"reference": "C10", "value": "1u", "pins": [
                    pin("1", "1", "rail-1v1", "+1V1"),
                    pin("2", "2", "ground", "GND"),
                ]},
                {"reference": "R3", "value": "27", "library_symbol_id": "Device:Resistor", "pins": [
                    pin("1", "1", "usb-dp-external"),
                    pin("2", "2", "usb-dp-chip"),
                ]},
                {"reference": "R4", "value": "27", "library_symbol_id": "Device:Resistor", "pins": [
                    pin("1", "1", "usb-dm-external"),
                    pin("2", "2", "usb-dm-chip"),
                ]},
                {"reference": "J1", "value": "USB connector", "pins": [
                    pin("2", "D-", "usb-dm-external", "USB_D-", "bidirectional"),
                    pin("3", "D+", "usb-dp-external", "USB_D+", "bidirectional"),
                ]},
            ],
            "placement_notes": [
                {"note_id": "note-c8", "text": "Make sure C8 is close to pin 45 of RP2040",
                 "source_id": "fixture.kicad_sch", "source_sha256": source_sha256},
                {"note_id": "note-c10", "text": "Make sure C10 is close to pin 44 of RP2040",
                 "source_id": "fixture.kicad_sch", "source_sha256": source_sha256},
                {"note_id": "note-usb-resistors", "text": "Make sure R3 and R4 are close to RP2040",
                 "source_id": "fixture.kicad_sch", "source_sha256": source_sha256},
            ],
        }
        analysis = {
            "component_roles": [
                {"reference": "U1", "roles": [{"name": "controller_candidate", "status": "derived"}]},
                {"reference": "C8", "roles": [{"name": "rail_support_capacitor_candidate", "status": "derived"}]},
                {"reference": "C10", "roles": [{"name": "rail_support_capacitor_candidate", "status": "derived"}]},
                {"reference": "R3", "roles": []},
                {"reference": "R4", "roles": []},
                {"reference": "J1", "roles": [{"name": "external_interface_candidate", "status": "derived"}]},
            ],
            "candidate_blocks": {"controller": ["U1"]},
        }

        relations = infer_soft_placement_relations(
            schematic,
            analysis,
            [[0, 0], [60, 0], [60, 40], [0, 40], [0, 0]],
            placement_notes=schematic["placement_notes"],
        )

        c8 = next(row for row in relations if row.get("source_note", {}).get("note_id") == "note-c8")
        c10 = next(row for row in relations if row.get("source_note", {}).get("note_id") == "note-c10")
        c8_rail_support = next(row for row in relations if row["relation_id"] == "soft-rail-support:C8:1")
        c10_rail_support = next(row for row in relations if row["relation_id"] == "soft-rail-support:C10:1")
        resistor_notes = [
            row for row in relations
            if row.get("source_note", {}).get("note_id") == "note-usb-resistors"
        ]
        self.assertEqual(c8["pin_groups"], [[("C8", "1")], [("U1", "45")]])
        self.assertEqual(c10["pin_groups"], [[("C10", "1")], [("U1", "44")]])
        self.assertEqual(c8["status"], "observed")
        self.assertEqual(c8["evidence"]["source_id"], "fixture.kicad_sch")
        self.assertEqual(c8_rail_support["status"], "derived")
        self.assertEqual(c10_rail_support["status"], "derived")
        self.assertNotEqual(c8["relation_id"], c8_rail_support["relation_id"])
        self.assertTrue(all(not row["hard"] for row in relations))
        self.assertEqual({tuple(row["components"]) for row in resistor_notes}, {
            ("R3", "U1"), ("R4", "U1"),
        })
        self.assertTrue(all(row["maximum_distance_mm"] == 0.0 for row in resistor_notes))
        self.assertEqual(
            {tuple(tuple(endpoint[1] for endpoint in group) for group in row["pin_groups"])
             for row in resistor_notes},
            {(('2',), ('47',)), (('2',), ('46',))},
        )
        self.assertEqual(
            {tuple(row["shared_net_ids"]) for row in resistor_notes},
            {("usb-dp-chip",), ("usb-dm-chip",)},
        )

        schematic_without_external_endpoints = deepcopy(schematic)
        schematic_without_external_endpoints["components"] = [
            component for component in schematic["components"]
            if component["reference"] != "J1"
        ]
        no_connector_relations = infer_soft_placement_relations(
            schematic_without_external_endpoints,
            analysis,
            [[0, 0], [60, 0], [60, 40], [0, 40]],
            placement_notes=schematic["placement_notes"],
        )
        fallback = [row for row in no_connector_relations
                    if row.get("source_note", {}).get("note_id") == "note-usb-resistors"]
        self.assertEqual(len(fallback), 2)
        self.assertTrue(all("pin_groups" not in row and row["maximum_distance_mm"] == 6.0
                            for row in fallback))

        wrong_value_schematic = deepcopy(schematic)
        next(row for row in wrong_value_schematic["components"]
             if row["reference"] == "R3")["value"] = "0"
        wrong_value_relations = infer_soft_placement_relations(
            wrong_value_schematic,
            analysis,
            [[0, 0], [60, 0], [60, 40], [0, 40]],
            placement_notes=schematic["placement_notes"],
        )
        wrong_value_r3 = next(
            row for row in wrong_value_relations
            if row.get("source_note", {}).get("note_id") == "note-usb-resistors"
            and row["components"][0] == "R3"
        )
        self.assertNotIn("pin_groups", wrong_value_r3)
        self.assertEqual(wrong_value_r3["maximum_distance_mm"], 6.0)

    def test_unconnected_capacitor_supply_pin_does_not_create_a_near_relation(self):
        source = model()
        capacitor = next(
            row for row in source["schematic"]["components"]
            if row["reference"] == "C1"
        )
        capacitor["pins"][0].update({
            "net_id": None,
            "net_names": [],
            "no_connect": True,
            "status": "no_connect",
        })

        analysis = infer_functional_roles(source["schematic"], source["footprints"])

        self.assertNotIn("C1", analysis["candidate_blocks"]["rail_support_capacitor"])

    def test_roles_do_not_depend_on_reference_designator_strings(self):
        source = model()
        original = infer_functional_roles(source["schematic"], source["footprints"])
        renamed = deepcopy(source)
        rename_map = {"U1": "A7", "U2": "B4", "Y1": "D3", "P1": "K2", "C1": "M5", "J1": "Q8"}
        for component_row in renamed["schematic"]["components"]:
            old = component_row["reference"]
            component_row["reference"] = rename_map[old]
            component_row["schematic_component_id"] = f"symbol-{rename_map[old]}"
        for footprint_row in renamed["footprints"]:
            footprint_row["reference"] = rename_map[footprint_row["reference"]]
        relabeled = infer_functional_roles(renamed["schematic"], renamed["footprints"])

        original_role_counts = sorted(
            role["name"] for row in original["component_roles"] for role in row["roles"]
        )
        renamed_role_counts = sorted(
            role["name"] for row in relabeled["component_roles"] for role in row["roles"]
        )
        self.assertEqual(original_role_counts, renamed_role_counts)

    def test_unknown_schematic_or_mismatched_footprint_inventory_blocks(self):
        source = model()
        with self.assertRaisesRegex(ValueError, "fully parsed schematic"):
            infer_functional_roles({**source["schematic"], "status": "incomplete"}, source["footprints"])
        with self.assertRaisesRegex(ValueError, "matching schematic and footprint"):
            infer_functional_roles(source["schematic"], source["footprints"][:-1])


if __name__ == "__main__":
    unittest.main()
