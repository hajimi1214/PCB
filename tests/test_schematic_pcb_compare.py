import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from schematic_pcb_compare import compare_native_connectivity


def native_component(reference, device="DEVICE-1", footprint="FOOTPRINT-1", pins=None):
    pins = pins or {
        "1": {"number": "1", "net": "N1"},
        "2": {"number": "2", "net": "N2"},
        "3": {"number": "3", "net": ""},
    }
    return {
        "props": {
            "Designator": reference,
            "Convert to PCB": "yes",
            "Device": device,
            "Footprint": footprint,
        },
        "pinInfoMap": pins,
    }


def pad(primitive_id, number, net, **fields):
    return {
        "component_id": "COMPONENT-1",
        "parent_component_id": "COMPONENT-1",
        "primitive_id": primitive_id,
        "pad_number": number,
        "net": net,
        "pad_type": 0,
        "pad_shape": ["RECT", 20, 20],
        "hole": None,
        "metallization": False,
        "special_pad": None,
        **fields,
    }


def fixture():
    schematic = {"projectId": "PROJECT-1", "components": {"R1": native_component("R1")}}
    pcb = {"projectId": "PROJECT-1", "components": {"R1": native_component("R1")}}
    components = [{
        "primitive_id": "COMPONENT-1",
        "designator": "R1",
        "device": {"uuid": {"uuid": "DEVICE-1", "name": "R_TEST"}, "libraryUuid": "LIB-1"},
        "footprint": {"uuid": "FOOTPRINT-1", "libraryUuid": "LIB-1"},
        "physical_pad_count": 5,
    }]
    pads = [
        pad("PAD-1A", "1", "N1"),
        pad("PAD-1B", "1", "N1"),
        pad("PAD-2", "2", "N2"),
        pad("PAD-3", "3", None),
        pad("PAD-MH", "MH", None, hole={"type": "ROUND", "diameter": 80}, metallization=False),
    ]
    schematic_pins = [
        {"designator": "R1", "number": "1", "no_connected": False},
        {"designator": "R1", "number": "2", "no_connected": False},
        {"designator": "R1", "number": "3", "no_connected": True},
    ]
    bindings = [{
        "device_uuid": "DEVICE-1",
        "footprint_uuid": "FOOTPRINT-1",
        "device_found": True,
        "footprint_found": True,
        "requested_footprint_is_device_bound": True,
    }]
    return schematic, pcb, components, pads, schematic_pins, bindings


class NativeSchematicPcbCompareTests(unittest.TestCase):
    def compare(self, values):
        return compare_native_connectivity(*values)

    def test_exact_mapping_preserves_duplicate_pads_and_mechanical_holes(self):
        result = self.compare(fixture())
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["counts"]["live_physical_pads"], 5)
        self.assertEqual(result["duplicate_physical_pad_numbers"][0]["count"], 2)
        self.assertEqual(len(result["mechanical_pads"]), 1)
        self.assertEqual(result["extra_pads"][0]["pad_number"], "MH")
        self.assertEqual(result["unexplained_extra_pads"], [])
        self.assertEqual(result["unexplained_nc"], [])

    def test_standalone_mechanical_hole_is_preserved_and_explained(self):
        values=list(fixture())
        values[3].append(pad("BOARD-HOLE-1","H1",None,component_id=None,parent_component_id=None,
            designator=None,hole={"type":"ROUND","diameter":100},metallization=False))
        result=self.compare(values)
        self.assertEqual(result["status"],"pass")
        self.assertEqual(result["mechanical_pads"][-1]["physical_pad_id"],"BOARD-HOLE-1")
        self.assertTrue(result["mechanical_pads"][-1]["standalone"])
        self.assertEqual(result["unexplained_extra_pads"],[])

    def test_standalone_unexplained_pad_is_reported(self):
        values=list(fixture())
        values[3].append(pad("BOARD-PAD-1","99","N1",component_id=None,parent_component_id=None,
            designator=None,hole=None,metallization=False))
        result=self.compare(values)
        self.assertEqual(result["status"],"fail")
        self.assertEqual(result["unexplained_extra_pads"][-1]["physical_pad_id"],"BOARD-PAD-1")

    def test_missing_physical_pad_is_reported(self):
        values = fixture()
        values = list(values)
        values[3] = [item for item in values[3] if item["pad_number"] != "2"]
        result = self.compare(values)
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["missing_pads"], [{"designator": "R1", "pin_number": "2"}])

    def test_wrong_pad_net_is_reported_with_physical_identity(self):
        values = fixture()
        values[3][0]["net"] = "WRONG"
        result = self.compare(values)
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["net_mismatches"][0]["physical_pad_id"], "PAD-1A")

    def test_unconnected_pin_requires_explicit_no_connect_marker(self):
        values = fixture()
        values[4][-1]["no_connected"] = False
        result = self.compare(values)
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["unexplained_nc"][0]["pin_number"], "3")

    def test_device_footprint_binding_must_resolve_and_match(self):
        values = fixture()
        values[5][0]["requested_footprint_is_device_bound"] = False
        result = self.compare(values)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["footprint_binding_anomalies"], [])
        self.assertEqual(len(result["footprint_binding_overrides"]), 1)

    def test_unresolved_device_or_footprint_library_item_fails(self):
        values = fixture()
        values[5][0]["footprint_found"] = False
        result = self.compare(values)
        self.assertEqual(result["status"], "fail")
        self.assertIn("Exact Device or Footprint library item did not resolve", result["footprint_binding_anomalies"][0]["reasons"])

    def test_live_footprint_must_match_explicit_schematic_override(self):
        values = fixture()
        values[2][0]["footprint"]["uuid"] = "OTHER-FOOTPRINT"
        result = self.compare(values)
        self.assertEqual(result["status"], "fail")
        self.assertIn("Footprint UUID differs from the schematic", result["footprint_binding_anomalies"][0]["reasons"])

    def test_device_uuid_wrapped_by_pro_4100_getter_matches_exact_identity(self):
        result = self.compare(fixture())
        self.assertEqual(result["footprint_binding_anomalies"], [])

    def test_extra_unbound_pad_is_reported_and_not_silently_explained(self):
        values = fixture()
        values[3].append(pad("PAD-X", "99", "N1"))
        result = self.compare(values)
        self.assertEqual(result["status"], "fail")
        extra = next(item for item in result["extra_pads"] if item["pad_number"] == "99")
        self.assertEqual(extra["physical_pad_id"], "PAD-X")
        self.assertEqual(result["unexplained_extra_pads"][0]["physical_pad_id"], "PAD-X")

    def test_component_extra_is_reported(self):
        values = fixture()
        values[2].append({"primitive_id": "COMPONENT-2", "designator": "C1"})
        values[1]["components"]["C1"] = native_component("C1")
        result = self.compare(values)
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["extra_components"], ["C1"])

    def test_native_netlist_must_match_live_physical_pad_nets(self):
        values = fixture()
        values[1]["components"]["R1"]["pinInfoMap"]["1"]["net"] = "STALE"
        result = self.compare(values)
        self.assertEqual(result["status"], "fail")
        self.assertTrue(result["native_netlist_physical_pad_mismatches"])


if __name__ == "__main__":
    unittest.main()
