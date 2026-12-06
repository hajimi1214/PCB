"""Preview and apply finite edits only in registered native project copies.

Raw JS input, production-file overwrite and router control are not exposed.
Evidence stays under local/drawing. Unknown imports require lookup-gated recovery.
"""
from __future__ import annotations

import hashlib
import base64
import importlib.util
import json
import math
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import sys
import time
import uuid
import zipfile
from datetime import datetime, timezone
from contextlib import contextmanager
from manufacturing import ManufacturingError, validate_manufacturing_exports
from placement_pad_geometry import placement_pad_geometry_matches as _placement_pad_geometry_matches


RP2040_LOCAL_KICAD_SOURCE_ID = "case-rp2040-pro-compatible-kicad-archive"
RP2040_LOCAL_KICAD_LICENSE_ID = "case-rp2040-license"
RP2040_LOCAL_KICAD_ARCHIVE_SHA256 = "a49c3ab0da454da47ebed2c734300f9ea2842bc99baf99967485f60f3f8be83c"
RP2040_LOCAL_KICAD_ARCHIVE_PATH = (
    "local/board-challenges/sources/"
    "rp2040-minimal-pro-global-label-compat-v3.zip"
)
RP2040_LOCAL_KICAD_RECEIPT_PATH = (
    "research/cases/snapshots/rp2040-pro-compatible-kicad-archive-receipt.json"
)
RP2040_SOURCE_SCHEMATIC_SHA256 = "b72204fe19d41573968c9c9178403c5ad20262923d339846dd24dffdd6306c25"
RP2040_SOURCE_SCHEMATIC_PATH = (
    "local/board-challenges/native-projects/rp2040-schematic-only-eprj3-20261203/"
    "source/RPI-RP2040-MINIMAL_R3-S1.kicad_sch"
)
RP2040_PHYSICAL_34_BINDING_RECEIPT_PATH = (
    "local/board-challenges/native-projects/rp2040-schematic-only-eprj3-20261203/"
    "physical-board-34-binding-receipt-20261203.json"
)
RP2040_PHYSICAL_34_BINDING_V2_RECEIPT_PATH = (
    "local/board-challenges/native-projects/rp2040-schematic-only-eprj3-20261203/"
    "physical-board-34-binding-v2-receipt-20261203.json"
)
RP2040_PHYSICAL_34_BINDING_PROJECT_VARIANTS = (
    ("RP2040-Minimal-Schematic-Bound-Physical-34-20261203.eprj3",
     RP2040_PHYSICAL_34_BINDING_RECEIPT_PATH),
    ("RP2040-Minimal-Schematic-Bound-Physical-34-v2-20261203.eprj3",
     RP2040_PHYSICAL_34_BINDING_V2_RECEIPT_PATH),
)


class DrawingError(ValueError):
    pass


def digest(data):
    return hashlib.sha256(data).hexdigest()


@contextmanager
def exclusive_file_lock(path):
    """Hold a process-scoped, non-blocking lock that the OS releases on exit."""
    path = Path(path)
    if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
        raise DrawingError("The import lock must not be linked.")
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_CREAT | os.O_RDWR
    if hasattr(os, "O_BINARY"):
        flags |= os.O_BINARY
    descriptor = os.open(path, flags, 0o600)
    stream = os.fdopen(descriptor, "r+b")
    locked = False
    try:
        if os.fstat(stream.fileno()).st_size == 0:
            stream.write(b"\0")
            stream.flush()
            os.fsync(stream.fileno())
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            locked = True
        except (OSError, BlockingIOError) as exc:
            raise DrawingError("Another RP2040 import is already running for this source hash.") from exc
        yield
    finally:
        if locked:
            try:
                if os.name == "nt":
                    import msvcrt
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
            finally:
                stream.close()
        else:
            stream.close()


def native_schematic_connectivity_signature(netlist):
    if not isinstance(netlist,dict) or not isinstance(netlist.get("projectId"),str) or not isinstance(netlist.get("components"),dict):
        raise DrawingError("Native schematic netlist lacks project identity or component records.")
    rows=[];pin_count=0
    for component_key,component in netlist["components"].items():
        if not isinstance(component,dict) or not isinstance(component.get("props"),dict) or not isinstance(component.get("pinInfoMap"),dict):
            raise DrawingError("Native schematic netlist has a malformed component or pin map.")
        props=component["props"]
        pins=[]
        for pin_key,pin in component["pinInfoMap"].items():
            if not isinstance(pin,dict):raise DrawingError("Native schematic pin record is malformed.")
            number=pin.get("number")
            if not isinstance(number,str) or not number:number=str(pin_key)
            pins.append([number,pin.get("name") if isinstance(pin.get("name"),str) else None,
                pin.get("net") if isinstance(pin.get("net"),str) and pin.get("net") else None,
                pin.get("pinClass") if isinstance(pin.get("pinClass"),str) else None,
                pin.get("pinDifferentialPairClass") if isinstance(pin.get("pinDifferentialPairClass"),str) else None])
        pins.sort(key=lambda row:json.dumps(row,ensure_ascii=False,separators=(",",":")))
        pin_count+=len(pins)
        rows.append([component_key,props.get("Designator"),props.get("Unique ID"),props.get("Device"),
            props.get("Footprint"),props.get("Convert to PCB"),pins])
    rows.sort(key=lambda row:json.dumps(row,ensure_ascii=False,separators=(",",":")))
    payload={"project_uuid":netlist["projectId"],"components":rows}
    canonical=json.dumps(payload,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode("utf-8")
    return {"sha256":digest(canonical),"project_uuid":netlist["projectId"],
        "component_count":len(rows),"pin_count":pin_count}


def native_schematic_board_inventory(netlist):
    if not isinstance(netlist,dict) or not isinstance(netlist.get("components"),dict):
        raise DrawingError("Native schematic netlist lacks component records for the board inventory.")
    board_components=[]
    unresolved_board_components=[]
    unknown_conversion_components=[]
    for component_key,component in netlist["components"].items():
        if not isinstance(component,dict) or not isinstance(component.get("props"),dict):
            raise DrawingError("Native schematic component properties are malformed for the board inventory.")
        props=component["props"]
        conversion=_native_convert_to_pcb(props.get("Convert to PCB"))
        designator=props.get("Designator") if isinstance(props.get("Designator"),str) and props.get("Designator") else component_key
        if conversion is True:
            footprint=props.get("Footprint")
            if isinstance(footprint,str) and footprint:
                board_components.append(designator)
            else:
                unresolved_board_components.append(designator)
        elif conversion is False:
            continue
        else:
            unknown_conversion_components.append(designator)
    return {"board_component_count":len(board_components),
        "board_designators":sorted(board_components),
        "unresolved_board_components":sorted(unresolved_board_components),
        "unknown_conversion_components":sorted(unknown_conversion_components)}


def _native_convert_to_pcb(value):
    if value is True or isinstance(value,str) and value.strip().casefold() in {"yes","true","1"}:
        return True
    if value is False or isinstance(value,str) and value.strip().casefold() in {"no","false","0"}:
        return False
    return None


def copper_readback_signature(value):
    if not isinstance(value, dict) or value.get("ok") is not True:
        raise DrawingError("Native copper-pour readback is unavailable.")
    source_hash = value.get("non_pour_source_sha256")
    if not re.fullmatch(r"[0-9a-f]{64}", source_hash or ""):
        raise DrawingError("Native copper-pour readback lacks a structural source digest.")
    pours = value.get("pours")
    outline_count = value.get("pour_outline_count")
    inspected_count = value.get("inspected_pour_count")
    if (not isinstance(pours, list) or type(outline_count) is not int or
            type(inspected_count) is not int or outline_count != len(pours) or inspected_count != len(pours)):
        raise DrawingError("Native copper-pour readback inventory is incomplete.")
    rows = []
    seen = set()
    for pour in pours:
        if not isinstance(pour, dict):
            raise DrawingError("Native copper-pour readback contains a malformed row.")
        primitive_id, layer, net, name = (pour.get(key) for key in ("primitive_id", "layer", "net", "name"))
        fill_count = pour.get("current_fill_count")
        filled_count = pour.get("currently_filled_count")
        unknown_count = pour.get("unknown_fill_count")
        if (not isinstance(primitive_id, str) or not primitive_id or primitive_id in seen or
                type(layer) not in {int, str} or layer == "" or
                (net is not None and not isinstance(net, str)) or (name is not None and not isinstance(name, str)) or
                pour.get("poured_object_present") is not True or pour.get("fill_readback_supported") is not True or
                type(fill_count) is not int or fill_count <= 0 or type(filled_count) is not int or
                filled_count != fill_count or
                type(unknown_count) is not int or unknown_count != 0):
            raise DrawingError("Native copper-pour identity or filled-region readback is incomplete.")
        seen.add(primitive_id)
        rows.append({"primitive_id":primitive_id,"layer":layer,"net":net,"name":name,
                     "poured_object_present":True,"fill_readback_supported":True,
                     "current_fill_count":fill_count,"currently_filled_count":filled_count,
                     "unknown_fill_count":unknown_count})
    rows.sort(key=lambda row: row["primitive_id"])
    return {"non_pour_source_sha256":source_hash,"pour_outline_count":outline_count,"pours":rows}


def identity(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{32}", value):
        raise DrawingError("Expected a locally generated copy/plan ID.")
    return value


def number(value):
    if type(value) not in {int, float} or not math.isfinite(value) or abs(value) > 1000000:
        raise DrawingError("All geometry must use finite mil values in +/-1000000.")
    return value


def _placement_pad_number(value):
    if value is None or value == "":
        return None
    if isinstance(value, str):
        return value
    if type(value) is int:
        return str(value)
    raise DrawingError("Physical Pad numbers in placement readback must be strings or null.")


def _placement_pad_number_counts(rows):
    counts = {}
    for row in rows:
        if not isinstance(row, dict):
            raise DrawingError("Physical Pad placement inventory contains an invalid row.")
        number_value = _placement_pad_number(row.get("number"))
        counts[number_value] = counts.get(number_value, 0) + 1
    return counts


def _placement_pad_positions_match(expected_rows, actual_rows, tolerance=0.15):
    if not isinstance(expected_rows, list) or not isinstance(actual_rows, list):
        return False
    if len(expected_rows) != len(actual_rows):
        return False
    actual_by_id = {}
    try:
        for row in actual_rows:
            if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"]:
                return False
            if row["id"] in actual_by_id:
                return False
            actual_by_id[row["id"]] = row
        expected_ids = set()
        for expected in expected_rows:
            if (not isinstance(expected, dict)
                    or set(expected) != {"source_pad_id", "native_pad_id", "number", "x", "y", "geometry"}
                    or not isinstance(expected.get("source_pad_id"), str) or not expected["source_pad_id"]
                    or not isinstance(expected.get("native_pad_id"), str) or not expected["native_pad_id"]
                    or expected["native_pad_id"] in expected_ids):
                return False
            expected_ids.add(expected["native_pad_id"])
            actual = actual_by_id.get(expected["native_pad_id"])
            if actual is None:
                return False
            if (_placement_pad_number(expected.get("number")) != _placement_pad_number(actual.get("number"))
                    or not _placement_pad_geometry_matches(expected.get("geometry"), actual)
                    or math.hypot(number(actual.get("x")) - number(expected.get("x")),
                                  number(actual.get("y")) - number(expected.get("y"))) > tolerance):
                return False
    except DrawingError:
        return False
    return expected_ids == set(actual_by_id)


def validate_operations(operations, constraints, snapshot, *, maximum_operations=20):
    if type(maximum_operations) is not int or not 1 <= maximum_operations <= 64:
        raise DrawingError("The drawing operation limit must be an integer in 1..64.")
    if not isinstance(operations, list) or not 1 <= len(operations) <= maximum_operations:
        raise DrawingError(f"Prepare 1..{maximum_operations} operations per plan.")
    placement_fields = {"units", "source", "region"}
    trace_fields = placement_fields | {"min_trace_width", "min_hole", "min_annular_ring"}
    valid_constraint_fields = (trace_fields,) if maximum_operations <= 20 else (placement_fields, trace_fields)
    if (not isinstance(constraints, dict) or not any(set(constraints) == fields for fields in valid_constraint_fields)
            or constraints["units"] != "mil"):
        raise DrawingError("Supply explicit mil geometry limits and a source; no factory defaults are assumed.")
    if not isinstance(constraints["source"], str) or not constraints["source"].strip() or len(constraints["source"]) > 500:
        raise DrawingError("Constraint provenance is required (datasheet/factory/project reference).")
    region = constraints["region"]
    if not isinstance(region, list) or len(region) != 4:
        raise DrawingError("region must be [min_x,min_y,max_x,max_y] in mil.")
    xmin,ymin,xmax,ymax = map(number, region)
    if xmin >= xmax or ymin >= ymax:
        raise DrawingError("Invalid drawing region.")
    if maximum_operations <= 20:
        for k in ("min_trace_width", "min_hole", "min_annular_ring"):
            if number(constraints[k]) <= 0:
                raise DrawingError("Minimum geometry limits must be positive.")
    def inside(x,y,r=0):
        number(x);number(y)
        if not xmin+r <= x <= xmax-r or not ymin+r <= y <= ymax-r:
            raise DrawingError("Requested geometry exceeds the declared drawing region.")
    nets = snapshot["nets"]
    layers = {l["id"]:l for l in snapshot["layers"]}
    components = {c["id"]:c for c in snapshot["components"]}
    moved, unique = set(), set()
    placement_operation_fields = {"kind", "component_id", "x", "y", "rotation", "layer"}
    if maximum_operations > 20:
        placement_operation_fields.add("expected_pad_positions")
    schemas = {"move":{"kind","component_id","x","y"},
               "place":{"kind","component_id","x","y","rotation"},
               "place_on_layer":placement_operation_fields,
               "footprint":{"kind","library_uuid","footprint_uuid","designator","x","y","rotation","expected_pad_numbers","visual_only"},
               "line":{"kind","net","layer","x1","y1","x2","y2","width"},
               "via":{"kind","net","x","y","hole","diameter"},
               "outline":{"kind","points","width"},
               "replace_outline":{"kind","primitive_id","points","width"}}
    for op in operations:
        if not isinstance(op, dict) or op.get("kind") not in schemas or set(op) != schemas[op["kind"]]:
            raise DrawingError("Only strict move/line/via operation objects are supported.")
        key = json.dumps(op,sort_keys=True,allow_nan=False)
        if key in unique:raise DrawingError("Duplicate operation in plan.")
        unique.add(key)
        if op["kind"]=="footprint":
            if (op["visual_only"] is not True or not re.fullmatch(r"[0-9a-f]{16,64}",op["library_uuid"]) or
                    not re.fullmatch(r"[0-9a-f]{16,64}",op["footprint_uuid"]) or
                    not isinstance(op["designator"],str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*",op["designator"]) or
                    not isinstance(op["expected_pad_numbers"],list) or len(op["expected_pad_numbers"])>300 or
                    any(not isinstance(pad,str) or not pad for pad in op["expected_pad_numbers"])):
                raise DrawingError("Visual-only footprint placement requires exact library identity, unique designator, and pad evidence.")
            if any(component.get("designator")==op["designator"] for component in snapshot["components"]):
                raise DrawingError("Footprint designator already exists on this PCB.")
            if op["designator"] in {item.get("designator") for item in operations if item is not op and item.get("kind")=="footprint"}:
                raise DrawingError("Visual-only footprint plan contains a duplicate designator.")
            if type(op["x"]) not in {int,float} or type(op["y"]) not in {int,float} or not 0<=op["rotation"]<360:
                raise DrawingError("Invalid visual-only footprint pose.")
            inside(op["x"],op["y"])
        elif op["kind"] in {"move","place","place_on_layer"}:
            if not isinstance(op["component_id"], str):raise DrawingError("Component ID must be a string.")
            c = components.get(op["component_id"])
            if not c or c["locked"] is not False or c["id"] in moved:raise DrawingError("Unknown, locked or duplicate component.")
            current_layer=layers.get(c["layer"], {})
            component_side=current_layer.get("type") in {"TOP","BOTTOM"} or (c["layer"] in {1,2} and current_layer.get("type")=="SIGNAL")
            if not component_side or current_layer.get("locked") is not False or current_layer.get("layerStatus")==0:
                raise DrawingError("Component placement requires an enabled top/bottom copper layer.")
            inside(op["x"],op["y"])
            angle_delta=0
            target_layer=c["layer"]
            if op["kind"] in {"place","place_on_layer"}:
                angle=number(op["rotation"])
                if not 0<=angle<360:raise DrawingError("Placement rotation must be in 0..359.999 degrees.")
                angle_delta=math.radians(angle-number(c["rotation"]))
            if op["kind"]=="place_on_layer":
                if type(op["layer"]) is not int or op["layer"] not in {1,2}:
                    raise DrawingError("Component layer changes require an exact top or bottom copper layer ID.")
                target_layer=op["layer"]
                if target_layer != c["layer"] and maximum_operations <= 20:
                    raise DrawingError("Side-changing placement requires source-bound physical Pad coordinates.")
                destination_layer=layers.get(target_layer,{})
                if destination_layer.get("type") not in {"TOP","BOTTOM","SIGNAL"} or \
                        destination_layer.get("locked") is not False or destination_layer.get("layerStatus")==0:
                    raise DrawingError("Target component side must be an enabled, unlocked top or bottom layer.")
            for p in c["pads"]:
                dx=p["x"]-c["x"];dy=p["y"]-c["y"]
                reflections=[(1,1)] if target_layer==c["layer"] else [(1,1),(1,-1),(-1,1),(-1,-1)]
                for reflect_x,reflect_y in reflections:
                    local_x=dx*reflect_x;local_y=dy*reflect_y
                    x=c["x"]+local_x*math.cos(angle_delta)-local_y*math.sin(angle_delta)
                    y=c["y"]+local_x*math.sin(angle_delta)+local_y*math.cos(angle_delta)
                    inside(x+op["x"]-c["x"],y+op["y"]-c["y"])
            if op["kind"] == "place_on_layer" and maximum_operations > 20:
                expected_pad_positions = op["expected_pad_positions"]
                if (not isinstance(expected_pad_positions, list)
                        or len(expected_pad_positions) != len(c["pads"])):
                    raise DrawingError("Atomic placement requires source-derived positions for every physical Pad.")
                source_pad_ids = set()
                native_pad_ids = set()
                target_pads = {}
                for pad in c["pads"]:
                    pad_id = pad.get("id") if isinstance(pad, dict) else None
                    if not isinstance(pad_id, str) or not pad_id or pad_id in target_pads:
                        raise DrawingError("Atomic placement requires unique native physical Pad identities.")
                    target_pads[pad_id] = pad
                for pad_position in expected_pad_positions:
                    if (not isinstance(pad_position, dict)
                            or set(pad_position) != {"source_pad_id", "native_pad_id", "number", "x", "y", "geometry"}
                            or not isinstance(pad_position.get("source_pad_id"), str)
                            or not pad_position["source_pad_id"]
                            or pad_position["source_pad_id"] in source_pad_ids
                            or not isinstance(pad_position.get("native_pad_id"), str)
                            or not pad_position["native_pad_id"]
                            or pad_position["native_pad_id"] in native_pad_ids
                            or (pad_position["number"] is not None
                                and not isinstance(pad_position["number"], str))):
                        raise DrawingError("Atomic placement Pad positions require exact source and native Pad identities.")
                    source_pad_ids.add(pad_position["source_pad_id"])
                    native_pad_ids.add(pad_position["native_pad_id"])
                    target_pad = target_pads.get(pad_position["native_pad_id"])
                    if (target_pad is None
                            or _placement_pad_number(pad_position["number"])
                            != _placement_pad_number(target_pad.get("number"))
                            or not _placement_pad_geometry_matches(pad_position.get("geometry"), target_pad)):
                        raise DrawingError("Source Footprint shape, size, hole, or plating differs from the observed native target Pad.")
                    inside(number(pad_position["x"]), number(pad_position["y"]))
                if native_pad_ids != set(target_pads):
                    raise DrawingError("Source geometry does not bind every exact native physical Pad identity.")
                expected_counts = _placement_pad_number_counts(
                    expected_pad_positions
                )
                baseline_counts = _placement_pad_number_counts(
                    c["pads"]
                )
                if expected_counts != baseline_counts:
                    raise DrawingError("Source Footprint and native target Pad-number inventories differ.")
            moved.add(c["id"])
        else:
            if op["kind"] in {"outline","replace_outline"}:
                points=op["points"]
                if (not isinstance(points,list) or not 5<=len(points)<=64 or
                        any(not isinstance(point,list) or len(point)!=2 for point in points)):
                    raise DrawingError("Board outline must be a closed 4..63 segment polygon.")
                clean=[]
                for x,y in points:
                    number(x);number(y);inside(x,y);clean.append((x,y))
                if clean[0]!=clean[-1] or any(clean[i]==clean[i+1] for i in range(len(clean)-1)):
                    raise DrawingError("Board outline must close explicitly and contain no zero-length segment.")
                area=sum(clean[i][0]*clean[i+1][1]-clean[i+1][0]*clean[i][1] for i in range(len(clean)-1))
                if abs(area)<1e-6:raise DrawingError("Board outline area must be nonzero.")
                if len(set(clean[:-1]))<4:raise DrawingError("Board outline requires at least four distinct vertices.")
                for i in range(len(clean)-1):
                    for j in range(i+1,len(clean)-1):
                        if j in {i,i+1} or (i==0 and j==len(clean)-2):continue
                        a,b=clean[i],clean[i+1];c,d=clean[j],clean[j+1]
                        orient=lambda p,q,r:(q[0]-p[0])*(r[1]-p[1])-(q[1]-p[1])*(r[0]-p[0])
                        on=lambda p,q,r: min(p[0],q[0])-1e-8<=r[0]<=max(p[0],q[0])+1e-8 and min(p[1],q[1])-1e-8<=r[1]<=max(p[1],q[1])+1e-8
                        o1,o2,o3,o4=orient(a,b,c),orient(a,b,d),orient(c,d,a),orient(c,d,b)
                        if (o1*o2<0 and o3*o4<0 or
                                abs(o1)<1e-8 and on(a,b,c) or abs(o2)<1e-8 and on(a,b,d) or
                                abs(o3)<1e-8 and on(c,d,a) or abs(o4)<1e-8 and on(c,d,b)):
                            raise DrawingError("Board outline self-intersects.")
                outline_layer=snapshot.get("outline_layer")
                outlines=snapshot.get("outline_primitive_ids")
                expected_outline_ids = [] if op["kind"]=="outline" else [op["primitive_id"]]
                if (not isinstance(outline_layer,dict) or outline_layer.get("id")!=11 or outline_layer.get("locked") is not False or
                        outline_layer.get("layerStatus")==0 or outlines is None or outlines!=expected_outline_ids):
                    raise DrawingError("Board outline identity does not match the exact create/replace baseline.")
                width=number(op["width"])
                if not 0.1<=width<=10:raise DrawingError("Board-outline stroke width must be between 0.1 and 10 mil.")
                continue
            if not isinstance(op["net"], str) or not op["net"] or op["net"] not in nets:
                raise DrawingError("Use a literal existing PCB net; never invent a net during routing.")
            if op["kind"] == "line":
                if type(op["layer"]) is not int:raise DrawingError("Layer must be an integer ID.")
                l = layers.get(op["layer"], {})
                if l.get("type") != "SIGNAL" or l.get("layerStatus") not in (1,2) or l.get("locked") is not False:
                    raise DrawingError("Lines require an enabled, unlocked signal copper layer.")
                w = number(op["width"])
                if w < constraints["min_trace_width"]:raise DrawingError("Trace is below declared width limit.")
                inside(op["x1"],op["y1"],w/2);inside(op["x2"],op["y2"],w/2)
                if op["x1"]==op["x2"] and op["y1"]==op["y2"]:raise DrawingError("Zero length line.")
            else:
                h,d = number(op["hole"]),number(op["diameter"])
                if h < constraints["min_hole"] or (d-h)/2 < constraints["min_annular_ring"]:
                    raise DrawingError("Via violates declared drill or annular ring limit.")
                inside(op["x"],op["y"],d/2)
    return operations


class DrawingService:
    def __init__(self, root, client=None):
        self.root = Path(root).resolve()
        self.base = self.safe(self.root / "local" / "drawing")
        if client is None:
            spec = importlib.util.spec_from_file_location("pcb_drawing_transport", self.root/"tools"/"eda_client.py")
            module = importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
            client = module.EdaClient(timeout=25,allow_drawing=True,allow_drc_run=True,action_dir=self.root/"tools"/"eda_actions")
        self.client = client

    def safe(self, path):
        path = Path(path)
        if not path.is_absolute():path = self.root/path
        if not path.is_relative_to(self.root):raise DrawingError("Path must stay in the PCB repository.")
        for node in [path, *path.parents]:
            if node == self.root:break
            if node.is_symlink() or getattr(node,"is_junction",lambda:False)():raise DrawingError("Links/junctions are not allowed.")
        if not path.resolve().is_relative_to(self.root):raise DrawingError("Path escapes repository.")
        return path

    def write(self,path,obj):
        path=self.safe(path);path.parent.mkdir(parents=True,exist_ok=True)
        with path.open("x",encoding="utf-8") as f:json.dump(obj,f,ensure_ascii=False,indent=2,allow_nan=False)

    def rewrite(self,path,obj):
        path=self.safe(path)
        if not path.is_file():raise DrawingError("The local evidence record to update is absent.")
        temporary=self.safe(path.with_name(path.name+f".{uuid.uuid4().hex}.next"))
        with temporary.open("x",encoding="utf-8") as stream:json.dump(obj,stream,ensure_ascii=False,indent=2,allow_nan=False)
        temporary.replace(path)

    def load(self,path):
        path=self.safe(path)
        if path.stat().st_size>2000000:raise DrawingError("Evidence exceeds bounded size.")
        return json.loads(path.read_text(encoding="utf-8"))

    def _inspect_rp2040_eprj3_tree(self,target):
        target=self.safe(target)
        try:
            observed=target.resolve(strict=True)
        except (OSError,RuntimeError) as exc:
            raise DrawingError("The RP2040 EPRJ3 project directory is absent or invalid.") from exc
        if observed!=target.resolve() or not observed.is_dir():
            raise DrawingError("The RP2040 EPRJ3 project directory differs from its registered destination.")
        indexes=[];pending=[observed];total_bytes=0;file_count=0
        while pending:
            current=pending.pop()
            for item in current.iterdir():
                self.safe(item)
                if item.is_symlink() or getattr(item,"is_junction",lambda:False)():
                    raise DrawingError("Imported RP2040 EPRJ3 project contains a linked file or directory.")
                if item.is_dir():
                    pending.append(item)
                elif item.is_file():
                    file_count+=1;total_bytes+=item.stat().st_size
                    if item.suffix.casefold()==".eprj3":indexes.append(item)
                else:
                    raise DrawingError("Imported RP2040 EPRJ3 project contains a non-regular filesystem entry.")
                if file_count+len(pending)>5000 or total_bytes>100*1024*1024:
                    raise DrawingError("Imported RP2040 EPRJ3 tree exceeds local inspection limits.")
        if len(indexes)!=1 or indexes[0].stat().st_size<=0:
            raise DrawingError("EDA did not create exactly one nonempty EPRJ3 index in the registered local destination.")
        return indexes[0]

    def copy_project(self, relative_path):
        if not isinstance(relative_path,str) or PureWindowsPath(relative_path).drive or Path(relative_path).is_absolute() or ".." in relative_path.replace("\\","/").split("/"):
            raise DrawingError("Native project path must be repository-relative.")
        src=self.safe(self.root/relative_path)
        if src.suffix.lower()==".epro2":
            return {"status":"needs_native_project","reason":"epro2 is an import archive. Export a local .eprj2 or .eprj3 project from EDA first; this tool never renames archives or creates a cloud project."}
        if not src.is_file() or src.suffix.lower() not in {".eprj2",".eprj3"}:
            raise DrawingError("Select a native .eprj2 file or .eprj3 index file.")
        folder = src.parent if src.suffix.lower()==".eprj3" else None
        if folder == self.root or (folder and self.base.is_relative_to(folder)):
            raise DrawingError("Folder projects must have a dedicated directory inside this repository.")
        if folder and len(list(folder.glob("*.eprj3"))) != 1:
            raise DrawingError("Select a dedicated directory with exactly one native project index.")
        if not folder and any(Path(str(src)+suffix).exists() for suffix in ("-wal","-shm","-journal")):
            raise DrawingError("Native database has active journal files; save and close it before copying.")
        paths=[]
        pending=[folder] if folder else []
        if not folder:paths=[src]
        while pending:
            current=self.safe(pending.pop())
            for item in sorted(current.iterdir()):
                self.safe(item)
                if item.is_dir():pending.append(item)
                else:paths.append(item)
                if len(paths)+len(pending)>5000:raise DrawingError("Native project tree exceeds copy limit.")
        files=[];total=0
        for p in paths:
            self.safe(p)
            if p.is_file():
                total+=p.stat().st_size;files.append(p)
                if len(files)>5000 or total>80*1024*1024:raise DrawingError("Native project exceeds copy limit.")
        inherited_target=self._registered_layout_copy_metadata(folder,src) if folder else None
        cid=uuid.uuid4().hex;dest=self.safe(self.base/"copies"/cid)
        original={}
        for p in files:
            rel=p.relative_to(folder) if folder else Path(p.name)
            before=p.read_bytes();original[rel.as_posix()]=digest(before)
            target=self.safe(dest/rel);target.parent.mkdir(parents=True,exist_ok=True)
            with target.open("xb") as f:f.write(before)
            if digest(p.read_bytes())!=original[rel.as_posix()]:raise DrawingError("Original changed during copy; copied snapshot not opened.")
        for p in files:
            rel=p.relative_to(folder) if folder else Path(p.name)
            if digest(p.read_bytes())!=original[rel.as_posix()]:raise DrawingError("Original changed during snapshot; copied project not opened.")
        if not folder and any(Path(str(src)+suffix).exists() for suffix in ("-wal","-shm","-journal")):
            raise DrawingError("Native database journal appeared while copying; copied project not opened.")
        entry=dest/src.name
        record={"copy_id":cid,"path":str(entry),"original_hashes":original,"original_path":relative_path}
        if inherited_target is not None:
            record.update(inherited_target)
        result=self.client._run_cli(["open","--path",str(entry),"--headless","true"],"open_working_copy")
        value=result.get("value")
        if result.get("status")!="ok" or not isinstance(value,dict) or not value.get("sessionId"):
            self.write(self.base/"copies"/f"{cid}.failed.json",record)
            return {"status":"unavailable","copy_id":cid,"copy_path":entry.relative_to(self.root).as_posix(),"reason":"Native copy created, but EDA session opening was not confirmed. No automatic retry."}
        record["session_id"]=value["sessionId"]
        self.write(self.base/"copies"/f"{cid}.json",record)
        self.bound(record)
        try:
            project=self.invoke(record,"focus_working_copy",{})
            project_uuid=project.get("project_uuid")
            if not isinstance(project_uuid,str) or not project_uuid:
                raise DrawingError("Working-copy focus did not return a valid project identity.")
        except DrawingError:
            project_tree=self._inspect_native_copy_project_tree(record)
            project_uuid=project_tree["project_uuid"]
            schematic_only=(len(project_tree["boards"])==1 and not project_tree["pcbs"] and
                len(project_tree["schematics"])==1)
            record["project_identity_source"]=("read_only_schematic_only_project_tree" if schematic_only
                else "read_only_native_project_tree")
        record["project_uuid"]=project_uuid
        self.rewrite(self.base/"copies"/f"{cid}.json",record)
        identity_receipt={"project_uuid":project_uuid}
        if record.get("project_identity_source")=="read_only_native_project_tree":
            identity_receipt.update({
                "source":"read_only_native_project_tree",
                "tree_sha256":project_tree["tree_sha256"],
                "action_script_sha256":project_tree["action_script_sha256"],
            })
        self.write(self.base/"copies"/f"{cid}.identity.json",identity_receipt)
        return {"status":"copy_opened","copy_id":cid,"session_id":record["session_id"],
                "path":entry.relative_to(self.root).as_posix(),"original_unchanged":True,
                "project_uuid":project_uuid,"identity_source":record.get("project_identity_source","focus_working_copy")}

    def _registered_layout_copy_metadata(self,folder,source_index):
        copies_root=self.safe(self.base/"copies")
        if folder.parent!=copies_root:
            return None
        source_copy_id=folder.name
        if not re.fullmatch(r"[0-9a-f]{32}",source_copy_id):
            return None
        source_record_path=self.safe(copies_root/f"{source_copy_id}.json")
        if not source_record_path.is_file():
            return None
        source_record=self.load(source_record_path)
        if (source_record.get("copy_id")!=source_copy_id or
                source_record.get("workspace_kind")!="native_copy" or
                not isinstance(source_record.get("project_uuid"),str) or
                Path(source_record.get("path","")).resolve()!=source_index.resolve() or
                source_record.get("layout_mode")!="schematic-derived" or
                source_record.get("g0_source_import_validation")!="pass" or
                source_record.get("schematic_linked_devices") is not True or
                not all(isinstance(source_record.get(key),str) and source_record[key] for key in
                    ("layout_board_name","layout_pcb_uuid","layout_schematic_uuid","source_board_name",
                     "source_pcb_uuid","source_schematic_uuid"))):
            return None
        return {
            "derived_from_copy_id":source_copy_id,
            "derived_from_project_uuid":source_record["project_uuid"],
            "workspace_kind":"native_copy",
            "layout_mode":source_record["layout_mode"],
            "layout_board_name":source_record["layout_board_name"],
            "layout_pcb_uuid":source_record["layout_pcb_uuid"],
            "layout_schematic_uuid":source_record["layout_schematic_uuid"],
            "source_board_name":source_record["source_board_name"],
            "source_pcb_uuid":source_record["source_pcb_uuid"],
            "source_schematic_uuid":source_record["source_schematic_uuid"],
            "schematic_linked_devices":True,
            "g0_source_import_validation":"pass",
            "layout_ready_for_placement":False,
        }

    def _inspect_native_copy_project_tree(self,record):
        copy_id=record.get("copy_id")
        path_value=record.get("path")
        if (record.get("workspace_kind") not in {None,"native_copy"} or
                not isinstance(copy_id,str) or not re.fullmatch(r"[0-9a-f]{32}",copy_id) or
                not isinstance(record.get("session_id"),str) or not record["session_id"] or
                not isinstance(path_value,str) or not path_value):
            raise DrawingError("Only an exact registered native copy can use project-tree identity recovery.")
        native_path=self.safe(Path(path_value))
        if (native_path.suffix.casefold()!=".eprj3" or not native_path.is_file() or
                not native_path.is_relative_to(self.base/"copies"/copy_id)):
            raise DrawingError("Project-tree identity recovery requires the exact copied EPRJ3 index.")
        self.bound(record)
        response=self.client.invoke_script("inspect_project",record["session_id"],{},backend="cli")
        value=response.get("value") if isinstance(response,dict) else None
        project=value.get("project") if isinstance(value,dict) else None
        project_uuid=project.get("uuid") if isinstance(project,dict) else None
        boards=value.get("boards") if isinstance(value,dict) else None
        pcbs=value.get("pcbs") if isinstance(value,dict) else None
        schematics=value.get("schematics") if isinstance(value,dict) else None
        if (not isinstance(response,dict) or response.get("status")!="observed" or
                not isinstance(value,dict) or value.get("ok") is not True or value.get("read_only") is not True or
                not isinstance(project_uuid,str) or not re.fullmatch(r"[0-9a-f]{16,64}",project_uuid) or
                not isinstance(boards,list) or not 1<=len(boards)<=64 or
                not isinstance(pcbs,list) or len(pcbs)>128 or
                not isinstance(schematics,list) or len(schematics)>128):
            raise DrawingError("Read-only project inspection did not confirm an exact native Board tree.")
        board_names=[row.get("name") for row in boards if isinstance(row,dict)]
        pcb_uuids=[row.get("uuid") for row in pcbs if isinstance(row,dict)]
        schematic_uuids=[row.get("uuid") for row in schematics if isinstance(row,dict)]
        if (len(board_names)!=len(boards) or any(not isinstance(name,str) or not name for name in board_names) or
                len(set(board_names))!=len(board_names) or len(pcb_uuids)!=len(pcbs) or
                any(not isinstance(uuid_value,str) or not uuid_value for uuid_value in pcb_uuids) or
                len(set(pcb_uuids))!=len(pcb_uuids) or len(schematic_uuids)!=len(schematics) or
                any(not isinstance(uuid_value,str) or not uuid_value for uuid_value in schematic_uuids) or
                len(set(schematic_uuids))!=len(schematic_uuids)):
            raise DrawingError("The inspected native project has malformed or duplicate document identities.")
        pcb_by_uuid={row["uuid"]:row for row in pcbs}
        schematic_by_uuid={row["uuid"]:row for row in schematics}
        used_pcbs=[]
        used_schematics=[]
        for board in boards:
            if board.get("project_uuid")!=project_uuid:
                raise DrawingError("The inspected Board tree contains a different project identity.")
            pcb=board.get("pcb")
            schematic=board.get("schematic")
            if pcb is not None:
                if (not isinstance(pcb,dict) or pcb.get("uuid") not in pcb_by_uuid or
                        pcb_by_uuid[pcb["uuid"]].get("parent_board_name")!=board["name"]):
                    raise DrawingError("A Board PCB association is absent or belongs to another Board.")
                used_pcbs.append(pcb["uuid"])
            if schematic is not None:
                if (not isinstance(schematic,dict) or schematic.get("uuid") not in schematic_by_uuid or
                        schematic_by_uuid[schematic["uuid"]].get("parent_board_name")!=board["name"] or
                        not isinstance(schematic.get("pages"),list) or
                        schematic.get("pages")!=schematic_by_uuid[schematic["uuid"]].get("pages")):
                    raise DrawingError("A Board schematic/page association is absent or belongs to another Board.")
                used_schematics.append(schematic["uuid"])
        if (sorted(used_pcbs)!=sorted(pcb_uuids) or
                sorted(used_schematics)!=sorted(schematic_uuids)):
            raise DrawingError("The inspected project contains orphan or multiply-associated PCB/SCH documents.")
        tree={"project_uuid":project_uuid,"boards":boards,"pcbs":pcbs,"schematics":schematics}
        canonical=json.dumps(tree,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode("utf-8")
        evidence=response.get("evidence") if isinstance(response.get("evidence"),dict) else {}
        return {**tree,"tree_sha256":digest(canonical),
            "action_script_sha256":evidence.get("script_sha256")}

    def _inspect_schematic_only_copy_identity(self, record):
        """Read one exact native copy and accept only a single Board/SCH with no PCB."""
        inspected=self._inspect_native_copy_project_tree(record)
        project_uuid=inspected["project_uuid"]
        boards=inspected["boards"]
        pcbs=inspected["pcbs"]
        schematics=inspected["schematics"]
        if len(boards)!=1 or pcbs or len(schematics)!=1:
            raise DrawingError("Read-only project inspection did not confirm one schematic-only Board.")
        board=boards[0]
        schematic=schematics[0]
        board_schematic=board.get("schematic")
        pages=schematic.get("pages")
        board_pages=board_schematic.get("pages") if isinstance(board_schematic,dict) else None
        if (board.get("project_uuid")!=project_uuid or not isinstance(board.get("name"),str) or
                board.get("pcb") is not None or not isinstance(board_schematic,dict) or
                board_schematic.get("uuid")!=schematic.get("uuid") or
                schematic.get("parent_board_name")!=board.get("name") or
                not isinstance(pages,list) or len(pages)!=1 or board_pages!=pages or
                not isinstance(pages[0],dict) or not isinstance(pages[0].get("uuid"),str) or not pages[0]["uuid"]):
            raise DrawingError("The inspected EPRJ3 tree is not exactly one Board/SCH page without a PCB.")
        return project_uuid

    def recover_native_schematic_only_copy_identity(self,copy_id):
        """Register an already-open SCH-only native copy using one read-only tree inspection."""
        cid=identity(copy_id)
        record_path=self.safe(self.base/"copies"/f"{cid}.json")
        if not record_path.is_file():
            raise DrawingError("Only an incomplete registered native copy can be recovered.")
        record=self.load(record_path)
        if record.get("copy_id")!=cid:
            raise DrawingError("Registered copy identity mismatch.")
        identity_path=self.safe(self.base/"copies"/f"{cid}.identity.json")
        if identity_path.is_file():
            existing=self.load(identity_path).get("project_uuid")
            if existing==record.get("project_uuid") and isinstance(existing,str):
                return {"status":"already_registered","copy_id":cid,"project_uuid":existing,
                        "eda_inspection_performed":False}
            raise DrawingError("The copy already has a conflicting or incomplete identity record.")
        observed_uuid=self._inspect_schematic_only_copy_identity(record)
        if record.get("project_uuid") not in {None,observed_uuid}:
            raise DrawingError("Inspected project UUID differs from the registered working-copy identity.")
        record["project_uuid"]=observed_uuid
        record["project_identity_source"]="read_only_schematic_only_project_tree"
        self.rewrite(record_path,record)
        self.write(identity_path,{"project_uuid":observed_uuid})
        return {"status":"identity_recovered","copy_id":cid,"project_uuid":observed_uuid,
                "identity_source":record["project_identity_source"],"eda_inspection_performed":True}

    def recover_native_copy_identity(self,copy_id):
        """Register an already-open native project copy from its exact read-only document tree."""
        cid=identity(copy_id)
        record_path=self.safe(self.base/"copies"/f"{cid}.json")
        if not record_path.is_file():
            raise DrawingError("Only an incomplete registered native copy can be recovered.")
        record=self.load(record_path)
        if record.get("copy_id")!=cid or record.get("workspace_kind") not in {None,"native_copy"}:
            raise DrawingError("Registered copy identity or workspace kind differs.")
        identity_path=self.safe(self.base/"copies"/f"{cid}.identity.json")
        if identity_path.is_file():
            existing=self.load(identity_path)
            if (existing.get("project_uuid")==record.get("project_uuid") and
                    isinstance(existing.get("project_uuid"),str)):
                return {"status":"already_registered","copy_id":cid,
                    "project_uuid":existing["project_uuid"],"eda_inspection_performed":False}
            raise DrawingError("The copy already has a conflicting or incomplete identity receipt.")
        inspected=self._inspect_native_copy_project_tree(record)
        observed_uuid=inspected["project_uuid"]
        if record.get("project_uuid") not in {None,observed_uuid}:
            raise DrawingError("Inspected project UUID differs from the registered working-copy identity.")
        manifest=record.get("original_hashes")
        if not isinstance(manifest,dict) or not manifest:
            raise DrawingError("The native copy does not have a source-byte hash manifest.")
        manifest_bytes=json.dumps(manifest,sort_keys=True,separators=(",",":"),allow_nan=False).encode("utf-8")
        identity_receipt={"project_uuid":observed_uuid,
            "identity_source":"read_only_native_project_tree",
            "tree_sha256":inspected["tree_sha256"],
            "action_script_sha256":inspected["action_script_sha256"],
            "source_file_manifest_sha256":digest(manifest_bytes)}
        record.update({"project_uuid":observed_uuid,"project_identity_source":"read_only_native_project_tree",
            "workspace_kind":"native_copy","project_tree_sha256":inspected["tree_sha256"]})
        self.rewrite(record_path,record)
        self.write(identity_path,identity_receipt)
        return {"status":"identity_recovered","copy_id":cid,"project_uuid":observed_uuid,
            "identity_source":record["project_identity_source"],"tree_sha256":inspected["tree_sha256"],
            "eda_inspection_performed":True}

    def import_reference_project(self,session_id,source_path,project_slug,file_type):
        if not isinstance(session_id,str) or not session_id:raise DrawingError("An explicit CLI session is required.")
        if not isinstance(project_slug,str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{2,47}",project_slug):
            raise DrawingError("Reference project slug must be a short lowercase name.")
        source=self.safe(self.root/source_path)
        source_root=self.safe(self.root/"local"/"board-challenges"/"sources")
        reference_root=self.safe(self.base/"references")
        valid_suffixes={"KiCad":{".zip"},"EAGLE":{".brd",".zip"}}
        if not source.is_relative_to(source_root) or source.suffix.lower() not in valid_suffixes.get(file_type,set()) or not source.is_file():
            raise DrawingError("Import a staged KiCad ZIP or an EAGLE BRD/ZIP from local/board-challenges/sources.")
        if type(source.stat().st_size) is not int or not 0<source.stat().st_size<=100*1024*1024:
            raise DrawingError("Reference ZIP is empty or exceeds the 100 MiB import limit.")
        if file_type not in {"KiCad","EAGLE"}:
            raise DrawingError("Only KiCad and EAGLE project packages are supported for reference import.")
        sessions=self.client.list_sessions().get("sessions",[])
        live=[item for item in sessions if item.get("session_id")==session_id and item.get("backend")=="cli" and item.get("status")=="alive"]
        if len(live)!=1:raise DrawingError("Reference import requires one exact live native CLI session.")
        session_check=self.client.invoke_script("inspect_project",session_id,{},backend="cli")
        session_value=session_check.get("value")
        blank=(isinstance(session_value,dict) and session_value.get("status")=="unavailable" and
               session_value.get("reason")=="No current project is selected in EDA.")
        if not blank:
            raise DrawingError("Reference import must use a blank EDA project session.")
        reference_root.mkdir(parents=True,exist_ok=True)
        for project_record_path in reference_root.glob("*.json"):
            if not project_record_path.is_file():continue
            previous=self.load(project_record_path)
            if previous.get("project_slug")==project_slug and previous.get("workspace_kind")=="imported_reference_project":
                raise DrawingError("This reference project slug already has an imported project registration.")
        source_sha256=digest(source.read_bytes())
        previous_attempts=[]
        for previous_attempt in sorted(reference_root.glob("*.attempt.json")):
            if not previous_attempt.is_file():continue
            attempt_record=self.load(previous_attempt)
            if attempt_record.get("project_slug")!=project_slug:continue
            if attempt_record.get("source_sha256") not in {None,source_sha256}:
                raise DrawingError("A prior attempt used a different source archive; inspect it before importing.")
            previous_result=self.safe(reference_root/previous_attempt.name.replace(".attempt.json",".result.json"))
            if not previous_result.is_file():
                raise DrawingError("A prior import has no result receipt; project creation may have succeeded.")
            receipt=self.load(previous_result)
            result_value=receipt.get("eda_result") if isinstance(receipt.get("eda_result"),dict) else {}
            if receipt.get("project_uuid") or result_value.get("project_uuid"):
                raise DrawingError("A prior attempt returned a project UUID; inspect and resume that project instead of importing again.")
            previous_attempts.append({"attempt_path":previous_attempt,"result_path":previous_result,"receipt":receipt})
        if len(previous_attempts)>=3:
            raise DrawingError("The bounded reference-import submission limit has been reached.")

        lookup_root=self.safe(reference_root/"project-lookups"/project_slug)
        lookup_root.mkdir(parents=True,exist_ok=True)
        lookup_records=[]
        lookup_count=2 if previous_attempts else 1
        for lookup_index in range(lookup_count):
            lookup=self.client.invoke_script("inspect_project_by_slug",session_id,
                {"project_slug":project_slug},backend="cli",timeout_seconds=60)
            observed=lookup.get("value") if isinstance(lookup,dict) else None
            lookup_record={"project_slug":project_slug,"lookup_index":lookup_index,
                "absence_confirmed":isinstance(observed,dict) and observed.get("absence_confirmed") is True and observed.get("exact_match_count")==0,
                "exact_match_count":observed.get("exact_match_count") if isinstance(observed,dict) else None,
                "action_sha256":(lookup.get("evidence") or {}).get("script_sha256") if isinstance(lookup,dict) else None,
                "transport_status":lookup.get("status") if isinstance(lookup,dict) else None}
            lookup_path=self.safe(lookup_root/f"{uuid.uuid4().hex}.json")
            self.write(lookup_path,lookup_record)
            lookup_records.append({**lookup_record,"path":lookup_path.relative_to(self.root).as_posix()})
            if not lookup_record["absence_confirmed"]:
                raise DrawingError("A read-only exact-project lookup did not confirm the slug is absent; no import was submitted.")
            if previous_attempts and lookup_index==0:time.sleep(1)

        recovery_evidence=None
        if previous_attempts:
            recovery_dir=self.safe(reference_root/"import-recovery"/project_slug)
            recovery_dir.mkdir(parents=True,exist_ok=True)
            recovery_id=uuid.uuid4().hex
            recovery_evidence={"recovery_id":recovery_id,"project_slug":project_slug,
                "source_sha256":source_sha256,"status":"absence_confirmed_after_prior_attempts",
                "previous_attempts":[{"attempt":row["attempt_path"].relative_to(self.root).as_posix(),
                    "result":row["result_path"].relative_to(self.root).as_posix(),
                    "prior_source_project_may_exist":row["receipt"].get("source_project_may_exist"),
                    "prior_import_submitted":row["receipt"].get("import_submitted")} for row in previous_attempts],
                "absence_lookups":lookup_records,"maximum_total_submissions":3}
            recovery_path=self.safe(recovery_dir/f"{recovery_id}.json")
            self.write(recovery_path,recovery_evidence)
            recovery_evidence={**recovery_evidence,"path":recovery_path.relative_to(self.root).as_posix()}
        cid=uuid.uuid4().hex
        attempt=self.safe(reference_root/f"{cid}.attempt.json")
        friendly_name=f"PCB visual reference - {project_slug}"
        imported=None;transport=None
        attempt_record={"status":"started","project_slug":project_slug,
            "source_path":source.relative_to(self.root).as_posix(),"source_sha256":source_sha256,
            "file_type":file_type,"destination":"new_user_project","public_source":True,
            "pre_import_absence_lookups":lookup_records,"recovery_evidence":recovery_evidence}
        self.write(attempt,attempt_record)
        try:
            transport=self.client.invoke_script("import_reference_project",session_id,{
                "source_path":str(source),"project_slug":project_slug,"project_friendly_name":friendly_name,
                "file_type":file_type,"destination":"new_user_project"},backend="cli",timeout_seconds=600)
            imported=transport.get("value") if isinstance(transport,dict) else None
            if not isinstance(imported,dict) or imported.get("ok") is not True:
                reason=imported.get("reason") if isinstance(imported,dict) else (transport.get("reason") or transport.get("status") if isinstance(transport,dict) else "unknown result")
                raise DrawingError("EDA reference import failed: "+str(reason))
            boards=imported.get("boards")
            if not isinstance(boards,list) or len(boards)!=1:
                raise DrawingError("Imported reference must contain exactly one Board for this visual test.")
            board=boards[0]
            if any(not isinstance(board.get(key),str) or not board[key] for key in ("board_name","pcb_uuid","schematic_uuid")):
                raise DrawingError("Imported reference Board identity is incomplete.")
            record={"copy_id":cid,"workspace_kind":"imported_reference_project","status":"reference_project_imported",
                "project_slug":project_slug,"session_id":session_id,"project_uuid":imported.get("project_uuid"),
                "source_path":source.relative_to(self.root).as_posix(),"source_sha256":source_sha256,
                "file_type":file_type,"source_board_name":board["board_name"],"source_pcb_uuid":board["pcb_uuid"],
                "source_schematic_uuid":board["schematic_uuid"],"pcb_uuid":None,"schematic_uuid":board["schematic_uuid"],
                "project_friendly_name":imported.get("friendly_name"),"destination":"new_user_project",
                "layout_ready_for_placement":False,"source_files_are_public":True,
                "action_sha256":(transport.get("evidence") or {}).get("script_sha256") if isinstance(transport,dict) else None}
            if not isinstance(record["project_uuid"],str) or not record["project_uuid"]:
                raise DrawingError("EDA did not return the new user project UUID.")
            if digest(source.read_bytes())!=source_sha256:
                raise DrawingError("The staged public source changed during import; preserve the created project for inspection.")
            self.write(self.safe(reference_root/f"{cid}.json"),record)
            self.write(self.safe(reference_root/f"{cid}.result.json"),record)
            return {key:value for key,value in record.items() if key!="session_id"}
        except Exception as exc:
            action_submitted=(isinstance(imported,dict) and imported.get("import_submitted") is True)
            project_uuid=(imported.get("project_uuid") if isinstance(imported,dict) else None)
            source_project_may_exist=bool(project_uuid or (isinstance(imported,dict) and
                (imported.get("project_created") is True or imported.get("source_project_may_exist") is True)) or
                not (isinstance(imported,dict) and imported.get("import_submitted") is False))
            receipt={"status":"recovery_required","project_slug":project_slug,"source_path":source.relative_to(self.root).as_posix(),
                "error_type":type(exc).__name__,"reason":str(exc)[:400],
                "destination":"new_user_project","source_project_may_exist":source_project_may_exist,
                "outcome_unknown":source_project_may_exist and not project_uuid,
                "import_submitted":action_submitted or source_project_may_exist,
                "project_uuid":project_uuid,"eda_result":imported if isinstance(imported,dict) else None,
                "transport_status":transport.get("status") if isinstance(transport,dict) else "exception",
                "action_sha256":(transport.get("evidence") or {}).get("script_sha256") if isinstance(transport,dict) else None,
                "recovery_evidence":recovery_evidence,"files_present":[]}
            result_path=self.safe(reference_root/f"{cid}.result.json")
            if not result_path.exists():self.write(result_path,receipt)
            if isinstance(exc,DrawingError):raise
            raise DrawingError("Reference import outcome is uncertain; inspect its local result record before retrying.") from exc

    def import_local_epro2(self,session_id):
        return self._import_local_epro2_archive(
            session_id,
            self.safe(self.root/"local"/"g0"/"source-project.epro2"),
            self.safe(self.root/"local"/"g0"/"native-project"),
            self.safe(self.root/"local"/"g0"/"native-import-attempts"),
        )

    def import_local_public_epro2(self,session_id,source_id):
        if not isinstance(source_id,str) or not re.fullmatch(r"case-[a-z0-9-]{3,100}",source_id):
            raise DrawingError("A registered public hardware source ID is required.")
        sources_path=self.safe(self.root/"research"/"cases"/"sources.json")
        if not sources_path.is_file():
            raise DrawingError("The public case-source registry is absent.")
        sources=self.load(sources_path)
        matches=[row for row in sources if isinstance(row,dict) and row.get("id")==source_id]
        if len(matches)!=1:
            raise DrawingError("The public case-source ID is absent or ambiguous.")
        source_record=matches[0]
        if "CERN-OHL-S-2.0" not in str(source_record.get("license_or_terms","")):
            raise DrawingError("This local public-project importer accepts only a registered CERN-OHL-S-2.0 hardware archive.")
        snapshot_relative=source_record.get("local_path")
        snapshot_sha=source_record.get("sha256")
        if (not isinstance(snapshot_relative,str) or not isinstance(snapshot_sha,str) or
                not re.fullmatch(r"[0-9a-f]{64}",snapshot_sha)):
            raise DrawingError("The registered public source lacks its hash-pinned license/readme snapshot.")
        snapshot=self.safe(self.root/snapshot_relative)
        if (not snapshot.is_file() or snapshot.is_symlink() or
                digest(snapshot.read_bytes())!=snapshot_sha):
            raise DrawingError("The registered public source license/readme snapshot is absent or has a different SHA-256.")
        try:
            artifact_receipt=json.loads(snapshot.read_text(encoding="utf-8"))
        except (UnicodeError,json.JSONDecodeError) as exc:
            raise DrawingError("The registered public artifact receipt is malformed.") from exc
        if (not isinstance(artifact_receipt,dict) or
                artifact_receipt.get("format")!="OpenEMG public EPRO2 source artifact receipt v1" or
                artifact_receipt.get("repository")!="https://github.com/makoshan/OpenEMG" or
                artifact_receipt.get("url")!=source_record.get("url")):
            raise DrawingError("The public hardware source row is not bound to its exact EPRO2 artifact receipt.")
        relative_archive=artifact_receipt.get("ignored_local_artifact")
        expected_archive_sha=artifact_receipt.get("sha256")
        commit=artifact_receipt.get("commit")
        if (not isinstance(relative_archive,str) or
                not relative_archive.replace("\\","/").startswith("local/board-challenges/sources/") or
                Path(relative_archive).suffix.casefold()!=".epro2" or
                not isinstance(expected_archive_sha,str) or not re.fullmatch(r"[0-9a-f]{64}",expected_archive_sha) or
                not isinstance(commit,str) or not re.fullmatch(r"[0-9a-f]{40}",commit) or
                not isinstance(artifact_receipt.get("git_blob_sha1"),str) or
                not re.fullmatch(r"[0-9a-f]{40}",artifact_receipt["git_blob_sha1"])):
            raise DrawingError("The registered public EPRO2 artifact path, commit or hash is incomplete.")
        normalized_archive=relative_archive.replace("\\","/")
        if (f"/{commit}/" not in f"/{normalized_archive.lstrip('/')}" or
                type(artifact_receipt.get("bytes")) is not int or artifact_receipt["bytes"]<=0):
            raise DrawingError("The public EPRO2 artifact path does not match its pinned repository commit and Git blob record.")
        source=self.safe(self.root/relative_archive)
        if not source.is_file() or source.is_symlink() or getattr(source,"is_junction",lambda:False)():
            raise DrawingError("The pinned public EPRO2 source archive is absent or linked.")
        source_hash=digest(source.read_bytes())
        if source_hash!=expected_archive_sha or source.stat().st_size!=artifact_receipt.get("bytes"):
            raise DrawingError("The pinned public EPRO2 source archive failed its SHA-256 check.")
        if source.stat().st_size>100*1024*1024 or not zipfile.is_zipfile(source):
            raise DrawingError("The public EPRO2 source is not a bounded ZIP archive.")
        with zipfile.ZipFile(source,"r") as archive:
            infos=archive.infolist()
            if len(infos)>5000 or sum(item.file_size for item in infos)>100*1024*1024:
                raise DrawingError("The public EPRO2 ZIP exceeds the local archive bounds.")
            if archive.testzip() is not None:
                raise DrawingError("The public EPRO2 ZIP failed its CRC check.")
            names=[item.filename for item in infos]
            if (len(names)!=len(set(names)) or any(
                    not item or item.startswith(("/","\\")) or "\\" in item or
                    any(part in {".",".."} for part in item.rstrip("/").split("/"))
                    for item in names)):
                raise DrawingError("The public EPRO2 ZIP contains duplicate or unsafe member paths.")
        target=self.safe(self.base/"public-projects"/source_hash)
        attempts_root=self.safe(self.base/"public-import-attempts"/source_hash)
        return self._import_local_epro2_archive(
            session_id,source,target,attempts_root,
            source_id=source_id,source_commit=commit,
        )

    def import_local_rp2040_kicad(self,session_id):
        attempts_root=self.safe(self.root/"local"/"board-challenges"/"native-project-attempts"/
            RP2040_LOCAL_KICAD_ARCHIVE_SHA256)
        if attempts_root.is_symlink() or getattr(attempts_root,"is_junction",lambda:False)():
            raise DrawingError("The RP2040 local-import attempt directory must not be linked.")
        attempts_root.mkdir(parents=True,exist_ok=True)
        lock_path=self.safe(attempts_root/".import.lock")
        with exclusive_file_lock(lock_path):
            return self._import_local_rp2040_kicad_locked(session_id)

    def _import_local_rp2040_kicad_locked(self,session_id):
        """Convert only the registered RP2040 MIT KiCad ZIP to a local EPRJ3 project."""
        source_id=RP2040_LOCAL_KICAD_SOURCE_ID
        expected_license_id=RP2040_LOCAL_KICAD_LICENSE_ID
        expected_sha=RP2040_LOCAL_KICAD_ARCHIVE_SHA256
        expected_source_relative=RP2040_LOCAL_KICAD_ARCHIVE_PATH
        sources_path=self.safe(self.root/"research"/"cases"/"sources.json")
        if not sources_path.is_file():
            raise DrawingError("The public case-source registry is absent.")
        sources=self.load(sources_path)
        source_rows=[row for row in sources if isinstance(row,dict) and row.get("id")==source_id]
        license_rows=[row for row in sources if isinstance(row,dict) and row.get("id")==expected_license_id]
        if len(source_rows)!=1 or len(license_rows)!=1:
            raise DrawingError("The RP2040 archive or its MIT license identity is absent or ambiguous in the source registry.")
        source_record,license_record=source_rows[0],license_rows[0]
        if ("MIT" not in str(source_record.get("license_or_terms","")) or
                "MIT" not in str(license_record.get("license_or_terms",""))):
            raise DrawingError("The registered RP2040 local-import source is not explicitly MIT licensed.")
        receipt_relative=source_record.get("local_path")
        receipt_sha=source_record.get("sha256")
        if (receipt_relative!=RP2040_LOCAL_KICAD_RECEIPT_PATH or
                not isinstance(receipt_sha,str) or not re.fullmatch(r"[0-9a-f]{64}",receipt_sha)):
            raise DrawingError("The registered RP2040 Pro-compatible archive does not have its exact pinned artifact receipt.")
        receipt_path=self.safe(self.root/receipt_relative)
        if (not receipt_path.is_file() or receipt_path.is_symlink() or
                digest(receipt_path.read_bytes())!=receipt_sha):
            raise DrawingError("The RP2040 archive receipt is absent, linked, or has a different SHA-256.")
        try:
            artifact=self.load(receipt_path)
        except (OSError,UnicodeError,json.JSONDecodeError) as exc:
            raise DrawingError("The RP2040 archive receipt is malformed.") from exc
        if (artifact.get("format")!="RP2040 Pro-compatible KiCad archive receipt v1" or
                artifact.get("source_license_id")!=expected_license_id or
                artifact.get("file_type")!="KiCad" or
                artifact.get("native_output_format")!="EPRJ3" or
                artifact.get("ignored_local_artifact")!=expected_source_relative or
                artifact.get("sha256")!=expected_sha or
                artifact.get("public_archive_url")!=source_record.get("url") or
                type(artifact.get("bytes")) is not int or artifact["bytes"]<=0):
            raise DrawingError("The RP2040 archive receipt does not bind the approved MIT KiCad source and local EPRJ3 import.")
        license_path=self.safe(self.root/license_record.get("local_path",""))
        if (not license_path.is_file() or license_path.is_symlink() or
                digest(license_path.read_bytes())!=license_record.get("sha256") or
                b"MIT License" not in license_path.read_bytes()):
            raise DrawingError("The registered upstream MIT license snapshot is absent, changed, or not an MIT license.")
        source=self.safe(self.root/expected_source_relative)
        if (not source.is_file() or source.is_symlink() or getattr(source,"is_junction",lambda:False)() or
                source.stat().st_size!=artifact["bytes"] or digest(source.read_bytes())!=expected_sha or
                not zipfile.is_zipfile(source)):
            raise DrawingError("The RP2040 Pro-compatible KiCad archive is absent or failed its registered hash/ZIP check.")
        try:
            with zipfile.ZipFile(source,"r") as archive:
                entries=archive.infolist()
                names=[item.filename for item in entries]
                if (not entries or len(entries)>5000 or
                        sum(item.file_size for item in entries)>100*1024*1024 or
                        len(names)!=len(set(names)) or archive.testzip() is not None or
                        any(not name or name.startswith(("/","\\")) or "\\" in name or
                            ":" in name.split("/")[0] or
                            any(part in {".",".."} for part in name.rstrip("/").split("/"))
                            for name in names) or
                        any((item.external_attr>>16)&0o170000==0o120000 for item in entries)):
                    raise DrawingError("The RP2040 KiCad archive exceeds limits, has unsafe members, or failed ZIP CRC validation.")
                license_names=[name for name in names if name.endswith("/LICENSE.txt")]
                project_members={Path(name).suffix.casefold() for name in names}
                if (len(license_names)!=1 or not {".kicad_pcb",".kicad_sch",".kicad_pro"}.issubset(project_members)):
                    raise DrawingError("The RP2040 archive lacks one MIT license or the complete KiCad PCB/SCH/project inventory.")
                archive_license=archive.read(license_names[0])
                if b"MIT License" not in archive_license:
                    raise DrawingError("The RP2040 KiCad archive does not contain its registered MIT license text.")
        except (OSError,zipfile.BadZipFile,RuntimeError) as exc:
            if isinstance(exc,DrawingError):raise
            raise DrawingError("The RP2040 KiCad ZIP could not be safely inspected.") from exc

        if not isinstance(session_id,str) or not session_id:
            raise DrawingError("An explicit local EDA CLI session is required.")
        sessions=self.client.list_sessions().get("sessions",[])
        live=[item for item in sessions if item.get("session_id")==session_id and
              item.get("backend")=="cli" and item.get("status")=="alive"]
        if len(live)!=1:
            raise DrawingError("Local KiCad conversion requires one exact live native CLI session.")

        target=self.safe(self.root/"local"/"board-challenges"/"native-projects"/expected_sha)
        attempts_root=self.safe(self.root/"local"/"board-challenges"/"native-project-attempts"/expected_sha)
        if attempts_root.exists() and (attempts_root.is_symlink() or getattr(attempts_root,"is_junction",lambda:False)()):
            raise DrawingError("The RP2040 local-import attempt directory must not be linked.")
        retryable_preflight_count=0
        successful_receipt=None
        successful_attempt_id=None
        if attempts_root.exists():
            attempt_paths=sorted(attempts_root.glob("*.attempt.json"))
            result_paths=sorted(attempts_root.glob("*.result.json"))
            attempt_ids={path.name[:-len(".attempt.json")] for path in attempt_paths}
            result_ids={path.name[:-len(".result.json")] for path in result_paths}
            if attempt_ids!=result_ids:
                raise DrawingError("RP2040 import attempt and result receipts are incomplete or unpaired.")
            for attempt_path in attempt_paths:
                attempt_id=attempt_path.name[:-len(".attempt.json")]
                previous_attempt=self.load(attempt_path)
                result_path=self.safe(attempts_root/f"{attempt_id}.result.json")
                previous=self.load(result_path)
                if (previous_attempt.get("attempt_id")!=attempt_id or previous.get("attempt_id")!=attempt_id or
                        previous_attempt.get("source_id")!=source_id or previous.get("source_id")!=source_id or
                        previous_attempt.get("source_license_id")!=expected_license_id or
                        previous.get("source_license_id")!=expected_license_id or
                        previous_attempt.get("source_path")!=source.relative_to(self.root).as_posix() or
                        previous.get("source_path")!=source.relative_to(self.root).as_posix() or
                        previous_attempt.get("source_sha256")!=expected_sha or previous.get("source_sha256")!=expected_sha or
                        previous_attempt.get("source_bytes")!=source.stat().st_size or
                        previous.get("source_bytes")!=source.stat().st_size or
                        previous_attempt.get("source_receipt_sha256")!=receipt_sha or
                        previous.get("source_receipt_sha256")!=receipt_sha or
                        previous_attempt.get("project_directory")!=target.relative_to(self.root).as_posix() or
                        previous.get("project_directory")!=target.relative_to(self.root).as_posix() or
                        previous_attempt.get("target_file_format")!="EPRJ3" or previous.get("target_file_format")!="EPRJ3"):
                    raise DrawingError("A prior RP2040 import attempt/result pair does not match this exact source and target.")
                if previous.get("status")=="local_kicad_project_imported":
                    boards=previous.get("boards")
                    if (successful_receipt is not None or previous.get("retry_allowed") is not False or
                            previous.get("local_only") is not True or previous.get("cloud_upload") is not False or
                            not isinstance(previous.get("project_uuid"),str) or not previous["project_uuid"] or
                            not isinstance(boards,list) or not 1<=len(boards)<=64 or
                            type(previous.get("board_count")) is not int or previous["board_count"]!=len(boards) or
                            any(not isinstance(board,dict) or not all(isinstance(board.get(key),str) and board[key]
                                for key in ("board_name","pcb_uuid","schematic_uuid")) for board in boards) or
                            not isinstance(previous.get("project_index"),str)):
                        raise DrawingError("A prior successful RP2040 receipt is ambiguous or does not match this archive.")
                    successful_receipt=previous
                    successful_attempt_id=attempt_id
                    continue
                if (previous.get("status") in {
                        "precondition_failed_no_project_created",
                        "client_preflight_rejected_no_eda_invocation",
                    } and previous.get("retry_allowed") is True):
                    retryable_preflight_count+=1
                    continue
                raise DrawingError("A prior RP2040 KiCad import may have created project files; unknown/partial attempts cannot be retried.")
        if target.exists() or target.is_symlink() or getattr(target,"is_junction",lambda:False)():
            if successful_receipt is None:
                raise DrawingError("The hash-named RP2040 native-project destination already exists without a matching successful receipt.")
            try:
                index_path=self._inspect_rp2040_eprj3_tree(target)
                receipt_index=self.safe(self.root/successful_receipt["project_index"]).resolve(strict=True)
            except DrawingError:
                raise
            except (KeyError,OSError,RuntimeError,TypeError,ValueError) as exc:
                raise DrawingError("A prior successful RP2040 receipt points to a missing or invalid EPRJ3 index.") from exc
            if (index_path.resolve()!=receipt_index or not receipt_index.is_file() or
                    receipt_index.suffix.casefold()!=".eprj3" or not receipt_index.is_relative_to(target.resolve()) or
                    index_path.stat().st_size<=0 or successful_receipt.get("attempt_id")!=successful_attempt_id):
                raise DrawingError("The previously imported RP2040 EPRJ3 tree differs from its paired success receipt.")
            return {**successful_receipt,"already_imported":True}
        if successful_receipt is not None:
            raise DrawingError("A prior RP2040 import receipt exists but its native destination is missing; do not re-import automatically.")
        if retryable_preflight_count>=2:
            raise DrawingError("The RP2040 local KiCad offline-mode precondition retry limit was reached.")

        target.parent.mkdir(parents=True,exist_ok=True)
        attempts_root.mkdir(parents=True,exist_ok=True)
        attempt_id=uuid.uuid4().hex
        attempt_path=self.safe(attempts_root/f"{attempt_id}.attempt.json")
        result_path=self.safe(attempts_root/f"{attempt_id}.result.json")
        attempt={"attempt_id":attempt_id,"session_id":session_id,"source_id":source_id,
            "source_license_id":expected_license_id,"source_path":source.relative_to(self.root).as_posix(),
            "source_sha256":expected_sha,"source_bytes":source.stat().st_size,
            "source_receipt_sha256":receipt_sha,"project_directory":target.relative_to(self.root).as_posix(),
            "target_file_format":"EPRJ3","api_file_type":"KiCad","destination":"offline_client_local_path",
            "cloud_upload":False,"status":"started"}
        self.write(attempt_path,attempt)
        try:
            transport=self.client.invoke_script("import_local_kicad_zip",session_id,{
                "source_path":source.as_posix(),"project_directory":target.as_posix(),
                "expected_source_sha256":expected_sha},backend="cli",timeout_seconds=600)
        except Exception as exc:
            if type(exc).__name__=="EdaClientError":
                result={**attempt,"status":"client_preflight_rejected_no_eda_invocation","retry_allowed":True,
                    "project_created":False,"source_project_may_exist":False,
                    "eda_invocation_started":False,"error_type":type(exc).__name__,"reason":str(exc)[:400]}
                self.write(result_path,result)
                return {key:value for key,value in result.items() if key!="session_id"}
            self.write(result_path,{**attempt,"status":"outcome_unknown","retry_allowed":False,
                "project_created":None,"source_project_may_exist":True,"eda_invocation_started":True,
                "error_type":type(exc).__name__,"reason":str(exc)[:400]})
            raise DrawingError("RP2040 local KiCad import outcome is unknown. Preserve its target and never retry automatically.") from exc

        value=transport.get("value") if isinstance(transport,dict) else None
        if (isinstance(value,dict) and value.get("status")=="precondition_failed_no_project_created" and
                value.get("project_created") is False and value.get("archive_read") is False):
            result={**attempt,"status":"precondition_failed_no_project_created","retry_allowed":True,
                "project_created":False,"source_project_may_exist":False,"archive_read":False,
                "eda_invocation_started":True,"transport_status":transport.get("status"),
                "transport_ok":transport.get("transport_ok") is True,"action_status":value.get("status"),
                "action_sha256":(transport.get("evidence") or {}).get("script_sha256"),
                "eda_result":value}
            self.write(result_path,result)
            return {key:item for key,item in result.items() if key!="session_id"}

        successful=(isinstance(value,dict) and value.get("ok") is True and
                    value.get("status")=="local_kicad_project_imported")
        if not successful:
            action_status=value.get("status") if isinstance(value,dict) else None
            project_created=value.get("project_created") if isinstance(value,dict) else None
            created=project_created is True
            may_exist=(created or (isinstance(value,dict) and
                (value.get("source_project_may_exist") is True or action_status in {"partial","outcome_unknown"})))
            status="partial_or_failed" if created or action_status=="partial" else "outcome_unknown"
            result={**attempt,"status":status,"retry_allowed":False,
                "project_created":True if created else None if may_exist else False,
                "source_project_may_exist":may_exist,
                "transport_status":transport.get("status") if isinstance(transport,dict) else None,
                "transport_ok":transport.get("transport_ok") is True if isinstance(transport,dict) else False,
                "action_status":action_status,
                "action_sha256":(transport.get("evidence") or {}).get("script_sha256") if isinstance(transport,dict) else None,
                "eda_result":value if isinstance(value,dict) else None}
            self.write(result_path,result)
            raise DrawingError("EDA did not confirm a complete local KiCad import; its outcome is unknown or partial, preserve the target and do not retry.")

        boards=value.get("boards")
        if (value.get("local_only") is not True or value.get("cloud_upload") is not False or
                value.get("source_id")!=source_id or value.get("source_sha256")!=expected_sha or
                value.get("project_directory")!=target.as_posix() or value.get("file_format")!="EPRJ3" or
                not isinstance(value.get("project_uuid"),str) or not value["project_uuid"] or
                not isinstance(boards,list) or not 1<=len(boards)<=64 or
                any(not isinstance(board,dict) or not all(isinstance(board.get(key),str) and board[key]
                    for key in ("board_name","pcb_uuid","schematic_uuid")) for board in boards)):
            result={**attempt,"status":"partial_or_failed","retry_allowed":False,"source_project_may_exist":True,
                "eda_result":value,"reason":"Native KiCad import response lacks exact local provenance or complete Board identities."}
            self.write(result_path,result)
            raise DrawingError(result["reason"])
        project_uuid=value["project_uuid"]
        try:
            observed_directory=self.safe(Path(value["project_directory"])).resolve(strict=True)
            project_index=self._inspect_rp2040_eprj3_tree(target)
            if observed_directory!=target.resolve():
                raise DrawingError("EDA created the EPRJ3 project outside the registered local destination.")
        except Exception as exc:
            result={**attempt,"status":"partial_or_failed","retry_allowed":False,
                "project_created":True,"source_project_may_exist":True,"eda_result":value,
                "validation_error_type":type(exc).__name__,"validation_error":str(exc)[:400]}
            self.write(result_path,result)
            if isinstance(exc,DrawingError):raise
            raise DrawingError("EDA imported the RP2040 project but local EPRJ3 validation failed.") from exc

        result={**attempt,"status":"local_kicad_project_imported","retry_allowed":False,
            "project_uuid":project_uuid,"project_directory":target.relative_to(self.root).as_posix(),
            "project_index":project_index.relative_to(self.root).as_posix(),
            "board_count":len(boards),"boards":boards,"local_only":True,"cloud_upload":False,
            "transport_status":transport.get("status"),"transport_ok":transport.get("transport_ok") is True,
            "action_status":value.get("status"),
            "action_sha256":(transport.get("evidence") or {}).get("script_sha256"),
            "eda_version":value.get("editor_version"),"limitation":value.get("limitation")}
        self.write(result_path,result)
        return {key:item for key,item in result.items() if key!="session_id"}

    def _import_local_epro2_archive(self,session_id,source,target,attempts_root,*,source_id=None,source_commit=None):
        if not isinstance(session_id,str) or not session_id:
            raise DrawingError("An explicit local EDA CLI session is required.")
        sessions=self.client.list_sessions().get("sessions",[])
        live=[item for item in sessions if item.get("session_id")==session_id and
              item.get("backend")=="cli" and item.get("status")=="alive"]
        if len(live)!=1:
            raise DrawingError("Local archive conversion requires one exact live native CLI session.")
        if not source.is_file() or source.is_symlink() or getattr(source,"is_junction",lambda:False)():
            raise DrawingError("The registered local EPRO2 archive is absent or linked.")
        source_hash=digest(source.read_bytes())
        target.parent.mkdir(parents=True,exist_ok=True)
        if target.exists() or target.is_symlink() or getattr(target,"is_junction",lambda:False)():
            raise DrawingError("The dedicated native-project destination already exists; inspect its previous attempt before continuing.")
        attempts_root.mkdir(parents=True,exist_ok=True)
        if attempts_root.is_symlink() or getattr(attempts_root,"is_junction",lambda:False)():
            raise DrawingError("Local EPRO2 attempt directory must not be linked.")
        precondition_attempt_count=0
        for previous_attempt in attempts_root.glob("*.attempt.json"):
            previous=self.load(previous_attempt)
            previous_result=self.safe(attempts_root/previous_attempt.name.replace(".attempt.json",".result.json"))
            if not previous_result.is_file():
                raise DrawingError("A prior local EPRO2 import has no result receipt; inspect its destination before retrying.")
            receipt=self.load(previous_result)
            known_local_preflight_rejection=(
                source_id is not None and receipt.get("status")=="unknown" and
                receipt.get("error_type")=="EdaClientError" and
                "Local EPRO2 conversion requires the exact isolated source hash" in str(receipt.get("reason","")) and
                receipt.get("source_sha256")==source_hash and not target.exists()
            )
            if receipt.get("status")=="precondition_failed_no_project_created" and receipt.get("retry_allowed") is True:
                precondition_attempt_count+=1
            if ((receipt.get("status")!="precondition_failed_no_project_created" or
                    receipt.get("retry_allowed") is not True) and not known_local_preflight_rejection):
                raise DrawingError("A prior local EPRO2 import may have created project files; do not retry this archive automatically.")
        if source_id is not None and precondition_attempt_count>=2:
            raise DrawingError("The public local import precondition retry limit was reached; change Pro mode before another attempt.")
        attempt_id=uuid.uuid4().hex
        attempt_path=self.safe(attempts_root/f"{attempt_id}.attempt.json")
        result_path=self.safe(attempts_root/f"{attempt_id}.result.json")
        attempt={"attempt_id":attempt_id,"session_id":session_id,
            "source_path":source.relative_to(self.root).as_posix(),"source_sha256":source_hash,
            "project_directory":target.relative_to(self.root).as_posix(),
            "source_id":source_id,"source_repository_commit":source_commit,
            "target_file_format":"EPRJ3","api_file_type":"JLCEDA Pro","status":"started"}
        recoverable_preflights=[]
        for previous_attempt in attempts_root.glob("*.attempt.json"):
            previous_result_path=self.safe(attempts_root/previous_attempt.name.replace(".attempt.json",".result.json"))
            if previous_result_path.is_file():
                previous_result=self.load(previous_result_path)
                if (previous_result.get("status")=="unknown" and previous_result.get("error_type")=="EdaClientError" and
                        "Local EPRO2 conversion requires the exact isolated source hash" in str(previous_result.get("reason","")) and
                        previous_result.get("source_sha256")==source_hash):
                    recoverable_preflights.append({"path":previous_result_path.relative_to(self.root).as_posix(),
                        "sha256":digest(previous_result_path.read_bytes())})
        if recoverable_preflights:
            attempt["proven_local_preflight_recovery"] = recoverable_preflights
        self.write(attempt_path,attempt)
        try:
            transport=self.client.invoke_script("import_local_epro2",session_id,{
                "source_path":source.as_posix(),"project_directory":target.as_posix(),
                "expected_source_sha256":source_hash},backend="cli",timeout_seconds=600)
        except Exception as exc:
            if source_id is not None and type(exc).__name__=="EdaClientError":
                result={**attempt,"status":"precondition_failed_no_project_created","retry_allowed":True,
                    "eda_invocation_started":False,"error_type":type(exc).__name__,"reason":str(exc)[:400]}
                self.write(result_path,result)
                return {key:item for key,item in result.items() if key!="session_id"}
            self.write(result_path,{**attempt,"status":"unknown","retry_allowed":False,
                "error_type":type(exc).__name__,"reason":str(exc)[:400]})
            raise DrawingError("Local EPRO2 import outcome is unknown. Preserve the destination and do not retry.") from exc
        value=transport.get("value") if isinstance(transport,dict) else None
        if isinstance(value,dict) and value.get("ok") is False and value.get("status")=="unsupported" and \
                "requires JLCEDA half-offline or offline mode" in str(value.get("reason","")):
            result={**attempt,"status":"precondition_failed_no_project_created","retry_allowed":True,
                "transport_status":transport.get("status"),"action_sha256":(transport.get("evidence") or {}).get("script_sha256"),
                "eda_result":value}
            self.write(result_path,result)
            return result
        if not isinstance(value,dict) or value.get("ok") is not True or value.get("status")!="local_project_imported":
            created=bool(isinstance(value,dict) and value.get("project_created") is True)
            result={**attempt,"status":"partial_or_failed","retry_allowed":False,
                "source_project_may_exist":created,"transport_status":transport.get("status") if isinstance(transport,dict) else None,
                "action_sha256":(transport.get("evidence") or {}).get("script_sha256") if isinstance(transport,dict) else None,
                "eda_result":value if isinstance(value,dict) else None}
            self.write(result_path,result)
            raise DrawingError("EDA did not confirm a complete local EPRJ3 project import; inspect the saved result and destination.")
        boards=value.get("boards")
        if (value.get("local_only") is not True or value.get("cloud_upload") is not False or
                value.get("source_sha256")!=source_hash or not isinstance(boards,list) or not boards or len(boards)>64 or
                any(not isinstance(board,dict) or not all(isinstance(board.get(key),str) and board[key]
                    for key in ("board_name","pcb_uuid","schematic_uuid")) for board in boards)):
            result={**attempt,"status":"partial_or_failed","retry_allowed":False,
                "source_project_may_exist":True,"eda_result":value,
                "reason":"Native import result did not confirm local-only provenance or complete Board identities."}
            self.write(result_path,result)
            raise DrawingError(result["reason"])
        returned_directory=value.get("project_directory")
        project_uuid=value.get("project_uuid")
        try:
            observed_directory=self.safe(Path(returned_directory)).resolve(strict=True)
        except (OSError,RuntimeError,TypeError,ValueError) as exc:
            self.write(result_path,{**attempt,"status":"partial_or_failed","retry_allowed":False,
                "source_project_may_exist":True,"eda_result":value})
            raise DrawingError("EDA imported a project but returned an invalid native destination path.") from exc
        if (observed_directory!=target.resolve() or not isinstance(project_uuid,str) or not project_uuid or
                not observed_directory.is_dir() or observed_directory.is_symlink() or
                getattr(observed_directory,"is_junction",lambda:False)()):
            self.write(result_path,{**attempt,"status":"partial_or_failed","retry_allowed":False,
                "source_project_may_exist":True,"eda_result":value})
            raise DrawingError("EDA local project identity or destination differs from the registered isolated target.")
        project_indexes=[]
        pending=[observed_directory]
        while pending:
            current=pending.pop()
            for item in current.iterdir():
                self.safe(item)
                if item.is_symlink() or getattr(item,"is_junction",lambda:False)():
                    raise DrawingError("Imported EPRJ3 project contains a linked file or directory.")
                if item.is_dir():pending.append(item)
                elif item.suffix.casefold()==".eprj3":project_indexes.append(item)
                if len(project_indexes)+len(pending)>5000:
                    raise DrawingError("Imported EPRJ3 project tree exceeds the local inspection limit.")
        if len(project_indexes)!=1 or project_indexes[0].stat().st_size<=0:
            result={**attempt,"status":"partial_or_failed","retry_allowed":False,
                "source_project_may_exist":True,"eda_result":value,
                "eprj3_index_count":len(project_indexes)}
            self.write(result_path,result)
            raise DrawingError("EDA did not write exactly one non-empty EPRJ3 project index to the isolated destination.")
        result={**attempt,"status":"local_project_imported","retry_allowed":False,
            "local_only":True,"cloud_upload":False,
            "transport_status":transport.get("status"),"project_uuid":project_uuid,
            "project_directory":observed_directory.relative_to(self.root).as_posix(),
            "eprj3_index":project_indexes[0].relative_to(self.root).as_posix(),
            "eprj3_index_bytes":project_indexes[0].stat().st_size,
            "board_count":len(boards),
            "action_sha256":(transport.get("evidence") or {}).get("script_sha256"),"eda_result":value}
        self.write(result_path,result)
        return {key:item for key,item in result.items() if key not in {"session_id","eda_result"}}

    def import_cloud_epro2(self,session_id,project_slug,project_friendly_name):
        if not isinstance(session_id,str) or not session_id:
            raise DrawingError("An explicit EDA CLI session is required for the authorized account import.")
        if (not isinstance(project_slug,str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{2,47}",project_slug) or
                not isinstance(project_friendly_name,str) or not 4<=len(project_friendly_name)<=80):
            raise DrawingError("Account import requires an exact bounded new-project name.")
        sessions=self.client.list_sessions().get("sessions",[])
        live=[item for item in sessions if item.get("session_id")==session_id and
              item.get("backend")=="cli" and item.get("status")=="alive"]
        if len(live)!=1:raise DrawingError("Account import requires one exact live native CLI session.")
        source=self.safe(self.root/"local"/"g0"/"source-project.epro2")
        if not source.is_file() or source.is_symlink() or getattr(source,"is_junction",lambda:False)():
            raise DrawingError("The isolated local/g0/source-project.epro2 archive is absent or linked.")
        source_hash=digest(source.read_bytes())
        references=self.safe(self.base/"references");references.mkdir(parents=True,exist_ok=True)
        for record_path in references.glob("*.json"):
            if record_path.name.endswith(".attempt.json") or record_path.name.endswith(".result.json"):continue
            record=self.load(record_path)
            if record.get("project_slug")==project_slug:
                if (record.get("workspace_kind")=="imported_reference_project" and
                        record.get("source_sha256")==source_hash and record.get("project_uuid")):
                    return {key:value for key,value in record.items() if key not in {"session_id","selected_test_board"}} | {
                        "selected_test_board":record.get("selected_test_board"),
                        "board_count":len(record.get("source_project_boards",[])),
                        "import_attempt_id":record.get("copy_id"),"cloud_upload":True}
                raise DrawingError("The requested project name is already registered to a different archive.")
        cloud_attempt=self.safe(references/f"{project_slug}.attempt.json")
        cloud_result=self.safe(references/f"{project_slug}.result.json")
        retry_attempts=sorted(references.glob(f"{project_slug}.retry-*.attempt.json"))
        if len(retry_attempts)>1 or (cloud_attempt.exists()!=cloud_result.exists()):
            raise DrawingError("The project name reached its bounded account-import retry limit or has an incomplete receipt.")
        recovery_evidence=None
        if cloud_attempt.exists():
            if retry_attempts:
                previous_attempt_path=retry_attempts[-1]
                previous_result_path=self.safe(references/previous_attempt_path.name.replace(".attempt.json",".result.json"))
                if not previous_result_path.is_file():
                    raise DrawingError("The previous bounded account retry has no result receipt; do not retry.")
            else:
                previous_attempt_path=cloud_attempt
                previous_result_path=cloud_result
            previous_attempt=self.load(previous_attempt_path);previous_result=self.load(previous_result_path)
            action_result=previous_result.get("eda_result")
            if (previous_attempt.get("project_slug")!=project_slug or previous_attempt.get("source_sha256")!=source_hash or
                    previous_result.get("status")!="partial_or_failed" or
                    not isinstance(action_result,dict) or action_result.get("status")!="outcome_unknown" or
                    action_result.get("source_project_may_exist") is not True or
                    action_result.get("project_uuid")):
                raise DrawingError("Prior account-import result is not eligible for lookup-gated recovery; do not replay it.")
            lookups=[]
            for lookup_index in range(2):
                lookup=self.client.invoke_script("inspect_project_by_slug",session_id,
                    {"project_slug":project_slug},backend="cli",timeout_seconds=60)
                lookup_value=lookup.get("value")
                if (not isinstance(lookup_value,dict) or lookup_value.get("ok") is not True or
                        lookup_value.get("absence_confirmed") is not True or lookup_value.get("exact_match_count")!=0):
                    raise DrawingError("Read-only account lookup could not exclude a project created by the prior attempt; do not retry.")
                lookups.append({"lookup_index":lookup_index,"absence_confirmed":True,"exact_match_count":0,
                    "action_sha256":(lookup.get("evidence") or {}).get("script_sha256")})
                if lookup_index==0:time.sleep(1)
            recovery_dir=self.safe(references/"import-recovery"/project_slug)
            recovery_dir.mkdir(parents=True,exist_ok=True)
            recovery_id=uuid.uuid4().hex
            recovery_evidence={"recovery_id":recovery_id,"project_slug":project_slug,
                "previous_attempt":previous_attempt_path.relative_to(self.root).as_posix(),
                "previous_result":previous_result_path.relative_to(self.root).as_posix(),
                "source_sha256":source_hash,"account_project_absence_lookups":lookups,
                "recovery_index":len(retry_attempts)+1,"maximum_recovery_retries":2,
                "status":"absence_confirmed_after_unknown_result"}
            self.write(self.safe(recovery_dir/f"{recovery_id}.json"),recovery_evidence)
        else:
            lookup=self.client.invoke_script("inspect_project_by_slug",session_id,
                {"project_slug":project_slug},backend="cli",timeout_seconds=60)
            lookup_value=lookup.get("value")
            if (not isinstance(lookup_value,dict) or lookup_value.get("ok") is not True or
                    lookup_value.get("absence_confirmed") is not True or lookup_value.get("exact_match_count")!=0):
                raise DrawingError("Personal-project absence was not confirmed; no account import was attempted.")
        blank=self.client.invoke_script("inspect_project",session_id,{},backend="cli",timeout_seconds=30)
        blank_value=blank.get("value")
        if not isinstance(blank_value,dict) or blank_value.get("status")!="unavailable" or \
                blank_value.get("reason")!="No current project is selected in EDA.":
            raise DrawingError("Authorized EPRO2 import requires one blank project session.")
        cid=uuid.uuid4().hex
        retry_index=len(retry_attempts)+1
        attempt_path=(self.safe(references/f"{project_slug}.retry-{retry_index:02d}-{cid}.attempt.json")
            if recovery_evidence else cloud_attempt)
        result_path=(self.safe(references/f"{project_slug}.retry-{retry_index:02d}-{cid}.result.json")
            if recovery_evidence else cloud_result)
        attempt={"copy_id":cid,"workspace_kind":"imported_reference_project","status":"started",
            "project_slug":project_slug,"project_friendly_name":project_friendly_name,
            "session_id":session_id,"source_path":source.relative_to(self.root).as_posix(),
            "source_sha256":source_hash,"file_type":"JLCEDA Pro","destination":"new_user_project",
            "cloud_upload_authorized_in_session":True,
            "slug_absence_action_sha256":(lookup.get("evidence") or {}).get("script_sha256") if not recovery_evidence else None,
            "recovery_evidence":recovery_evidence}
        self.write(attempt_path,attempt)
        try:
            transport=self.client.invoke_script("import_cloud_epro2",session_id,{
                "source_path":source.as_posix(),"expected_source_sha256":source_hash,
                "project_slug":project_slug,"project_friendly_name":project_friendly_name},
                backend="cli",timeout_seconds=600)
        except Exception as exc:
            self.write(result_path,{**attempt,"status":"unknown","retry_allowed":False,
                "error_type":type(exc).__name__,"reason":str(exc)[:400]})
            raise DrawingError("Authorized account import outcome is unknown; do not submit the archive again.") from exc
        value=transport.get("value") if isinstance(transport,dict) else None
        if not isinstance(value,dict) or value.get("ok") is not True or value.get("status")!="new_user_project_created":
            created=bool(isinstance(value,dict) and (value.get("project_created") is True or
                value.get("source_project_may_exist") is True or value.get("project_uuid")))
            result={**attempt,"status":"partial_or_failed","retry_allowed":False,
                "source_project_may_exist":created,"transport_status":transport.get("status") if isinstance(transport,dict) else None,
                "action_sha256":(transport.get("evidence") or {}).get("script_sha256") if isinstance(transport,dict) else None,
                "eda_result":value if isinstance(value,dict) else None}
            self.write(result_path,result)
            raise DrawingError("EDA did not confirm a complete authorized account import; preserve its attempt and result.")
        boards=value.get("boards");project_uuid=value.get("project_uuid")
        if (value.get("cloud_upload") is not True or value.get("source_sha256")!=source_hash or
                value.get("project_slug")!=project_slug or not isinstance(project_uuid,str) or not project_uuid or
                not isinstance(boards,list) or not boards or len(boards)>64 or
                any(not isinstance(board,dict) or not all(isinstance(board.get(key),str) and board[key]
                    for key in ("board_name","pcb_uuid","schematic_uuid")) or
                    type(board.get("schematic_page_count")) is not int or board["schematic_page_count"]<1
                    for board in boards)):
            result={**attempt,"status":"partial_or_failed","retry_allowed":False,
                "source_project_may_exist":True,"eda_result":value,
                "reason":"Import result lacks exact project identity, authorized destination provenance, or complete Board associations."}
            self.write(result_path,result)
            raise DrawingError(result["reason"])
        ordered=sorted(boards,key=lambda board:(board["schematic_page_count"],board["board_name"]))
        source_board=ordered[0]
        record={"copy_id":cid,"workspace_kind":"imported_reference_project","status":"reference_project_imported",
            "project_slug":project_slug,"session_id":session_id,"project_uuid":project_uuid,
            "source_path":source.relative_to(self.root).as_posix(),"source_sha256":source_hash,
            "file_type":"JLCEDA Pro","source_board_name":source_board["board_name"],
            "source_pcb_uuid":source_board["pcb_uuid"],"source_schematic_uuid":source_board["schematic_uuid"],
            "pcb_uuid":None,"schematic_uuid":source_board["schematic_uuid"],
            "project_friendly_name":value.get("friendly_name") or project_friendly_name,
            "destination":"new_user_project","cloud_upload":True,"source_files_are_public":False,
            "layout_ready_for_placement":False,
            "source_board_selection_basis":"minimum associated schematic page count, then Board name",
            "source_project_boards":boards,"selected_test_board":source_board}
        self.write(self.safe(references/f"{cid}.json"),record)
        result={**attempt,"status":"new_user_project_imported","retry_allowed":False,
            "project_uuid":project_uuid,"selected_board":source_board,"board_count":len(boards),
            "source_sha256":source_hash,"action_sha256":(transport.get("evidence") or {}).get("script_sha256"),
            "registry_path":f"local/drawing/references/{cid}.json"}
        self.write(result_path,result)
        return {key:item for key,item in record.items() if key!="session_id"} | {
            "project_uuid":project_uuid,"board_count":len(boards),"import_attempt_id":cid}

    def _register_derived_test_board(self,copy_id,project_uuid,board_name,pcb_uuid,schematic_uuid,**provenance):
        cid=identity(copy_id);record=self._copy_record(cid)
        if (record.get("workspace_kind")!="gui_test_copy" or record.get("project_uuid")!=project_uuid or
                pcb_uuid in {record.get("source_pcb_uuid"),record.get("pcb_uuid")} or
                schematic_uuid in {record.get("source_schematic_uuid"),record.get("schematic_uuid")} or
                not all(isinstance(value,str) and value for value in (board_name,pcb_uuid,schematic_uuid))):
            raise DrawingError("Derived Board/PCB/SCH identities are not distinct from the registered test-copy source.")
        path=self.safe(self.base/"board-creations"/f"{cid}.cleanup-documents.json")
        registry=self.load(path) if path.is_file() else {"copy_id":cid,"project_uuid":project_uuid,"documents":[]}
        documents=registry.get("documents")
        if registry.get("copy_id")!=cid or registry.get("project_uuid")!=project_uuid or not isinstance(documents,list):
            raise DrawingError("Test-document cleanup registry is malformed.")
        existing=[item for item in documents if isinstance(item,dict) and
                  (item.get("pcb_uuid")==pcb_uuid or item.get("schematic_uuid")==schematic_uuid)]
        if existing:
            if len(existing)!=1 or any(item.get("board_name")!=board_name or item.get("pcb_uuid")!=pcb_uuid or
                                        item.get("schematic_uuid")!=schematic_uuid for item in existing):
                raise DrawingError("Derived test-document UUID conflicts with the cleanup registry.")
            existing[0].update(provenance)
        else:
            documents.append({"board_name":board_name,"pcb_uuid":pcb_uuid,"schematic_uuid":schematic_uuid,**provenance})
        self.rewrite(path,registry) if path.is_file() else self.write(path,registry)
        return path

    def _verify_component_library_bindings(self,record,creation_id,pcb_uuid,pairs,source_netlist_sha256):
        if (not isinstance(pairs,list) or not pairs or len(pairs)>128 or
                not re.fullmatch(r"[0-9a-f]{64}",source_netlist_sha256 or "")):
            raise DrawingError("Exact source Device/Footprint pair inventory is incomplete.")
        pair_map={}
        for pair in pairs:
            if (not isinstance(pair,dict) or set(pair)!={"device_uuid","footprint_uuid"} or
                    not re.fullmatch(r"[0-9a-f]{8,64}",pair.get("device_uuid", ""),re.IGNORECASE) or
                    not re.fullmatch(r"[0-9a-f]{8,64}",pair.get("footprint_uuid", ""),re.IGNORECASE)):
                raise DrawingError("Source Device/Footprint pair contains an invalid UUID.")
            key=(pair["device_uuid"],pair["footprint_uuid"])
            pair_map[key]={"device_uuid":key[0],"footprint_uuid":key[1]}
        ordered=[pair_map[key] for key in sorted(pair_map)]
        root=self.safe(self.base/"board-creations");results=[]
        library_root=self.safe(self.root/"local"/"eda-snapshots"/"g0-device-libraries")
        if not library_root.exists():library_root.mkdir(parents=True,exist_ok=True)
        if library_root.is_symlink() or not library_root.resolve().is_relative_to((self.root/"local"/"eda-snapshots").resolve()):
            raise DrawingError("Device package snapshot directory must stay below ignored local/eda-snapshots.")
        library_directory=self.safe(library_root/record["copy_id"]/creation_id)
        if library_directory.exists():
            if library_directory.is_symlink() or getattr(library_directory,"is_junction",lambda:False)() or not library_directory.is_dir():
                raise DrawingError("Existing Device library evidence path is not a plain registered directory.")
        else:library_directory.mkdir(parents=True,exist_ok=False)
        package_receipts=[]
        for batch_index,start in enumerate(range(0,len(ordered),4)):
            batch=ordered[start:start+4]
            attempt_id=f"{creation_id}.library-{batch_index+1:02d}"
            attempt_path=self.safe(root/f"{attempt_id}.attempt.json")
            result_path=self.safe(root/f"{attempt_id}.result.json")
            artifact_directory=self.safe(library_directory/f"batch-{batch_index+1:02d}")
            package_attempt_id=f"{creation_id}.device-package-{batch_index+1:02d}"
            package_attempt_path=self.safe(root/f"{package_attempt_id}.attempt.json")
            package_result_path=self.safe(root/f"{package_attempt_id}.result.json")
            existing=[path.exists() for path in (attempt_path,result_path,package_attempt_path,package_result_path)]
            if any(existing):
                if not all(existing):
                    raise DrawingError("An earlier Device-library batch is incomplete; do not replay its unknown actions.")
                prior_binding=self.load(result_path);prior_package=self.load(package_result_path)
                requested={(item["device_uuid"],item["footprint_uuid"]) for item in batch}
                prior_pairs=prior_binding.get("resolved_pairs")
                returned={(item.get("device_uuid"),item.get("footprint_uuid")) for item in prior_pairs or [] if isinstance(item,dict)}
                if (prior_binding.get("status")!="observed" or prior_binding.get("copy_id")!=record["copy_id"] or
                        prior_binding.get("creation_id")!=creation_id or prior_binding.get("project_uuid")!=record["project_uuid"] or
                        prior_binding.get("pcb_uuid")!=pcb_uuid or prior_binding.get("source_netlist_sha256")!=source_netlist_sha256 or
                        not isinstance(prior_pairs,list) or returned!=requested or
                        any(item.get("device_found") is not True or item.get("footprint_found") is not True for item in prior_pairs) or
                        prior_package.get("status")!="observed" or prior_package.get("copy_id")!=record["copy_id"] or
                        prior_package.get("creation_id")!=creation_id or prior_package.get("project_uuid")!=record["project_uuid"] or
                        prior_package.get("pcb_uuid")!=pcb_uuid or
                        prior_package.get("device_uuids")!=[item["device_uuid"] for item in batch] or
                        prior_package.get("artifact_directory")!=artifact_directory.relative_to(self.root).as_posix()):
                    raise DrawingError("Existing Device-library batch receipt does not match the exact source identities.")
                package_rows=prior_package.get("artifacts")
                if not isinstance(package_rows,dict) or set(package_rows)!=set(item["device_uuid"] for item in batch):
                    raise DrawingError("Existing Device-package receipt omits one or more exact Device UUIDs.")
                observed_packages={}
                for device_uuid,package in package_rows.items():
                    if not isinstance(package,dict):raise DrawingError("Existing Device-package receipt is malformed.")
                    package_path=self.safe(Path(package.get("artifact_path","")))
                    if (not package_path.is_file() or package_path.is_symlink() or
                            not package_path.resolve().is_relative_to(artifact_directory.resolve()) or
                            type(package.get("bytes")) is not int or package_path.stat().st_size!=package.get("bytes") or
                            digest(package_path.read_bytes())!=package.get("sha256")):
                        raise DrawingError("Previously captured Device-library package failed its local hash/path check.")
                    package_audit=self._audit_device_library_package(package_path)
                    if package_audit!=package.get("package_audit"):
                        raise DrawingError("Previously captured Device-library package audit no longer matches its receipt.")
                    observed_packages[device_uuid]={**package,"package_audit":package_audit}
                package_receipts.append(prior_package)
                results.extend({**row,"device_library_package":observed_packages.get(row["device_uuid"])} for row in prior_pairs)
                continue
            attempt={"creation_id":creation_id,"copy_id":record["copy_id"],"project_uuid":record["project_uuid"],
                "session_id":record["session_id"],"pcb_uuid":pcb_uuid,"source_netlist_sha256":source_netlist_sha256,
                "batch_index":batch_index,"device_footprint_pairs":batch,"status":"started"}
            self.write(attempt_path,attempt)
            try:
                response=self.client.invoke_script("verify_component_library_bindings",record["session_id"],{
                    "expected_project_uuid":record["project_uuid"],"expected_document_uuid":pcb_uuid,
                    "pcb_uuid":pcb_uuid,"pairs":batch},backend="cli",timeout_seconds=45)
            except Exception as exc:
                self.write(result_path,{**attempt,"status":"unknown","error_type":type(exc).__name__,"reason":str(exc)[:400]})
                raise DrawingError("Device/Footprint lookup outcome is unknown. Do not repeat this batch.") from exc
            value=response.get("value")
            if (not isinstance(value,dict) or value.get("ok") is not True or
                    response.get("status")!="observed" or response.get("business_status")!="observed"):
                self.write(result_path,{**attempt,"status":"failed","response":response})
                raise DrawingError("EDA did not confirm the exact Device/Footprint library batch.")
            resolved=value.get("resolved_pairs")
            requested={(item["device_uuid"],item["footprint_uuid"]) for item in batch}
            returned={(item.get("device_uuid"),item.get("footprint_uuid")) for item in resolved or [] if isinstance(item,dict)}
            if (not isinstance(resolved,list) or len(resolved)!=len(batch) or returned!=requested or
                    any(item.get("device_found") is not True or item.get("footprint_found") is not True for item in resolved)):
                self.write(result_path,{**attempt,"status":"library_binding_failed","response":value})
                raise DrawingError("At least one exact schematic Device/Footprint UUID did not resolve in the EDA libraries.")
            artifact_directory.mkdir(parents=True,exist_ok=False)
            package_attempt={"creation_id":creation_id,"copy_id":record["copy_id"],"project_uuid":record["project_uuid"],
                "session_id":record["session_id"],"pcb_uuid":pcb_uuid,"batch_index":batch_index,
                "source_netlist_sha256":source_netlist_sha256,
                "device_uuids":[item["device_uuid"] for item in batch],"file_type":"elibz2",
                "artifact_directory":artifact_directory.relative_to(self.root).as_posix(),"status":"started"}
            self.write(package_attempt_path,package_attempt)
            try:
                package_response=self.client.invoke_script("capture_device_library_sources",record["session_id"],{
                    "expected_project_uuid":record["project_uuid"],"expected_document_uuid":pcb_uuid,
                    "pcb_uuid":pcb_uuid,"artifact_directory":artifact_directory.as_posix(),
                    "device_uuids":[item["device_uuid"] for item in batch]},backend="cli",timeout_seconds=45)
            except Exception as exc:
                self.write(package_result_path,{**package_attempt,"status":"unknown","error_type":type(exc).__name__,"reason":str(exc)[:400]})
                raise DrawingError("Device-library package export outcome is unknown; do not replay this batch.") from exc
            package_value=package_response.get("value")
            artifacts=package_value.get("artifacts") if isinstance(package_value,dict) else None
            if (not isinstance(package_value,dict) or package_value.get("ok") is not True or
                    package_value.get("project_uuid")!=record["project_uuid"] or package_value.get("pcb_uuid")!=pcb_uuid or
                    package_response.get("status")!="observed" or package_response.get("business_status")!="observed" or
                    not isinstance(artifacts,list)):
                self.write(package_result_path,{**package_attempt,"status":"failed","response":package_response})
                raise DrawingError("EDA did not confirm the exact Device-library package export.")
            expected_devices={item["device_uuid"] for item in batch};observed_packages={}
            for artifact in artifacts:
                if (not isinstance(artifact,dict) or artifact.get("library_type")!="DEVICE" or
                        artifact.get("file_type")!="elibz2" or artifact.get("device_uuid") not in expected_devices or
                        artifact.get("device_uuid") in observed_packages):
                    raise DrawingError("EDA Device-library export returned an unexpected artifact identity.")
                target_path=self._materialize_device_library_package(artifact,artifact_directory)
                package_audit=self._audit_device_library_package(target_path)
                observed_packages[artifact["device_uuid"]]={"device_library_uuid":artifact.get("device_library_uuid"),
                    "device_name":artifact.get("device_name"),"file_type":"elibz2","bytes":artifact["bytes"],
                    "sha256":artifact["sha256"],"artifact_path":target_path.relative_to(self.root).as_posix(),
                    "package_audit":package_audit}
            if set(observed_packages)!=expected_devices:
                self.write(package_result_path,{**package_attempt,"status":"incomplete",
                    "returned_device_uuids":sorted(observed_packages)})
                raise DrawingError("Device-library package export did not return every requested exact Device UUID.")
            package_receipt={**package_attempt,"status":"observed",
                "action_sha256":(package_response.get("evidence") or {}).get("script_sha256"),
                "artifacts":observed_packages}
            self.write(package_result_path,package_receipt)
            package_receipts.append(package_receipt)
            saved={**attempt,"status":"observed","editor_version":value.get("editor_version"),
                "action_sha256":response.get("evidence",{}).get("script_sha256"),"resolved_pairs":resolved}
            self.write(result_path,saved)
            results.extend({**row,"device_library_package":observed_packages.get(row["device_uuid"])} for row in resolved)
        unique_pairs={(item["device_uuid"],item["footprint_uuid"]) for item in ordered}
        if len(results)!=len(unique_pairs):raise DrawingError("Device/Footprint batch result inventory is incomplete.")
        return {"status":"pass","pair_count":len(results),
            "device_found_count":sum(item.get("device_found") is True for item in results),
            "footprint_found_count":sum(item.get("footprint_found") is True for item in results),
            "device_primary_footprint_match_count":sum(item.get("requested_footprint_is_device_bound") is True for item in results),
            "schematic_selected_footprint_override_count":sum(item.get("requested_footprint_is_device_bound") is False for item in results),
            "pairs":results,
            "device_library_mapping_audit_status":"unknown_package_mapping_schema_requires_decoder",
            "device_library_package_batch_count":len(package_receipts),
            "device_library_packages":[{"device_uuid":artifact.get("device_uuid"),**artifact["device_library_package"]}
                for artifact in results]}

    def _verify_embedded_eprj3_bindings(self,record,source_netlist,validation):
        """Cross-check exact embedded Device/Footprint documents in the bound EPRJ3.

        This fallback preserves the separate, unresolved status of Pro's Device
        library resolver. It verifies the hash-pinned project content and native
        component/pad declarations, not the Pro library API.
        """
        if record.get("workspace_kind")!="native_copy":
            raise DrawingError("Embedded EPRJ3 binding verification requires one registered native copy.")
        expected_path=Path(record.get("original_path",""))
        variants={}
        for directory_name,receipt_relative in RP2040_PHYSICAL_34_BINDING_PROJECT_VARIANTS:
            project_dir=self.safe(self.root/"local"/"board-challenges"/"native-projects"/
                "rp2040-schematic-only-eprj3-20261203"/directory_name)
            index_candidates=list(project_dir.glob("*.eprj3")) if project_dir.is_dir() else []
            if len(index_candidates)!=1:
                continue
            index_path=index_candidates[0]
            if index_path.resolve()!=self.safe(self.root/expected_path).resolve():
                continue
            receipt_path=self.safe(self.root/receipt_relative)
            if not receipt_path.is_file() or receipt_path.is_symlink():
                raise DrawingError("The selected bound EPRJ3 receipt is absent or linked.")
            receipt=self.load(receipt_path)
            if receipt.get("output_project")!=str(project_dir.resolve()):
                raise DrawingError("The bound EPRJ3 receipt points to a different project directory.")
            expected_files={item.get("path"):item.get("sha256") for item in receipt.get("output_files",[])
                if isinstance(item,dict)}
            if len(expected_files)!=len(receipt.get("output_files",[])) or not expected_files:
                raise DrawingError("The bound EPRJ3 receipt has an incomplete file manifest.")
            observed_files={}
            for relative,digest_value in expected_files.items():
                file_path=self.safe(project_dir/relative)
                if (not file_path.is_file() or file_path.is_symlink() or
                        not file_path.resolve().is_relative_to(project_dir.resolve()) or
                        digest(file_path.read_bytes())!=digest_value):
                    raise DrawingError("A bound EPRJ3 file differs from its immutable binding receipt.")
                observed_files[relative]=digest_value
            copied_hashes=record.get("original_hashes")
            if not isinstance(copied_hashes,dict):
                raise DrawingError("The native EPRJ3 copy has no captured source file hashes.")
            for relative,digest_value in observed_files.items():
                if copied_hashes.get(relative)!=digest_value:
                    raise DrawingError("The registered EPRJ3 copy differs from the selected bound input receipt.")
            if (receipt.get("status")!="schematic_footprint_bindings_created" or
                    receipt.get("source_schematic_component_count")!=37 or
                    receipt.get("expected_physical_board_component_count")!=34 or
                    receipt.get("bound_component_count")!=34 or
                    receipt.get("bound_device_document_count")!=19 or
                    receipt.get("embedded_footprint_document_count")!=19 or
                    receipt.get("nonphysical_symbols_excluded_from_pcb")!=["PCB1","SBREV1","VARIANT1"]):
                raise DrawingError("The selected bound project receipt does not match the reviewed RP2040 34-component variant.")
            variants[directory_name]=(project_dir,receipt,receipt_path,observed_files)
        if len(variants)!=1:
            raise DrawingError("The EPRJ3 source path does not identify exactly one registered bound RP2040 variant.")
        directory_name,(project_dir,receipt,receipt_path,observed_files)=next(iter(variants.items()))
        project_index=next(project_dir.glob("*.eprj3"))
        schematic_paths=list(project_dir.rglob("*.esch2"))
        if len(schematic_paths)!=1:
            raise DrawingError("The bound EPRJ3 input does not contain exactly one schematic document.")

        root=str(self.root)
        if root not in sys.path:
            sys.path.insert(0,root)
        tools_path=str(self.root/"tools")
        if tools_path not in sys.path:
            sys.path.insert(0,tools_path)
        try:
            from eprj3_schematic_bindings import _component_rows, _first_meta, _parse_document_groups
        except Exception as exc:
            raise DrawingError("The bounded EPRJ3 structural reader could not be loaded.") from exc
        source_groups=_parse_document_groups(schematic_paths[0])
        embedded_device_groups={group["uuid"]:group for group in source_groups if group["doc_type"]=="DEVICE"}
        embedded_symbol_groups={group["uuid"]:group for group in source_groups if group["doc_type"]=="SYMBOL"}
        embedded_footprint_groups={group["uuid"]:group for group in source_groups if group["doc_type"]=="FOOTPRINT"}
        target_project_root=self.safe(Path(record["path"]).parent)
        target_index_path=self.safe(Path(record["path"]))
        target_index=self.load(target_index_path)
        profile=target_index.get("profile",{})
        target_schematics=profile.get("schematics",{}) if isinstance(profile,dict) else {}
        target_sheets=profile.get("sheets",{}) if isinstance(profile,dict) else {}
        target_boards=profile.get("boards",{}) if isinstance(profile,dict) else {}
        target_pcbs=profile.get("pcbs",{}) if isinstance(profile,dict) else {}
        target_pcb=target_pcbs.get(validation.get("pcb_uuid")) if isinstance(target_pcbs,dict) else None
        target_board_id=target_pcb.get("board") if isinstance(target_pcb,dict) else None
        target_board=target_boards.get(target_board_id) if isinstance(target_boards,dict) else None
        schematic_candidates=[(key,item) for key,item in target_schematics.items()
            if isinstance(item,dict) and item.get("board")==target_board_id]
        target_schematic_id,target_schematic=schematic_candidates[0] if len(schematic_candidates)==1 else (None,None)
        target_page_ids=[item.get("uuid") for item in target_sheets.values()
            if isinstance(item,dict) and item.get("schematic_uuid")==target_schematic_id]
        if (not isinstance(target_schematic,dict) or len(schematic_candidates)!=1 or
                target_schematic_id!=validation.get("schematic_uuid") or
                target_schematic.get("name")!=validation.get("layout_board_name") or
                not isinstance(target_board,dict) or target_board.get("title")!=validation.get("layout_board_name") or
                not isinstance(target_pcb,dict) or target_pcb.get("uuid")!=validation.get("pcb_uuid") or
                len(target_page_ids)!=1):
            raise DrawingError("Saved EPRJ3 index does not bind the exact verified Board/PCB/SCH identity tuple.")
        target_page_uuid=target_page_ids[0]
        target_schematic_paths=list(target_project_root.rglob("*.esch2"))
        if len(target_schematic_paths)!=2:
            raise DrawingError("The native copy does not contain exactly one source SCH and one derived SCH.")
        target_page_groups=[]
        target_document_groups=None
        target_document_path=None
        for path in target_schematic_paths:
            parsed=_parse_document_groups(path)
            pages=[group for group in parsed if group["doc_type"]=="SCH_PAGE" and group["uuid"]==target_page_uuid]
            if pages:
                if len(pages)!=1 or target_document_groups is not None:
                    raise DrawingError("Saved native EPRJ3 target page is duplicated or ambiguous.")
                target_page_groups=pages
                target_document_groups=parsed
                target_document_path=path
        if len(target_page_groups)!=1 or target_document_groups is None or target_document_path is None:
            raise DrawingError("Saved native EPRJ3 copy does not contain its exact target schematic page.")
        saved_device_groups={group["uuid"]:group for group in target_document_groups if group["doc_type"]=="DEVICE"}
        saved_symbol_groups={group["uuid"]:group for group in target_document_groups if group["doc_type"]=="SYMBOL"}
        saved_footprint_groups={group["uuid"]:group for group in target_document_groups if group["doc_type"]=="FOOTPRINT"}
        source_page=next((group for group in source_groups if group["doc_type"]=="SCH_PAGE"),None)
        target_page=target_page_groups[0]
        source_components=_component_rows(source_page) if source_page else []
        source_by_ref={item["reference"]:item for item in source_components}
        target_components=_component_rows(target_page)
        target_by_ref={item["reference"]:item for item in target_components}
        source_devices={group["uuid"]:group for group in source_groups if group["doc_type"]=="DEVICE"}
        source_footprints={group["uuid"]:group for group in source_groups if group["doc_type"]=="FOOTPRINT"}
        footprint_groups=source_footprints
        if (len(source_by_ref)!=37 or len(target_by_ref)!=37 or len(source_devices)!=40 or
                len(source_footprints)!=19 or not isinstance(source_netlist,dict) or
                not isinstance(validation,dict) or validation.get("comparison_status")!="pass"):
            raise DrawingError("The bound EPRJ3 or live native declarations have an incomplete exact inventory.")

        excluded={"PCB1","SBREV1","VARIANT1"}
        expected_board={reference for reference,row in source_by_ref.items()
            if isinstance(row.get("attrs",{}).get("Footprint"),str) and
               row.get("attrs",{}).get("Footprint") and reference not in excluded}
        if len(expected_board)!=34:
            raise DrawingError("The bound EPRJ3 does not resolve to exactly 34 physical source instances.")
        counts=validation.get("counts",{})
        if (counts.get("expected_components")!=34 or counts.get("native_pcb_components")!=34 or
                counts.get("live_pcb_components")!=34 or counts.get("live_physical_pads")!=219 or
                counts.get("schematic_pin_entries")!=202 or counts.get("explicit_no_connect_pins")!=1 or
                counts.get("excluded_schematic_components")!=3):
            raise DrawingError("The passing native comparison has an unexpected component, Pin, Pad, NC, or exclusion inventory.")
        native_by_reference={}
        for component in source_netlist.get("components",{}).values():
            props=component.get("props",{}) if isinstance(component,dict) else {}
            reference=props.get("Designator")
            if isinstance(reference,str) and reference:
                if reference in native_by_reference:
                    raise DrawingError("The pre-import native SCH netlist contains duplicate designators.")
                native_by_reference[reference]=component

        seen_pairs={}
        instance_rows=[]
        for reference in sorted(expected_board):
            source_component=source_by_ref[reference]
            target_component=target_by_ref.get(reference)
            if not isinstance(target_component,dict):
                raise DrawingError(f"Saved native target schematic is missing {reference}.")
            clone_uuid=source_component.get("attrs",{}).get("Device")
            original_footprint_uuid=source_component.get("attrs",{}).get("Footprint")
            try:
                device_name=json.loads(source_component.get("body",{}).get("attrs",{}).get("DeviceName",""))
                footprint_name=json.loads(source_component.get("body",{}).get("attrs",{}).get("FootprintName",""))
            except (json.JSONDecodeError,TypeError) as exc:
                raise DrawingError(f"Bound EPRJ3 component identity metadata is malformed for {reference}.") from exc
            if (not isinstance(clone_uuid,str) or not isinstance(original_footprint_uuid,str) or
                    device_name.get("uuid")!=clone_uuid or footprint_name.get("uuid")!=original_footprint_uuid or
                    target_component.get("attrs",{}).get("Device")!=clone_uuid or
                    target_component.get("attrs",{}).get("Footprint")!=original_footprint_uuid):
                raise DrawingError(f"Saved native target Device/Footprint component identity differs for {reference}.")
            try:
                saved_device_name=json.loads(target_component.get("body",{}).get("attrs",{}).get("DeviceName",""))
                saved_footprint_name=json.loads(target_component.get("body",{}).get("attrs",{}).get("FootprintName",""))
            except (json.JSONDecodeError,TypeError) as exc:
                raise DrawingError(f"Saved native target library identity metadata is malformed for {reference}.") from exc
            if saved_device_name.get("uuid")!=clone_uuid or saved_footprint_name.get("uuid")!=original_footprint_uuid:
                raise DrawingError(f"Saved native target DeviceName/FootprintName differs for {reference}.")
            expected_clone=clone_uuid
            if expected_clone not in embedded_device_groups or expected_clone not in saved_device_groups:
                raise DrawingError("The bound EPRJ3 is missing the deterministic per-instance Device clone.")
            target_device=embedded_device_groups[expected_clone]
            target_meta=_first_meta(target_device)
            target_attrs=target_meta.get("attributes",{})
            target_footprint_uuid=target_attrs.get("Footprint") if isinstance(target_attrs,dict) else None
            target_symbol_uuid=target_attrs.get("Symbol") if isinstance(target_attrs,dict) else None
            saved_meta=_first_meta(saved_device_groups[expected_clone])
            saved_attrs=saved_meta.get("attributes",{})
            source_device_candidates=[group for group in source_devices.values()
                if hashlib.sha256(f"eprj3-sch-footprint-binding-v1:{group['uuid']}:{original_footprint_uuid}".encode("utf-8")).hexdigest()[:16]==expected_clone]
            if len(source_device_candidates)!=1:
                raise DrawingError("The deterministic Device clone does not map to one exact source Device UUID.")
            original_device_uuid=source_device_candidates[0]["uuid"]
            source_device_meta=_first_meta(source_device_candidates[0]) if len(source_device_candidates)==1 else None
            source_attrs=source_device_meta.get("attributes",{}) if isinstance(source_device_meta,dict) else {}
            source_symbol_uuid=source_attrs.get("Symbol") if isinstance(source_attrs,dict) else None
            if target_footprint_uuid!=original_footprint_uuid or target_symbol_uuid!=source_symbol_uuid:
                raise DrawingError("An embedded Device clone does not carry the exact source Symbol/Footprint pair.")
            if (len(source_device_candidates)!=1 or saved_attrs.get("Footprint")!=original_footprint_uuid or
                    saved_attrs.get("Symbol")!=source_symbol_uuid or source_symbol_uuid not in saved_symbol_groups or
                    source_symbol_uuid not in embedded_symbol_groups or original_footprint_uuid not in footprint_groups or
                    original_footprint_uuid not in embedded_footprint_groups or
                    original_footprint_uuid not in saved_footprint_groups):
                raise DrawingError("The bound EPRJ3 is missing the exact referenced Footprint document.")
            native_sch=native_by_reference.get(reference)
            if not isinstance(native_sch,dict):
                raise DrawingError(f"Native SCH netlist is missing {reference}.")
            native_props=native_sch.get("props",{})
            if (native_props.get("Device"),native_props.get("Footprint"))!=(expected_clone,original_footprint_uuid):
                raise DrawingError(f"Native SCH Device/Footprint pair differs from the exact embedded clone for {reference}.")
            seen_pairs[expected_clone]=seen_pairs.get(expected_clone,0)+1
            instance_rows.append({"designator":reference,"source_device_uuid":original_device_uuid,
                "resolved_device_uuid":expected_clone,"symbol_uuid":source_symbol_uuid,
                "footprint_uuid":original_footprint_uuid,"device_document_sha256":None})
        if len(seen_pairs)!=19 or any(count<1 for count in seen_pairs.values()):
            raise DrawingError("The bound EPRJ3 does not provide the exact 19 distinct source Device/Footprint clones.")
        expected_pairs={(row["resolved_device_uuid"],row["footprint_uuid"]) for row in instance_rows}
        validation_pairs={(item.get("device_uuid"),item.get("footprint_uuid"))
            for item in validation.get("device_footprint_pairs",[]) if isinstance(item,dict)}
        if len(validation_pairs)!=19 or validation_pairs!=expected_pairs:
            raise DrawingError("Native SCH/PCB/live component declarations differ from the 19 embedded Device/Footprint pairs.")
        schematic_comparison=validation.get("schematic_to_live_pcb",{})
        native_comparison=validation.get("native_pcb_to_live_physical_padnet",{})
        if (any(schematic_comparison.get(key) for key in
                ("missing_components","extra_components","missing_pads","net_mismatches","unexplained_nc",
                 "unexplained_extra_pads","footprint_binding_anomalies","native_netlist_physical_pad_mismatches","diagnostics")) or
                any(native_comparison.get(key) for key in
                ("missing_components","extra_components","pad_net_mismatches","wrong_device_footprint","diagnostics"))):
            raise DrawingError("The native SCH/PCB/live declaration comparators contain a nonzero mismatch.")
        return {"status":"embedded_structure_and_native_instances_pass",
            "api_device_resolver_status":"unresolved",
            "api_device_found_count":0,"api_device_requested_count":len(seen_pairs),
            "footprint_document_inventory_status":"hash_verified",
            "project_variant":directory_name,
            "project_index_sha256":hashlib.sha256(project_index.read_bytes()).hexdigest(),
            "input_schematic_sha256":observed_files.get("sch/RPI-RP2040-MINIMAL_R3-S1/RPI-RP2040-MINIMAL_R3-S1.esch2"),
            "saved_schematic_path":target_document_path.relative_to(self.root).as_posix(),
            "saved_schematic_sha256":digest(target_document_path.read_bytes()),
            "saved_schematic_files_checked":len(target_schematic_paths),
            "source_components":len(source_by_ref),"physical_components":len(expected_board),
            "device_footprint_clone_count":len(seen_pairs),"footprint_document_count":len(footprint_groups),
            "instances":instance_rows,
            "limitations":["Pro lib_Device.get returned no Device objects for these imported UUIDs.",
                "Embedded EPRJ3 Device/Footprint associations and same-number native declared-pad/net identities were checked.",
                "Generic non-numbered Pin-to-Pad library mapping, copper geometry connectivity, DRC, DFM, and electrical performance remain outside this evidence."]}

    def _recheck_rp2040_device_library_resolution(self,record,creation_id,pcb_uuid,pairs,source_netlist_sha256):
        """Persist one exact read-only API resolution snapshot for embedded fallback."""
        if (not isinstance(pairs,list) or len(pairs)!=19 or
                not re.fullmatch(r"[0-9a-f]{64}",source_netlist_sha256 or "")):
            raise DrawingError("RP2040 Device API fallback requires the complete exact 19-pair source inventory.")
        path=self.safe(self.base/"board-creations"/f"{creation_id}.embedded-library-api.json")
        expected={(row.get("device_uuid"),row.get("footprint_uuid")) for row in pairs if isinstance(row,dict)}
        if len(expected)!=19:
            raise DrawingError("RP2040 Device API fallback contains duplicate or malformed exact pairs.")
        if path.exists():
            receipt=self.load(path)
            value=receipt.get("result")
            if (receipt.get("status")!="observed" or receipt.get("copy_id")!=record.get("copy_id") or
                    receipt.get("creation_id")!=creation_id or receipt.get("project_uuid")!=record.get("project_uuid") or
                    receipt.get("pcb_uuid")!=pcb_uuid or receipt.get("source_netlist_sha256")!=source_netlist_sha256 or
                    not isinstance(value,dict) or value.get("ok") is not True):
                raise DrawingError("Existing exact RP2040 Device API resolution receipt does not match this import.")
        else:
            observation_path=None
            observed=None
            observed_value=None
            observed_rows=None
            use_saved_observation=False
            for candidate_path in (
                self.root/"local"/"eda-runtime"/"rp2040-v2-library-resolution.json",
                self.root/"local"/"eda-runtime"/"rp2040-v2-library-resolution-reopen.json",
            ):
                candidate=self.safe(candidate_path)
                if not candidate.is_file() or candidate.is_symlink():
                    continue
                candidate_result=json.loads(candidate.read_text(encoding="utf-8"))
                candidate_value=candidate_result.get("value") if isinstance(candidate_result,dict) else None
                candidate_evidence=candidate_result.get("evidence",{}) if isinstance(candidate_result,dict) else {}
                candidate_rows=candidate_value.get("resolved_pairs") if isinstance(candidate_value,dict) else None
                candidate_pairs={(row.get("device_uuid"),row.get("footprint_uuid"))
                    for row in candidate_rows or [] if isinstance(row,dict)}
                if (isinstance(candidate_result,dict) and candidate_result.get("status")=="observed" and
                        candidate_result.get("business_status")=="observed" and
                        candidate_evidence.get("operation")=="verify_component_library_bindings" and
                        candidate_evidence.get("session_id")==record.get("session_id") and
                        isinstance(candidate_value,dict) and
                        candidate_value.get("project_uuid")==record.get("project_uuid") and
                        candidate_value.get("pcb_uuid")==pcb_uuid and isinstance(candidate_rows,list) and
                        len(candidate_rows)==19 and candidate_pairs==expected):
                    observation_path=candidate
                    observed=candidate_result
                    observed_value=candidate_value
                    observed_rows=candidate_rows
                    use_saved_observation=True
                    break
            if use_saved_observation:
                value=observed_value
                response=observed
                observation_sha256=digest(observation_path.read_bytes())
                observation_path=observation_path.relative_to(self.root).as_posix()
            else:
                response=self.client.invoke_script("verify_component_library_bindings",record["session_id"],{
                    "expected_project_uuid":record["project_uuid"],"expected_document_uuid":pcb_uuid,
                    "pcb_uuid":pcb_uuid,"pairs":pairs},backend="cli",timeout_seconds=120)
                value=response.get("value") if isinstance(response,dict) else None
                observation_path=None
                observation_sha256=None
            resolved=value.get("resolved_pairs") if isinstance(value,dict) else None
            returned={(row.get("device_uuid"),row.get("footprint_uuid"))
                for row in resolved or [] if isinstance(row,dict)}
            if (not isinstance(value,dict) or value.get("ok") is not True or
                    response.get("status")!="observed" or value.get("project_uuid")!=record.get("project_uuid") or
                    value.get("pcb_uuid")!=pcb_uuid or not isinstance(resolved,list) or len(resolved)!=19 or
                    returned!=expected):
                raise DrawingError("Exact read-only RP2040 Device API resolution did not return all 19 source pairs.")
            receipt={"format":"RP2040 exact Device API resolution receipt v1","status":"observed",
                "copy_id":record["copy_id"],"creation_id":creation_id,"project_uuid":record["project_uuid"],
                "pcb_uuid":pcb_uuid,"source_netlist_sha256":source_netlist_sha256,
                "action_sha256":(response.get("evidence") or {}).get("script_sha256"),
                "observed_local_artifact_path":observation_path,"observed_local_artifact_sha256":observation_sha256,
                "result":value}
            self.write(path,receipt)
        resolved=value.get("resolved_pairs")
        if not isinstance(resolved,list) or len(resolved)!=19:
            raise DrawingError("Persisted RP2040 Device API receipt has an incomplete pair inventory.")
        device_found=sum(row.get("device_found") is True for row in resolved if isinstance(row,dict))
        footprint_found=sum(row.get("footprint_found") is True for row in resolved if isinstance(row,dict))
        if (any(not isinstance(row,dict) or not re.fullmatch(r"[0-9a-f]{8,64}",row.get("device_uuid",""),re.IGNORECASE) or
                not re.fullmatch(r"[0-9a-f]{8,64}",row.get("footprint_uuid",""),re.IGNORECASE) for row in resolved) or
                {(row["device_uuid"],row["footprint_uuid"]) for row in resolved}!=expected or
                device_found!=0 or footprint_found!=19):
            raise DrawingError("RP2040 Device API result is not the exact expected unresolved 0/19 Device, 19/19 Footprint state.")
        return {"status":"unresolved","device_found_count":device_found,"device_requested_count":19,
            "footprint_found_count":footprint_found,"footprint_requested_count":19,
            "receipt_path":path.relative_to(self.root).as_posix(),"receipt_sha256":digest(path.read_bytes()),
            "action_sha256":receipt.get("action_sha256") if path.exists() else None}

    def _materialize_device_library_package(self,artifact,artifact_directory):
        device_uuid=artifact.get("device_uuid")
        if not isinstance(device_uuid,str) or not re.fullmatch(r"[0-9a-f]{8,64}",device_uuid,re.IGNORECASE):
            raise DrawingError("EDA Device-library artifact UUID is invalid.")
        target_path=self.safe(Path(artifact.get("local_path","")))
        expected_path=self.safe(artifact_directory/f"{device_uuid}.elibz2")
        if (target_path.resolve()!=expected_path.resolve() or target_path.is_symlink() or
                not target_path.resolve().is_relative_to(artifact_directory.resolve()) or
                type(artifact.get("bytes")) is not int or not 0<artifact["bytes"]<=3*1024*1024 or
                not re.fullmatch(r"[0-9a-f]{64}",artifact.get("sha256",""))):
            raise DrawingError("EDA Device-library artifact identity, path or bounds are invalid.")
        if not target_path.is_file():
            encoded=artifact.get("bytes_base64")
            if not isinstance(encoded,str) or len(encoded)>4*1024*1024 or artifact.get("file_save_confirmed") is True:
                raise DrawingError("EDA did not persist the Device package and returned no bounded fallback bytes.")
            try:package_bytes=base64.b64decode(encoded,validate=True)
            except (ValueError,base64.binascii.Error) as exc:
                raise DrawingError("EDA Device-package fallback transfer is malformed.") from exc
            if len(package_bytes)!=artifact["bytes"] or digest(package_bytes)!=artifact["sha256"]:
                raise DrawingError("EDA Device-package fallback transfer failed its exact size/SHA-256 check.")
            with target_path.open("xb") as stream:stream.write(package_bytes)
        if not target_path.is_file() or target_path.stat().st_size!=artifact["bytes"] or digest(target_path.read_bytes())!=artifact["sha256"]:
            raise DrawingError("Saved Device-library package failed the exact path/size/SHA-256 check.")
        return target_path

    def _audit_device_library_package(self,path):
        package=Path(path)
        report={"container_status":"unknown","member_count":0,"members":[],"mapping_candidates":[],
            "pin_to_pad_mapping_status":"unknown"}
        if not zipfile.is_zipfile(package):
            report["container_status"]="unsupported_non_zip"
            return report
        with zipfile.ZipFile(package) as archive:
            bad=archive.testzip();infos=archive.infolist()
            report["container_status"]="zip_crc_pass" if bad is None else "zip_crc_failed"
            report["bad_member"]=bad;report["member_count"]=len(infos)
            if len(infos)>512:
                report["container_status"]="archive_member_limit_exceeded";return report
            total=0
            for info in infos:
                if info.is_dir():continue
                total+=info.file_size
                if total>64*1024*1024:
                    report["container_status"]="expanded_size_limit_exceeded";return report
                record={"name":info.filename,"bytes":info.file_size,"compressed_bytes":info.compress_size}
                if Path(info.filename).suffix.casefold() in {".json",".efoo",".esym"} and info.file_size<=8*1024*1024:
                    try:payload=json.loads(archive.read(info).decode("utf-8-sig"))
                    except (UnicodeError,json.JSONDecodeError,RuntimeError):payload=None
                    if isinstance(payload,dict):
                        record["top_level_keys"]=sorted(payload)[:128]
                        stack=[("",payload,0)];candidates=[]
                        while stack:
                            pointer,value,depth=stack.pop()
                            if depth>24:continue
                            if isinstance(value,dict):
                                keys=list(value);normalized=[re.sub(r"[^a-z0-9]","",str(key).casefold()) for key in keys]
                                if any("pin" in key for key in normalized) and any("pad" in key for key in normalized) and \
                                        any("map" in key or "association" in key for key in normalized):
                                    candidates.append({"pointer":pointer or "/","keys":[str(key) for key in keys[:64]],
                                        "entry_count":len(value)})
                                for key,item in value.items():stack.append((pointer+"/"+str(key),item,depth+1))
                            elif isinstance(value,list):
                                for index,item in enumerate(value[:5000]):stack.append((pointer+f"/{index}",item,depth+1))
                        if candidates:
                            record["mapping_candidates"]=candidates
                            report["mapping_candidates"].append({"member":info.filename,"candidates":candidates})
                report["members"].append(record)
            report["expanded_bytes"]=total
            report["pin_to_pad_mapping_status"]=("unknown_no_mapping_record_found" if not report["mapping_candidates"]
                else "candidate_mapping_record_requires_verified_decoder")
        return report

    def _validate_created_import(self,record,creation_id,value,source_netlist,source_signature,baseline_sha,evidence_path):
        session_id=record["session_id"];project_uuid=record["project_uuid"]
        board_name=value["board_name"];pcb_uuid=value["pcb_uuid"];schematic_uuid=value["schematic_uuid"]
        verification=self.client.invoke_script("verify_imported_board",session_id,{
            "expected_project_uuid":project_uuid,"expected_document_uuid":pcb_uuid,"pcb_uuid":pcb_uuid,
            "source_board_name":value["source_board_name"],"source_pcb_uuid":value["source_pcb_uuid"],
            "source_schematic_uuid":value["source_schematic_uuid"],"layout_board_name":board_name,
            "layout_schematic_uuid":schematic_uuid},backend="cli",timeout_seconds=120)
        validation=verification.get("value")
        if (not isinstance(validation,dict) or validation.get("ok") is not True or
                verification.get("status")!="reopen_verified" or validation.get("comparison_status")!="pass" or
                validation.get("project_uuid")!=project_uuid or validation.get("pcb_uuid")!=pcb_uuid or
                validation.get("schematic_connectivity_signature",{}).get("sha256")!=source_signature.get("sha256")):
            raise DrawingError("Full SCH/native-PCB/physical-pad validation failed or copied schematic content changed.")
        verified_transfer=value.get("source_verified_no_connect_transfer")
        current_native_hash=validation.get("schematic_native_netlist",{}).get("sha256")
        imported_native_hash=value.get("copied_schematic_native_netlist_sha256")
        native_hash_stable=current_native_hash==imported_native_hash
        source_verified_netlist_change=(isinstance(verified_transfer,dict) and
            verified_transfer.get("status")=="source_verified_no_connect_marked" and
            verified_transfer.get("source_sha256")==RP2040_SOURCE_SCHEMATIC_SHA256 and
            verified_transfer.get("designator")=="J1" and verified_transfer.get("pin_number")=="4" and
            verified_transfer.get("before_no_connected") is False and verified_transfer.get("after_no_connected") is True and
            verified_transfer.get("save_returned_true") is True and
            verified_transfer.get("native_netlist_sha256_before")==imported_native_hash and
            verified_transfer.get("native_netlist_sha256_after")==current_native_hash and
            verified_transfer.get("connectivity_signature_sha256_before")==source_signature.get("sha256") and
            verified_transfer.get("connectivity_signature_sha256_after")==source_signature.get("sha256") and
            verified_transfer.get("source_page_sha256_before")!=verified_transfer.get("source_page_sha256_after"))
        if not native_hash_stable and not source_verified_netlist_change:
            raise DrawingError("Copied SCH-native netlist changed outside the exact source-verified J1 pin 4 No-Connect update.")
        source_pairs=sorted({(component.get("props",{}).get("Device"),component.get("props",{}).get("Footprint"))
            for component in source_netlist.get("components",{}).values() if isinstance(component,dict) and
            _native_convert_to_pcb(component.get("props",{}).get("Convert to PCB")) is True})
        expected_pairs=[{"device_uuid":device,"footprint_uuid":footprint} for device,footprint in source_pairs]
        copied_pairs=validation.get("device_footprint_pairs")
        copied_pair_set={(item.get("device_uuid"),item.get("footprint_uuid"))
            for item in copied_pairs or [] if isinstance(item,dict)}
        if not isinstance(copied_pairs,list) or len(copied_pairs)!=len(source_pairs) or copied_pair_set!=set(source_pairs):
            raise DrawingError("Copied schematic Device/Footprint UUID inventory differs from the pre-import SCH baseline.")
        embedded_crosswalk=None
        if record.get("workspace_kind")=="native_copy":
            try:
                embedded_crosswalk=self._verify_embedded_eprj3_bindings(record,source_netlist,validation)
            except DrawingError:
                embedded_crosswalk=None
        if embedded_crosswalk is not None:
            api_resolution=self._recheck_rp2040_device_library_resolution(record,creation_id,pcb_uuid,
                expected_pairs,value.get("copied_schematic_native_netlist_sha256"))
            library={"status":"embedded_structure_pass","pair_count":len(expected_pairs),
                "device_found_count":api_resolution["device_found_count"],
                "footprint_found_count":api_resolution["footprint_found_count"],
                "device_primary_footprint_match_count":0,"schematic_selected_footprint_override_count":0,
                "pairs":[{"device_uuid":item["device_uuid"],"footprint_uuid":item["footprint_uuid"],
                    "device_found":False,"footprint_found":True,"association_source":"hash_verified_embedded_eprj3"}
                    for item in expected_pairs],
                "device_library_mapping_audit_status":"unknown_embedded_structure_does_not_decode_generic_pin_pad_map",
                "api_device_resolver_status":"unresolved",
                "api_device_resolution":api_resolution,
                "embedded_eprj3_crosswalk":embedded_crosswalk}
        else:
            library=self._verify_component_library_bindings(record,creation_id,pcb_uuid,expected_pairs,
                value.get("copied_schematic_native_netlist_sha256"))
        library_by_pair={(item.get("device_uuid"),item.get("footprint_uuid")):item for item in library["pairs"]}
        binding_anomalies=[];binding_overrides=[]
        for component in ([] if library.get("status")=="embedded_structure_pass" else source_netlist.get("components",{}).values()):
            if (not isinstance(component,dict) or
                    _native_convert_to_pcb(component.get("props",{}).get("Convert to PCB")) is not True):continue
            properties=component.get("props",{});pair=(properties.get("Device"),properties.get("Footprint"))
            binding=library_by_pair.get(pair)
            if not binding or binding.get("device_found") is not True or binding.get("footprint_found") is not True:
                binding_anomalies.append({"designator":properties.get("Designator"),"device_uuid":pair[0],
                    "footprint_uuid":pair[1],"device_found":binding.get("device_found") if binding else False,
                    "footprint_found":binding.get("footprint_found") if binding else False})
            elif binding.get("requested_footprint_is_device_bound") is not True:
                binding_overrides.append({"designator":properties.get("Designator"),"device_uuid":pair[0],
                    "device_primary_footprint_uuid":binding.get("device_primary_footprint_uuid"),
                    "selected_footprint_uuid":pair[1],"source_explicitly_selects_footprint":True,
                    "native_and_live_component_identity_match":True})
        if binding_anomalies:raise DrawingError("Exact Device/Footprint lookup found unresolved library items.")
        comparison=validation.get("schematic_to_live_pcb")
        if not isinstance(comparison,dict):raise DrawingError("Independent schematic/physical-pad comparison details are absent.")
        comparison["footprint_binding_anomalies"]=[]
        comparison["footprint_binding_overrides"]=binding_overrides
        validation["counts"]["exact_device_footprint_pairs"]=library["pair_count"]
        validation["counts"]["explicitly_selected_footprint_overrides"]=library["schematic_selected_footprint_override_count"]
        evidence={"format":"JLCEDA G0 schematic import evidence v1","creation_id":creation_id,
            "copy_id":record["copy_id"],"project_uuid":project_uuid,
            "source_board_name":value["source_board_name"],"source_pcb_uuid":value["source_pcb_uuid"],
            "source_schematic_uuid":value["source_schematic_uuid"],"layout_board_name":board_name,
            "layout_pcb_uuid":pcb_uuid,"layout_schematic_uuid":schematic_uuid,
            "pre_import_baseline_sha256":baseline_sha,
            "source_schematic_native_netlist":{"sha256":value.get("pre_import_schematic_native_netlist_sha256"),
                "bytes":value.get("pre_import_schematic_native_netlist_bytes"),"connectivity_signature":source_signature},
            "import_checkpoint":value,"validation":validation,"device_footprint_library_validation":library,
            "physical_pin_pad_net_mapping_status":"pass",
            "device_library_crosswalk_source_status":library.get("device_library_mapping_audit_status","unknown"),
            "g0_acceptance_status":"pending_independent_reopen",
            "limitations":["This verification does not prove copper geometry continuity, DRC, DFM, fabrication acceptance, or functional behavior."]}
        if evidence_path.exists() or evidence_path.is_symlink():
            raise DrawingError("G0 evidence destination already exists for this attempt.")
        if library.get("status") not in {"pass","embedded_structure_pass"}:
            evidence.update({"g0_acceptance_status":"not_pass",
                "unverified_requirement":"Exact Device/Footprint binding",
                "device_library_mapping_audit_status":library.get("device_library_mapping_audit_status")})
            self.write(evidence_path,evidence)
            raise DrawingError("Exact Device/Footprint binding verification did not pass.")
        self.write(evidence_path,evidence)
        return {"board_name":board_name,"pcb_uuid":pcb_uuid,"schematic_uuid":schematic_uuid,
            "validation":validation,"library_validation":library,"evidence_path":evidence_path.relative_to(self.root).as_posix(),
            "evidence_bytes":evidence_path.stat().st_size,"evidence_sha256":digest(evidence_path.read_bytes())}

    def _open_project_for_fresh_verification(self,session_id,project_uuid):
        first=self.client.invoke_script("open_project_by_uuid",session_id,
            {"expected_project_uuid":project_uuid},backend="cli",timeout_seconds=60)
        first_value=first.get("value") if isinstance(first,dict) else None
        attempts=[first]
        if (isinstance(first_value,dict) and first_value.get("ok") is True and
                first_value.get("project_uuid")==project_uuid):
            return {"value":first_value,"open_attempts":attempts,"recovery_inspection":None,
                "recovered_after_rejection":False}

        explicit_rejection=(isinstance(first,dict) and first.get("status")=="rejected" and
            first.get("business_status")=="failed" and first.get("transport_ok") is True and
            isinstance(first_value,dict) and first_value.get("ok") is False and
            first_value.get("status")=="rejected" and first_value.get("read_only") is True)
        if not explicit_rejection:
            return {"value":first_value,"open_attempts":attempts,"recovery_inspection":None,
                "recovered_after_rejection":False}

        inspection=self.client.invoke_script("inspect_project",session_id,
            {"expected_project_uuid":project_uuid},backend="cli",timeout_seconds=60)
        inspection_value=inspection.get("value") if isinstance(inspection,dict) else None
        inspected_project=(inspection_value.get("project") if isinstance(inspection_value,dict) and
            isinstance(inspection_value.get("project"),dict) else None)
        if (isinstance(inspection_value,dict) and inspection_value.get("ok") is True and
                inspected_project is not None and inspected_project.get("uuid")==project_uuid):
            confirmed={"ok":True,"status":"observed","read_only":True,"project_uuid":project_uuid,
                "already_open":True,"confirmed_by":"inspect_project"}
            return {"value":confirmed,"open_attempts":attempts,"recovery_inspection":inspection,
                "recovered_after_rejection":True}

        empty_session=(isinstance(inspection,dict) and inspection.get("transport_ok") is True and
            isinstance(inspection_value,dict) and inspection_value.get("ok") is False and
            inspection_value.get("status")=="unavailable" and
            inspection_value.get("reason")=="No current project is selected in EDA.")
        if not empty_session:
            return {"value":first_value,"open_attempts":attempts,"recovery_inspection":inspection,
                "recovered_after_rejection":False}

        retry=self.client.invoke_script("open_project_by_uuid",session_id,
            {"expected_project_uuid":project_uuid},backend="cli",timeout_seconds=60)
        attempts.append(retry)
        retry_value=retry.get("value") if isinstance(retry,dict) else None
        if (isinstance(retry_value,dict) and retry_value.get("ok") is True and
                retry_value.get("project_uuid")==project_uuid):
            return {"value":retry_value,"open_attempts":attempts,"recovery_inspection":inspection,
                "recovered_after_rejection":True}
        return {"value":retry_value,"open_attempts":attempts,"recovery_inspection":inspection,
            "recovered_after_rejection":False}

    def verify_saved_layout_copy_fresh(self,copy_id,expected_enabled_signal_layer_ids):
        """Save and independently reopen an exact schematic-derived layout copy with a layer gate."""
        cid=identity(copy_id)
        record=self._copy_record(cid)
        required_identity=("project_uuid","layout_board_name","layout_pcb_uuid","layout_schematic_uuid",
            "source_board_name","source_pcb_uuid","source_schematic_uuid","session_id")
        if (record.get("workspace_kind")!="native_copy" or record.get("layout_mode")!="schematic-derived" or
                record.get("g0_source_import_validation")!="pass" or record.get("schematic_linked_devices") is not True or
                not all(isinstance(record.get(key),str) and record[key] for key in required_identity)):
            raise DrawingError("Independent layout verification requires an exact registered schematic-derived native copy.")
        if (not isinstance(expected_enabled_signal_layer_ids,list) or not 2<=len(expected_enabled_signal_layer_ids)<=8 or
                any(type(layer_id) is not int or not 0<=layer_id<=1_000_000 for layer_id in expected_enabled_signal_layer_ids) or
                len(set(expected_enabled_signal_layer_ids))!=len(expected_enabled_signal_layer_ids)):
            raise DrawingError("Expected enabled SIGNAL layer IDs must be a unique bounded integer array.")
        expected_layers=sorted(expected_enabled_signal_layer_ids)
        self.bound(record)
        project_tree=self._inspect_native_copy_project_tree(record)
        target_boards=[board for board in project_tree["boards"]
            if board.get("name")==record["layout_board_name"] and
            isinstance(board.get("pcb"),dict) and board["pcb"].get("uuid")==record["layout_pcb_uuid"] and
            isinstance(board.get("schematic"),dict) and
            board["schematic"].get("uuid")==record["layout_schematic_uuid"]]
        source_boards=[board for board in project_tree["boards"]
            if board.get("name")==record["source_board_name"] and
            isinstance(board.get("pcb"),dict) and board["pcb"].get("uuid")==record["source_pcb_uuid"] and
            isinstance(board.get("schematic"),dict) and
            board["schematic"].get("uuid")==record["source_schematic_uuid"]]
        if len(target_boards)!=1 or len(source_boards)!=1 or record["source_pcb_uuid"]==record["layout_pcb_uuid"]:
            raise DrawingError("Source and layout Board identities are not unique and independent in the native project tree.")

        verification_id=uuid.uuid4().hex
        layouts=self.safe(self.base/"layouts");layouts.mkdir(parents=True,exist_ok=True)
        previous_retryable_failures=[]
        action_dir=getattr(self.client,"action_dir",None)
        if not isinstance(action_dir,(str,Path)):
            action_dir=self.root/"tools"/"eda_actions"
        verify_action_path=Path(action_dir)/"verify_imported_board.js"
        current_verify_action_sha=(digest(self.safe(verify_action_path).read_bytes())
            if verify_action_path.is_file() else None)
        for previous_attempt_path in layouts.glob("*.layout-reopen.attempt.json"):
            previous_attempt=self.load(previous_attempt_path)
            if previous_attempt.get("copy_id")!=cid:
                continue
            previous_result_path=self.safe(previous_attempt_path.with_name(
                previous_attempt_path.name.replace(".attempt.json",".result.json")))
            if not previous_result_path.is_file():
                raise DrawingError("A prior saved-layout reopen attempt has an incomplete receipt; inspect it before continuing.")
            previous_result=self.load(previous_result_path)
            if previous_result.get("status")=="independent_layout_reopen_verified":
                return previous_result
            actions=previous_result.get("action_evidence")
            final_action=actions[-1] if isinstance(actions,list) and actions else None
            value=final_action.get("value") if isinstance(final_action,dict) else None
            empty_read_only_open_failure=(previous_result.get("old_session_closed") is False and
                previous_result.get("verification_session_id") is None and
                not actions and previous_result.get("error_type")=="DrawingError" and
                previous_result.get("reason")=="Fixed EDA action did not succeed: unsupported")
            prior_layer_reader_failure=(previous_result.get("old_session_closed") is False and
                previous_result.get("verification_session_id") is None and
                isinstance(value,dict) and value.get("status")=="unsupported" and
                value.get("reason")=="Reopened SIGNAL layer inventory is invalid" and
                current_verify_action_sha is not None and
                final_action.get("action_script_sha256")!=current_verify_action_sha)
            if not (empty_read_only_open_failure or prior_layer_reader_failure):
                raise DrawingError("A prior saved-layout reopen attempt has an uncertain or non-retryable outcome.")
            previous_retryable_failures.append(
                "open_read_only_action" if empty_read_only_open_failure else "layer_inventory_reader")
        if (previous_retryable_failures.count("open_read_only_action")>1 or
                previous_retryable_failures.count("layer_inventory_reader")>1):
            raise DrawingError("A documented pre-save layout verification failure has already used its one corrected retry.")
        attempt_path=self.safe(layouts/f"{verification_id}.layout-reopen.attempt.json")
        result_path=self.safe(layouts/f"{verification_id}.layout-reopen.result.json")
        attempt={"verification_id":verification_id,"operation":"verify_saved_layout_copy_fresh",
            "status":"started","copy_id":cid,"project_uuid":record["project_uuid"],
            "old_session_id":record["session_id"],
            "source_board_name":record["source_board_name"],"source_pcb_uuid":record["source_pcb_uuid"],
            "source_schematic_uuid":record["source_schematic_uuid"],"layout_board_name":record["layout_board_name"],
            "layout_pcb_uuid":record["layout_pcb_uuid"],"layout_schematic_uuid":record["layout_schematic_uuid"],
            "expected_enabled_signal_layer_ids":expected_layers,
            "project_tree_sha256_before_save":project_tree["tree_sha256"],
            "source_copy_id":record.get("derived_from_copy_id")}
        self.write(attempt_path,attempt)
        old_session_id=record["session_id"]
        old_session_closed=False
        new_session_id=None
        raw_actions=[]
        def invoke(action,session_id,args,timeout=90):
            response=self.client.invoke_script(action,session_id,args,backend="cli",timeout_seconds=timeout)
            raw_actions.append({"action":action,"session_id":session_id,"transport_status":response.get("status"),
                "business_status":response.get("business_status"),
                "action_script_sha256":(response.get("evidence") or {}).get("script_sha256"),
                "value":response.get("value")})
            value=response.get("value") if isinstance(response.get("value"),dict) else None
            if (response.get("status") not in {"observed","ok","reopen_verified"} or
                    not isinstance(value,dict) or value.get("ok") is not True):
                raise DrawingError(f"Fixed {action} action failed during saved-layout verification.")
            return value
        def enabled_layers(state):
            rows=state.get("layers") if isinstance(state,dict) else None
            if not isinstance(rows,list):
                raise DrawingError("Native layout readback has no layer inventory.")
            result=[row.get("id") for row in rows if isinstance(row,dict) and
                row.get("type")=="SIGNAL" and row.get("layerStatus")!=0]
            if (any(type(layer_id) is not int for layer_id in result) or len(set(result))!=len(result)):
                raise DrawingError("Native layout enabled SIGNAL layer inventory is malformed.")
            return sorted(result)
        def verify_args():
            return {"expected_project_uuid":record["project_uuid"],
                "expected_document_uuid":record["layout_pcb_uuid"],"pcb_uuid":record["layout_pcb_uuid"],
                "source_board_name":record["source_board_name"],"source_pcb_uuid":record["source_pcb_uuid"],
                "source_schematic_uuid":record["source_schematic_uuid"],
                "layout_board_name":record["layout_board_name"],"layout_schematic_uuid":record["layout_schematic_uuid"],
                "expected_enabled_signal_layer_ids":expected_layers}
        try:
            invoke("open_project_pcb",old_session_id,{"expected_project_uuid":record["project_uuid"],
                "pcb_uuid":record["layout_pcb_uuid"]},timeout=60)
            before=invoke("drawing_state",old_session_id,{"expected_project_uuid":record["project_uuid"],
                "pcb_uuid":record["layout_pcb_uuid"]})
            before_layers=enabled_layers(before)
            if before_layers!=expected_layers:
                raise DrawingError("Current native layout layers differ from the expected enabled SIGNAL layers.")
            same_session=invoke("verify_imported_board",old_session_id,verify_args(),timeout=120)
            if (same_session.get("status")!="reopen_verified" or same_session.get("comparison_status")!="pass" or
                    same_session.get("counts",{}).get("expected_components")!=34 or
                    same_session.get("counts",{}).get("live_physical_pads")!=219 or
                    same_session.get("edit_capability",{}).get("document_save_after_reopen") is not True or
                    same_session.get("enabled_signal_layer_ids")!=expected_layers or
                    same_session.get("expected_enabled_signal_layer_ids_matched") is not True):
                raise DrawingError("Same-session saved layout component/pad/net or layer verification did not pass.")
            after_save=self.invoke(record,"drawing_state",{"expected_project_uuid":record["project_uuid"],
                "pcb_uuid":record["layout_pcb_uuid"]})
            after_save_layers=enabled_layers(after_save)
            if (after_save_layers!=expected_layers or
                    after_save.get("semantic_source_sha256")!=before.get("semantic_source_sha256")):
                raise DrawingError("Same-session post-save layout layer/source readback changed unexpectedly.")
            attempt.update({"status":"same_session_saved_verified",
                "same_session_semantic_source_sha256":after_save.get("semantic_source_sha256"),
                "same_session_enabled_signal_layer_ids":after_save_layers})
            self.rewrite(attempt_path,attempt)

            session_result=self.client._run_cli(["session","list"],"verify_saved_layout_session_identity",timeout_seconds=60)
            rows=session_result.get("value") if isinstance(session_result,dict) else None
            old_matches=[row for row in rows or [] if isinstance(row,dict) and
                row.get("sessionId")==old_session_id and
                row.get("origin")=="cli" and row.get("status")=="alive" and row.get("headless") is True and
                isinstance(row.get("path"),str) and Path(row["path"]).resolve()==Path(record["path"]).resolve()]
            same_path=[row for row in rows or [] if isinstance(row,dict) and
                row.get("status")=="alive" and isinstance(row.get("path"),str) and
                Path(row["path"]).resolve()==Path(record["path"]).resolve()]
            if len(old_matches)!=1 or len(same_path)!=1:
                raise DrawingError("The exact native-copy session is not the unique live session for this saved project path.")
            closed=self.client._run_cli(["session","close","--session",old_session_id,"--destroy","true"],
                "verify_saved_layout_close_owned_copy_session",timeout_seconds=60)
            closed_value=closed.get("value") if isinstance(closed,dict) else None
            old_session_closed=(closed.get("status")=="ok" and isinstance(closed_value,dict) and
                closed_value.get("status")=="closed")
            if not old_session_closed:
                raise DrawingError("The exact owned native-copy session did not close before independent reopen.")
            opened=self.client._run_cli(["open","--headless"],"verify_saved_layout_open_fresh_session",timeout_seconds=60)
            opened_value=opened.get("value") if isinstance(opened,dict) else None
            if (opened.get("status")!="ok" or not isinstance(opened_value,dict) or
                    not isinstance(opened_value.get("sessionId"),str) or not opened_value["sessionId"]):
                raise DrawingError("Fresh independent layout-verification session did not open.")
            new_session_id=opened_value["sessionId"]
            if new_session_id==old_session_id:
                raise DrawingError("Fresh layout verification reused the pre-save EDA session.")
            attempt.update({"status":"fresh_blank_session_opened","old_session_closed":old_session_closed,
                "verification_session_id":new_session_id})
            self.rewrite(attempt_path,attempt)
            project_open=self._open_project_for_fresh_verification(new_session_id,record["project_uuid"])
            if not isinstance(project_open.get("value"),dict) or project_open["value"].get("project_uuid")!=record["project_uuid"]:
                raise DrawingError("Fresh layout-verification session did not open the exact native project.")
            pcb_open=invoke("open_project_pcb",new_session_id,{"expected_project_uuid":record["project_uuid"],
                "pcb_uuid":record["layout_pcb_uuid"]},timeout=60)
            if (pcb_open.get("project_uuid")!=record["project_uuid"] or
                    pcb_open.get("pcb_uuid")!=record["layout_pcb_uuid"] or
                    pcb_open.get("board_name")!=record["layout_board_name"]):
                raise DrawingError("Fresh layout-verification session opened the wrong Board PCB.")
            independent=invoke("verify_imported_board",new_session_id,verify_args(),timeout=120)
            if (independent.get("status")!="reopen_verified" or independent.get("comparison_status")!="pass" or
                    independent.get("counts",{}).get("expected_components")!=34 or
                    independent.get("counts",{}).get("live_physical_pads")!=219 or
                    independent.get("edit_capability",{}).get("document_save_after_reopen") is not True or
                    independent.get("enabled_signal_layer_ids")!=expected_layers or
                    independent.get("expected_enabled_signal_layer_ids_matched") is not True):
                raise DrawingError("Independent reopened layout did not pass component/pad/net and enabled-layer verification.")
            reopened=self.client.invoke_script("drawing_state",new_session_id,
                {"expected_project_uuid":record["project_uuid"],"pcb_uuid":record["layout_pcb_uuid"]},
                backend="cli",timeout_seconds=90)
            reopened_value=reopened.get("value") if isinstance(reopened.get("value"),dict) else None
            if (reopened.get("status") not in {"observed","ok"} or not isinstance(reopened_value,dict) or
                    reopened_value.get("ok") is not True or enabled_layers(reopened_value)!=expected_layers or
                    len(reopened_value.get("components",[]))!=34 or
                    any(reopened_value.get("visual_geometry",{}).get(key)!=0
                        for key in ("track_count","via_count","pour_outline_count")) or
                    reopened_value.get("outline_primitive_ids")!=[]):
                raise DrawingError("Independent native layout layer/component/geometry readback differs from the saved checkpoint.")
            semantic_source_hash_stable=(reopened_value.get("semantic_source_sha256")==
                after_save.get("semantic_source_sha256"))
            final_sessions=self.client._run_cli(["session","list"],"verify_saved_layout_final_session",timeout_seconds=60)
            final_rows=final_sessions.get("value") if isinstance(final_sessions,dict) else None
            if (not isinstance(final_sessions,dict) or final_sessions.get("status")!="ok" or
                    not isinstance(final_rows,list)):
                raise DrawingError("Independent layout-verification session inventory could not be confirmed after readback.")
            live_copy_sessions=[row for row in final_rows if isinstance(row,dict) and
                row.get("status")=="alive" and isinstance(row.get("path"),str) and
                Path(row["path"]).resolve()==Path(record["path"]).resolve()]
            old_session_alive=any(isinstance(row,dict) and row.get("sessionId")==old_session_id and
                row.get("status")=="alive" for row in final_rows)
            if (len(live_copy_sessions)!=1 or live_copy_sessions[0].get("sessionId")!=new_session_id or
                    live_copy_sessions[0].get("origin")!="cli" or
                    live_copy_sessions[0].get("headless") is not True or old_session_alive):
                raise DrawingError("The independent layout-verification session is not the unique exact live native-copy session after readback.")
            result={**attempt,"status":"independent_layout_reopen_verified","retry_allowed":False,
                "old_session_closed":True,"verification_session_id":new_session_id,"verification_session_alive":True,
                "same_session_comparison_status":same_session.get("comparison_status"),
                "independent_reopen_comparison_status":independent.get("comparison_status"),
                "expected_enabled_signal_layer_ids":expected_layers,
                "same_session_enabled_signal_layer_ids":after_save_layers,
                "independent_reopen_enabled_signal_layer_ids":enabled_layers(reopened_value),
                "component_count":independent.get("counts",{}).get("live_pcb_components"),
                "schematic_pin_count":independent.get("counts",{}).get("schematic_pin_entries"),
                "physical_pad_count":independent.get("counts",{}).get("live_physical_pads"),
                "explicit_no_connect_count":independent.get("counts",{}).get("explicit_no_connect_pins"),
                "same_session_semantic_source_sha256":after_save.get("semantic_source_sha256"),
                "independent_reopen_semantic_source_sha256":reopened_value.get("semantic_source_sha256"),
                "semantic_source_hash_stable_across_save_reopen":semantic_source_hash_stable,
                "native_save_confirmed":independent.get("edit_capability",{}).get("document_save_after_reopen"),
                "strict_device_library_status":"not_resolved_by_instance_reopen_verifier",
                "generic_device_pin_to_pad_mapping_status":"unknown",
                "action_evidence":raw_actions,
                "project_open":{"action":"open_project_by_uuid","value":project_open.get("value"),
                    "attempt_count":len(project_open.get("open_attempts",[])),
                    "recovered_after_rejection":project_open.get("recovered_after_rejection")},
                "limitation":"This verifies instance-level declared SCH/PCB/physical Pad-Net parity and four enabled signal layers. It does not resolve Device library API bindings, generic Pin-to-Pad mapping, stackup physical properties, coordinate frame, outline, DRC, copper connectivity, manufacturing or function."}
            record.update({"session_id":new_session_id,"session_origin":"cli","session_headless":True,
                "previous_session_id":old_session_id,"independent_layout_reopen_verified":True,
                "verified_enabled_signal_layer_ids":expected_layers,"layout_ready_for_placement":False})
            self.rewrite(self.safe(self.base/"copies"/f"{cid}.json"),record)
            self.write(result_path,result)
            result["result_path"]=result_path.relative_to(self.root).as_posix()
            result["result_sha256"]=digest(result_path.read_bytes())
            return result
        except Exception as exc:
            if not result_path.exists():
                failure={**attempt,"status":"layout_reopen_verification_failed","retry_allowed":False,
                    "old_session_closed":old_session_closed,"verification_session_id":new_session_id,
                    "action_evidence":raw_actions,"error_type":type(exc).__name__,"reason":str(exc)[:400]}
                self.write(result_path,failure)
            if isinstance(exc,DrawingError):
                raise
            raise DrawingError("Saved layout independent verification failed; inspect its receipt before any retry.") from exc

    def reconcile_saved_layout_copy_fresh(self,copy_id,verification_id):
        """Append read-only evidence when the independent verifier passed but a secondary hash check failed."""
        cid=identity(copy_id)
        if not isinstance(verification_id,str) or not re.fullmatch(r"[0-9a-f]{32}",verification_id):
            raise DrawingError("Expected one exact saved-layout reopen verification ID.")
        record=self._copy_record(cid)
        if (record.get("workspace_kind")!="native_copy" or record.get("layout_mode")!="schematic-derived" or
                record.get("g0_source_import_validation")!="pass" or record.get("schematic_linked_devices") is not True):
            raise DrawingError("Reconciliation requires the exact registered schematic-derived native copy.")
        layouts=self.safe(self.base/"layouts")
        result_path=self.safe(layouts/f"{verification_id}.layout-reopen.result.json")
        if not result_path.is_file():
            raise DrawingError("The exact saved-layout reopen result is absent.")
        prior=self.load(result_path)
        if (prior.get("verification_id")!=verification_id or prior.get("copy_id")!=cid or
                prior.get("status")!="layout_reopen_verification_failed" or
                prior.get("old_session_closed") is not True or
                not isinstance(prior.get("verification_session_id"),str) or
                prior.get("reason")!="Independent native layout layer/source readback differs from the saved checkpoint."):
            raise DrawingError("The saved-layout failure does not match the exact post-save semantic-hash reconciliation case.")
        evidence=prior.get("action_evidence")
        verifies=[item for item in evidence if isinstance(item,dict) and
            item.get("action")=="verify_imported_board"] if isinstance(evidence,list) else []
        expected_layers=prior.get("expected_enabled_signal_layer_ids")
        if len(verifies)!=2 or expected_layers!=[1,2,15,16]:
            raise DrawingError("The failure receipt lacks two exact saved/reopen passes or the expected four-layer inventory.")
        for item in verifies:
            value=item.get("value") if isinstance(item.get("value"),dict) else {}
            if (item.get("transport_status")!="reopen_verified" or value.get("comparison_status")!="pass" or
                    value.get("project_uuid")!=record.get("project_uuid") or
                    value.get("pcb_uuid")!=record.get("layout_pcb_uuid") or
                    value.get("schematic_uuid")!=record.get("layout_schematic_uuid") or
                    value.get("enabled_signal_layer_ids")!=expected_layers or
                    value.get("expected_enabled_signal_layer_ids_matched") is not True or
                    value.get("edit_capability",{}).get("document_save_after_reopen") is not True):
                raise DrawingError("A recorded fixed verification action failed identity, connectivity, layer or save checks.")
        session_id=prior["verification_session_id"]
        prior_actions=prior.get("action_evidence")
        prior_old_session=prior.get("old_session_id")
        if not isinstance(prior_old_session,str) and isinstance(prior_actions,list) and prior_actions:
            prior_old_session=prior_actions[0].get("session_id") if isinstance(prior_actions[0],dict) else None
        session_result=self.client._run_cli(["session","list"],"reconcile_saved_layout_session",timeout_seconds=60)
        session_rows=session_result.get("value") if isinstance(session_result,dict) else None
        match=[row for row in session_rows or [] if isinstance(row,dict) and
            row.get("sessionId")==session_id and row.get("status")=="alive" and
            row.get("origin")=="cli" and row.get("headless") is True]
        old=[row for row in session_rows or [] if isinstance(row,dict) and
            row.get("sessionId")==prior_old_session]
        if session_result.get("status")!="ok" or len(match)!=1 or len(old)!=1 or old[0].get("status")!="closed":
            raise DrawingError("Independent verifier session identity or prior-session closure is not confirmed.")
        project_tree=self.client.invoke_script("inspect_project",session_id,
            {"expected_project_uuid":record["project_uuid"]},backend="cli",timeout_seconds=60)
        project_value=project_tree.get("value") if isinstance(project_tree,dict) else None
        if (project_tree.get("status")!="observed" or not isinstance(project_value,dict) or
                project_value.get("ok") is not True or
                (project_value.get("project") or {}).get("uuid")!=record["project_uuid"]):
            raise DrawingError("Independent verifier session project tree no longer identifies the exact saved project.")
        boards=project_value.get("boards")
        target_boards=[board for board in boards or [] if isinstance(board,dict) and
            board.get("name")==record["layout_board_name"] and
            isinstance(board.get("pcb"),dict) and board["pcb"].get("uuid")==record["layout_pcb_uuid"] and
            isinstance(board.get("schematic"),dict) and
            board["schematic"].get("uuid")==record["layout_schematic_uuid"]]
        source_boards=[board for board in boards or [] if isinstance(board,dict) and
            board.get("name")==record["source_board_name"] and
            isinstance(board.get("pcb"),dict) and board["pcb"].get("uuid")==record["source_pcb_uuid"] and
            isinstance(board.get("schematic"),dict) and
            board["schematic"].get("uuid")==record["source_schematic_uuid"]]
        if len(target_boards)!=1 or len(source_boards)!=1:
            raise DrawingError("The independent reopened project does not contain unique exact source and layout Boards.")
        opened=self.client.invoke_script("open_project_pcb",session_id,
            {"expected_project_uuid":record["project_uuid"],"pcb_uuid":record["layout_pcb_uuid"]},
            backend="cli",timeout_seconds=60)
        opened_value=opened.get("value") if isinstance(opened,dict) else None
        if (opened.get("status")!="observed" or not isinstance(opened_value,dict) or
                opened_value.get("ok") is not True or opened_value.get("pcb_uuid")!=record["layout_pcb_uuid"] or
                opened_value.get("board_name")!=record["layout_board_name"]):
            raise DrawingError("The exact saved layout PCB could not be read in the independent verifier session.")
        state_result=self.client.invoke_script("drawing_state",session_id,
            {"expected_project_uuid":record["project_uuid"],"pcb_uuid":record["layout_pcb_uuid"]},
            backend="cli",timeout_seconds=90)
        state=state_result.get("value") if isinstance(state_result,dict) else None
        if (state_result.get("status") not in {"observed","ok"} or not isinstance(state,dict) or
                state.get("ok") is not True or state.get("project_uuid")!=record["project_uuid"] or
                state.get("pcb_uuid")!=record["layout_pcb_uuid"]):
            raise DrawingError("Independent fixed native-layout readback did not complete for the exact target.")
        rows=state.get("layers")
        if not isinstance(rows,list):
            raise DrawingError("Independent readback has no native layer inventory.")
        enabled_layers=sorted(row.get("id") for row in rows if isinstance(row,dict) and
            row.get("type")=="SIGNAL" and row.get("layerStatus")!=0)
        geometry=state.get("visual_geometry")
        if (enabled_layers!=expected_layers or len(state.get("components",[]))!=34 or
                not isinstance(geometry,dict) or any(geometry.get(key)!=0 for key in
                    ("track_count","via_count","pour_outline_count")) or
                state.get("outline_primitive_ids")!=[]):
            raise DrawingError("Independent native readback differs from exact four-layer component/empty-geometry inventory.")
        disk_path=self.safe(Path(record["path"]).parent/"pcb"/"PCB2.epcb2")
        if not disk_path.is_file():
            raise DrawingError("The copied native PCB document is absent from the saved project tree.")
        verification=verifies[-1]["value"]
        same_hash=prior.get("same_session_semantic_source_sha256")==state.get("semantic_source_sha256")
        receipt={"format":"PCB saved-layout independent reopen reconciliation v1",
            "status":"independent_instance_and_layer_reopen_verified","copy_id":cid,
            "verification_id":verification_id,"project_uuid":record["project_uuid"],
            "source_board_name":record["source_board_name"],"source_pcb_uuid":record["source_pcb_uuid"],
            "source_schematic_uuid":record["source_schematic_uuid"],"layout_board_name":record["layout_board_name"],
            "layout_pcb_uuid":record["layout_pcb_uuid"],"layout_schematic_uuid":record["layout_schematic_uuid"],
            "prior_failure_receipt":{"path":result_path.relative_to(self.root).as_posix(),
                "sha256":digest(result_path.read_bytes()),"reason":prior.get("reason")},
            "session_handoff":{"old_session_id":prior_old_session,
                "old_session_closed":True,"verification_session_id":session_id,
                "verification_session_alive":True,"unique_live_copy_session":True},
            "independent_verification":{"action_script_sha256":verifies[-1].get("action_script_sha256"),
                "comparison_status":verification.get("comparison_status"),"counts":verification.get("counts"),
                "enabled_signal_layer_ids":verification.get("enabled_signal_layer_ids"),
                "document_save_after_reopen":verification.get("edit_capability",{}).get("document_save_after_reopen"),
                "empty_layout_geometry":verification.get("empty_layout_geometry")},
            "independent_native_readback":{"drawing_state_action_sha256":(state_result.get("evidence") or {}).get("script_sha256"),
                "semantic_source_sha256":state.get("semantic_source_sha256"),
                "pcb_disk_sha256":digest(disk_path.read_bytes()),"pcb_disk_bytes":disk_path.stat().st_size,
                "enabled_signal_layer_ids":enabled_layers,"component_count":len(state.get("components",[])),
                "physical_pad_count":sum(len(component.get("pads",[])) for component in state.get("components",[])),
                "visual_geometry":geometry,"outline_primitive_ids":state.get("outline_primitive_ids")},
            "semantic_source_hash_stable_across_save_reopen":same_hash,
            "semantic_source_hash_difference_disposition":"observed_unresolved" if not same_hash else "stable",
            "strict_device_library_status":"not_checked_by_instance_reopen_verifier",
            "generic_device_pin_to_pad_mapping_status":"unknown",
            "layout_ready_for_placement":False,
            "limitation":"This reconciliation verifies instance-level declared SCH/PCB/physical Pad-Net parity and persistence of four enabled signal layers. It does not resolve Device library API bindings, generic Pin-to-Pad mapping, coordinate frame, board outline, physical stackup, DRC, copper connectivity, manufacturing or function."}
        reconciliation_path=self.safe(layouts/f"{verification_id}.layout-reopen-reconciled-v1.json")
        if reconciliation_path.exists():
            raise DrawingError("An additive saved-layout reconciliation receipt already exists.")
        self.write(reconciliation_path,receipt)
        record.update({"session_id":session_id,"session_origin":"cli","session_headless":True,
            "previous_session_id":prior_old_session,"independent_layout_reopen_verified":True,
            "layout_reopen_reconciliation_path":reconciliation_path.relative_to(self.root).as_posix(),
            "verified_enabled_signal_layer_ids":expected_layers,"layout_ready_for_placement":False})
        record_path=self.safe(self.base/"copies"/f"{cid}.json")
        self.rewrite(record_path,record)
        return {"status":receipt["status"],"copy_id":cid,"verification_id":verification_id,
            "comparison_status":verification.get("comparison_status"),"enabled_signal_layer_ids":enabled_layers,
            "component_count":len(state.get("components",[])),
            "physical_pad_count":receipt["independent_native_readback"]["physical_pad_count"],
            "semantic_source_hash_stable":same_hash,
            "strict_device_library_status":"not_checked_by_instance_reopen_verifier",
            "generic_device_pin_to_pad_mapping_status":"unknown",
            "reconciliation_path":reconciliation_path.relative_to(self.root).as_posix(),
            "reconciliation_sha256":digest(reconciliation_path.read_bytes())}

    def _verify_saved_board_in_fresh_session(self,record,creation_id,layout_board_name,layout_pcb_uuid,layout_schematic_uuid,
                                             library_binding_validation):
        copy_id=identity(record.get("copy_id"))
        project_uuid=record.get("project_uuid")
        old_session_id=record.get("session_id")
        verification_id=uuid.uuid4().hex
        root=self.safe(self.base/"board-creations")
        attempt_path=self.safe(root/f"{creation_id}.reopen.attempt.json")
        result_path=self.safe(root/f"{creation_id}.reopen.result.json")
        attempt={"verification_id":verification_id,"creation_id":creation_id,"copy_id":copy_id,
            "project_uuid":project_uuid,"old_session_id":old_session_id,"status":"started",
            "source_board_name":record.get("copy_board_name") if record.get("workspace_kind")=="gui_test_copy" else record.get("source_board_name"),
            "source_pcb_uuid":record.get("pcb_uuid") if record.get("workspace_kind")=="gui_test_copy" else record.get("source_pcb_uuid"),
            "source_schematic_uuid":record.get("schematic_uuid") if record.get("workspace_kind")=="gui_test_copy" else record.get("source_schematic_uuid"),
            "layout_board_name":layout_board_name,"layout_pcb_uuid":layout_pcb_uuid,
            "layout_schematic_uuid":layout_schematic_uuid}
        self.write(attempt_path,attempt)
        new_session_id=None
        old_origin=None
        old_session_closed=False
        close=None
        try:
            opened=self.client._run_cli(["open","--headless"],"g0_open_fresh_verification_session",timeout_seconds=60)
            opened_value=opened.get("value")
            if (opened.get("status")!="ok" or not isinstance(opened_value,dict) or
                    not isinstance(opened_value.get("sessionId"),str) or not opened_value.get("sessionId")):
                evidence={**attempt,"status":"session_open_unknown","open_result":opened}
                self.write(result_path,evidence)
                raise DrawingError("Fresh verification session opening was not confirmed; inspect its saved result before retrying.")
            new_session_id=opened_value["sessionId"]
            if new_session_id==old_session_id:
                evidence={**attempt,"new_session_id":new_session_id,"status":"verification_session_reused",
                    "open_result":opened}
                self.write(result_path,evidence)
                raise DrawingError("Fresh Board verification reused the pre-save EDA session.")
            self.rewrite(attempt_path,{**attempt,"new_session_id":new_session_id,"status":"opened_blank_session"})
            sessions=self.client.list_sessions()
            session_rows=sessions.get("sessions") if isinstance(sessions,dict) else None
            old_session=next((item for item in session_rows or [] if isinstance(item,dict) and
                item.get("session_id")==old_session_id),None)
            old_origin=old_session.get("origin") if isinstance(old_session,dict) else None
            if record.get("workspace_kind")=="native_copy" and old_origin!="user":
                if old_session is None:
                    old_session_closed=True
                else:
                    close=self.client._run_cli(["session","close","--session",old_session_id,"--destroy","true"],
                        "g0_release_saved_copy_before_independent_project_open",timeout_seconds=60)
                    close_value=close.get("value") if isinstance(close,dict) else None
                    old_session_closed=(close.get("status")=="ok" and isinstance(close_value,dict) and
                        close_value.get("status")=="closed")
                    if not old_session_closed:
                        evidence={**attempt,"new_session_id":new_session_id,"status":"saved_copy_session_close_failed",
                            "old_session_origin":old_origin,"close_result":close}
                        self.write(result_path,evidence)
                        raise DrawingError("Saved native-copy session could not be closed before independent reopening.")
                    self.rewrite(attempt_path,{**attempt,"new_session_id":new_session_id,
                        "status":"old_saved_copy_session_closed_before_reopen"})
            project_open=self._open_project_for_fresh_verification(new_session_id,project_uuid)
            project_value=project_open.get("value")
            if (not isinstance(project_value,dict) or project_value.get("ok") is not True or
                    project_value.get("project_uuid")!=project_uuid):
                evidence={**attempt,"new_session_id":new_session_id,"status":"project_reopen_failed",
                    "project_open":project_open,"project_open_attempts":project_open.get("open_attempts"),
                    "project_open_recovery_inspection":project_open.get("recovery_inspection")}
                self.write(result_path,evidence)
                raise DrawingError("The saved working copy could not be opened or confirmed after bounded read-only recovery.")
            pcb_open=self.client.invoke_script("open_project_pcb",new_session_id,
                {"expected_project_uuid":project_uuid,"pcb_uuid":layout_pcb_uuid},backend="cli",timeout_seconds=60)
            pcb_value=pcb_open.get("value")
            if (not isinstance(pcb_value,dict) or pcb_value.get("ok") is not True or
                    pcb_value.get("project_uuid")!=project_uuid or pcb_value.get("pcb_uuid")!=layout_pcb_uuid or
                    pcb_value.get("board_name")!=layout_board_name):
                evidence={**attempt,"new_session_id":new_session_id,"status":"pcb_reopen_failed",
                    "project_open":project_value,"project_open_attempts":project_open.get("open_attempts"),
                    "project_open_recovery_inspection":project_open.get("recovery_inspection"),
                    "pcb_open":pcb_open}
                self.write(result_path,evidence)
                raise DrawingError("The saved imported PCB did not reopen under its exact Board identity.")
            verify_args={"expected_project_uuid":project_uuid,"expected_document_uuid":layout_pcb_uuid,
                "pcb_uuid":layout_pcb_uuid,"source_board_name":attempt["source_board_name"],
                "source_pcb_uuid":attempt["source_pcb_uuid"],"source_schematic_uuid":attempt["source_schematic_uuid"],
                "layout_board_name":layout_board_name,"layout_schematic_uuid":layout_schematic_uuid}
            verified=self.client.invoke_script("verify_imported_board",new_session_id,verify_args,
                backend="cli",timeout_seconds=120)
            verify_value=verified.get("value")
            if (not isinstance(verify_value,dict) or verify_value.get("ok") is not True or
                    verify_value.get("status")!="reopen_verified" or verify_value.get("comparison_status")!="pass" or
                    verify_value.get("project_uuid")!=project_uuid or verify_value.get("pcb_uuid")!=layout_pcb_uuid):
                evidence={**attempt,"new_session_id":new_session_id,"status":"reopen_comparison_failed",
                    "project_open":project_value,"project_open_attempts":project_open.get("open_attempts"),
                    "project_open_recovery_inspection":project_open.get("recovery_inspection"),
                    "pcb_open":pcb_value,"reopen_verification":verify_value}
                self.write(result_path,evidence)
                raise DrawingError("Saved Board reopen connectivity/pad comparison did not pass.")
            sessions=self.client.list_sessions()
            session_rows=sessions.get("sessions") if isinstance(sessions,dict) else None
            old_session=next((item for item in session_rows or [] if isinstance(item,dict) and
                item.get("session_id")==old_session_id),None)
            if old_session is not None:
                old_origin=old_session.get("origin")
            if old_origin!="user" and not old_session_closed:
                close=self.client._run_cli(["session","close","--session",old_session_id,"--destroy","true"],
                    "g0_release_import_session",timeout_seconds=60)
                close_value=close.get("value") if isinstance(close,dict) else None
                old_session_closed=close.get("status")=="ok" and isinstance(close_value,dict) and close_value.get("status")=="closed"
                sessions=self.client.list_sessions()
                session_rows=sessions.get("sessions") if isinstance(sessions,dict) else None
            old_alive=any(item.get("session_id")==old_session_id and item.get("status")=="alive"
                for item in session_rows or [] if isinstance(item,dict))
            new_alive=any(item.get("session_id")==new_session_id and item.get("status")=="alive"
                for item in session_rows or [] if isinstance(item,dict))
            if (old_origin!="user" and (old_alive or not old_session_closed)) or not new_alive:
                evidence={**attempt,"new_session_id":new_session_id,"status":"session_release_unverified",
                    "project_open":project_value,"project_open_attempts":project_open.get("open_attempts"),
                    "project_open_recovery_inspection":project_open.get("recovery_inspection"),
                    "pcb_open":pcb_value,"reopen_verification":verify_value,
                    "old_session_origin":old_origin,"close_result":close,
                    "session_status":{"old_session_alive":old_alive,"old_session_closed":old_session_closed,
                        "new_session_alive":new_alive}}
                self.write(result_path,evidence)
                raise DrawingError("The imported project reopened, but session release/readiness could not be confirmed.")
            updated={**record,"session_id":new_session_id,"session_origin":"cli","session_headless":True,
                "previous_session_id":old_session_id,"reopen_verified":True,
                "previous_user_session_preserved":old_origin=="user",
                "reopen_validation":{key:verify_value.get(key) for key in
                    ("status","comparison_status","counts","schematic_native_netlist","pcb_native_netlist","edit_capability")}}
            if record.get("workspace_kind")=="gui_test_copy":
                copy_path=self.safe(self.base/"gui-copies"/f"{copy_id}.json")
            elif record.get("workspace_kind")=="imported_reference_project":
                copy_path=self.safe(self.base/"references"/f"{copy_id}.json")
            else:
                copy_path=self.safe(self.base/"copies"/f"{copy_id}.json")
            self.rewrite(copy_path,updated)
            final_report={"format":"PCB G0 save/reopen verification v1","creation_id":creation_id,
                "copy_id":copy_id,"project_uuid":project_uuid,"old_session_id":old_session_id,
                "old_session_origin":old_origin,"verification_session_id":new_session_id,
                "old_session_closed":old_session_closed,"old_user_session_preserved":old_origin=="user",
                "verification_session_alive":True,"project_open_attempts":project_open.get("open_attempts"),
                "project_open_recovery_inspection":project_open.get("recovery_inspection"),
                "project_open_recovered_after_rejection":project_open.get("recovered_after_rejection"),
                "project_reopen":project_value,"pcb_reopen":pcb_value,"reopen_comparison":verify_value,
                "g0_acceptance_status":"pass",
                "physical_pin_pad_net_mapping_status":"pass",
                "device_library_crosswalk_source_status":(library_binding_validation or {}).get(
                    "device_library_mapping_audit_status","unknown"),
                "device_footprint_library_verification":library_binding_validation}
            final_path=self.safe(root/f"{creation_id}.g0.complete.json")
            self.write(final_path,final_report)
            reopen_result={**attempt,"new_session_id":new_session_id,"status":"reopen_verified",
                "project_open":project_value,"project_open_attempts":project_open.get("open_attempts"),
                "project_open_recovery_inspection":project_open.get("recovery_inspection"),
                "project_open_recovered_after_rejection":project_open.get("recovered_after_rejection"),
                "pcb_open":pcb_value,"reopen_verification":verify_value,
                "old_session_origin":old_origin,"old_session_closed":old_session_closed,"close_result":close,
                "session_status":{"old_session_alive":old_alive,"old_session_closed":old_session_closed,
                    "new_session_alive":True},
                "final_report_path":final_path.relative_to(self.root).as_posix(),
                "final_report_sha256":digest(final_path.read_bytes())}
            self.write(result_path,reopen_result)
            return {"verification_session_id":new_session_id,"old_session_released":old_session_closed,
                "new_session_independent":True,"old_user_session_preserved":old_origin=="user",
                "reopen_validation":updated["reopen_validation"],
                "final_report_path":reopen_result["final_report_path"],
                "final_report_sha256":reopen_result["final_report_sha256"]}
        except Exception as exc:
            if not result_path.exists():
                self.write(result_path,{**attempt,"new_session_id":new_session_id,
                    "status":"recovery_required","error_type":type(exc).__name__,"reason":str(exc)[:400]})
            if isinstance(exc,DrawingError):raise
            raise DrawingError("G0 save/reopen verification is incomplete; inspect its result record before any retry.") from exc

    @staticmethod
    def _netlist_capture_summary(action,transport):
        value=transport.get("value") if isinstance(transport,dict) else None
        value=value if isinstance(value,dict) else {}
        native=value.get("native_netlist") if isinstance(value.get("native_netlist"),dict) else {}
        evidence=transport.get("evidence") if isinstance(transport,dict) else None
        evidence=evidence if isinstance(evidence,dict) else {}
        return {"action":action,"transport_status":transport.get("status") if isinstance(transport,dict) else None,
            "transport_ok":transport.get("transport_ok") if isinstance(transport,dict) else None,
            "business_status":transport.get("business_status") if isinstance(transport,dict) else None,
            "reason":(transport.get("reason") if isinstance(transport,dict) else None) or value.get("reason"),
            "ok":value.get("ok"),"status":value.get("status"),"kind":value.get("kind"),
            "project_uuid":value.get("project_uuid"),"document_uuid":value.get("document_uuid"),
            "pcb_uuid":value.get("pcb_uuid"),"schematic_uuid":value.get("schematic_uuid"),
            "source_document_sha256":value.get("source_document_sha256"),
            "native_netlist":{"format":native.get("format"),"sha256":native.get("sha256"),
                "bytes":native.get("bytes"),"artifact_path":native.get("artifact_path")},
            "action_sha256":evidence.get("script_sha256")}

    def create_project_device_from_source(self,copy_id,pcb_uuid,source_device_uuid,source_symbol_uuid,
                                          source_symbol_library_uuid,source_symbol_type,device_name,source_footprints):
        """One-attempt BETA API association probe confined to the registered RP2040 project library."""
        cid=identity(copy_id);record=self._copy_record(cid)
        if (record.get("workspace_kind")!="imported_reference_project" or
                record.get("project_uuid")!="bf058480fdf24a9bbdf389068938dced" or pcb_uuid!="3b14d09b65e3938d"):
            raise DrawingError("This Device association probe is restricted to the isolated imported RP2040 project.")
        uuid_pattern=r"[0-9a-f]{8,64}"
        if (not re.fullmatch(uuid_pattern,source_device_uuid or "",re.IGNORECASE) or
                not re.fullmatch(uuid_pattern,source_symbol_uuid or "",re.IGNORECASE) or
                not re.fullmatch(uuid_pattern,source_symbol_library_uuid or "",re.IGNORECASE) or
                type(source_symbol_type) is not int or not 0<=source_symbol_type<=16 or
                not isinstance(device_name,str) or not re.fullmatch(r"G1_SOURCE_[A-Z0-9_]{4,64}",device_name) or
                not isinstance(source_footprints,list) or not 1<=len(source_footprints)<=16):
            raise DrawingError("Exact source-library identity and one generated project-library Device name are required.")
        footprints=[]
        for item in source_footprints:
            if (not isinstance(item,dict) or set(item)!={"footprint_uuid","footprint_library_uuid"} or
                    not re.fullmatch(uuid_pattern,item.get("footprint_uuid",""),re.IGNORECASE) or
                    not re.fullmatch(uuid_pattern,item.get("footprint_library_uuid",""),re.IGNORECASE)):
                raise DrawingError("Source Footprint associations must carry exact UUID/library pairs.")
            footprints.append({"uuid":item["footprint_uuid"],"library_uuid":item["footprint_library_uuid"]})
        footprints=sorted({(row["uuid"],row["library_uuid"]) for row in footprints})
        if not footprints:raise DrawingError("At least one unique source Footprint association is required.")
        source_path=self.safe(self.root/"local"/"eda-snapshots"/"g0-source-d34ea3b798be434dbda232d0cabb4240.netlist.json")
        if not source_path.is_file() or source_path.is_symlink():raise DrawingError("Hash-pinned source schematic netlist is unavailable.")
        source_sha=digest(source_path.read_bytes());netlist=json.loads(source_path.read_text(encoding="utf-8"))
        references=[];symbols=set();source_footprints=set()
        for component in netlist.get("components",{}).values():
            props=component.get("props",{}) if isinstance(component,dict) else {}
            if props.get("Convert to PCB")=="yes" and props.get("Device")==source_device_uuid:
                references.append(props.get("Designator"));symbols.add(props.get("Symbol"));source_footprints.add(props.get("Footprint"))
        if (not references or symbols!={source_symbol_uuid} or
                source_footprints!={row[0] for row in footprints}):
            raise DrawingError("Requested Device/Symbol/Footprint associations differ from the hash-pinned source netlist.")
        self.bound(record)
        library_scan=self.client.invoke_script("verify_component_library_bindings",record["session_id"],{
            "expected_project_uuid":record["project_uuid"],"expected_document_uuid":pcb_uuid,"pcb_uuid":pcb_uuid,
            "pairs":[{"device_uuid":source_device_uuid,"symbol_uuid":source_symbol_uuid,"footprint_uuid":footprints[0][0]}]},
            backend="cli",timeout_seconds=45)
        scan_value=library_scan.get("value") if isinstance(library_scan,dict) else None
        if (library_scan.get("status")!="observed" or not isinstance(scan_value,dict) or scan_value.get("ok") is not True or
                scan_value.get("project_library_uuid")!="project"):
            raise DrawingError("Exact project-library binding and isolated-session identity could not be confirmed before Device creation.")
        attempt_data={"copy_id":cid,"project_uuid":record["project_uuid"],"pcb_uuid":pcb_uuid,
            "source_device_uuid":source_device_uuid,"source_symbol_uuid":source_symbol_uuid,
            "source_symbol_library_uuid":source_symbol_library_uuid,"source_symbol_type":source_symbol_type,
            "source_footprints":[{"uuid":u,"library_uuid":lib} for u,lib in footprints],
            "source_references":sorted(references),"source_netlist_sha256":source_sha,"device_name":device_name,
            "project_library_uuid":"project","api_status":"BETA_isolated_project_test"}
        attempt_key=digest(json.dumps(attempt_data,ensure_ascii=False,sort_keys=True,separators=(",",":" )).encode("utf-8"))
        directory=self.safe(self.base/"device-creations"/record["project_uuid"]);directory.mkdir(parents=True,exist_ok=True)
        attempt_path=self.safe(directory/f"{attempt_key}.attempt.json");result_path=self.safe(directory/f"{attempt_key}.result.json")
        if attempt_path.exists() or result_path.exists():
            if attempt_path.is_file() and result_path.is_file():
                prior=self.load(result_path)
                if prior.get("attempt_key")==attempt_key:return {"status":"existing_attempt_result","attempt_key":attempt_key,
                    "attempt_path":attempt_path.relative_to(self.root).as_posix(),"result_path":result_path.relative_to(self.root).as_posix(),
                    "result":{"status":prior.get("status"),"created_device_uuid":prior.get("created_device_uuid"),"retry_allowed":False}}
            raise DrawingError("Prior Device-create attempt exists or is incomplete; do not replay the BETA API.")
        attempt={"format":"G1 isolated project-library Device create attempt v1","attempt_key":attempt_key,
            "started_at_utc":datetime.now(timezone.utc).isoformat(),"status":"started","retry_allowed":False,**attempt_data}
        self.write(attempt_path,attempt)
        args={"expected_project_uuid":record["project_uuid"],"pcb_uuid":pcb_uuid,
            "source_device_uuid":source_device_uuid,"device_name":device_name,
            "symbol_uuid":source_symbol_uuid,"symbol_library_uuid":source_symbol_library_uuid,
            "symbol_lookup_library_uuid":source_symbol_library_uuid,"symbol_type":source_symbol_type,
            "footprints":[{"uuid":u,"library_uuid":lib,"lookup_library_uuid":lib,"is_primary":index==0}
                for index,(u,lib) in enumerate(footprints)]}
        try:response=self.client.invoke_script("create_exact_project_device",record["session_id"],args,backend="cli",timeout_seconds=120)
        except Exception as exc:
            result={**attempt,"status":"unknown","retry_allowed":False,"error_type":type(exc).__name__,"reason":str(exc)[:400]}
            self.write(result_path,result)
            raise DrawingError("BETA Device-create outcome is unknown; preserve the one-attempt receipt and do not replay.") from exc
        value=response.get("value") if isinstance(response,dict) else None
        verified=(response.get("status")=="observed" and isinstance(value,dict) and value.get("ok") is True and
            value.get("status")=="created_and_verified" and value.get("project_uuid")==record["project_uuid"] and
            value.get("pcb_uuid")==pcb_uuid and value.get("source_device_uuid")==source_device_uuid and
            value.get("device_name")==device_name and isinstance(value.get("created_device_uuid"),str))
        not_created=(isinstance(value,dict) and value.get("create_api_invoked") is False)
        outcome=("created_and_verified" if verified else "not_created" if not_created else
            "create_failed" if isinstance(value,dict) and value.get("status")=="create_failed" and value.get("create_api_invoked") is True else
            "created_unverified" if isinstance(value,dict) and value.get("create_api_invoked") is True else "unknown")
        result={**attempt,"status":outcome,"retry_allowed":False,
            "action_sha256":(response.get("evidence") or {}).get("script_sha256") if isinstance(response,dict) else None,
            "transport_status":response.get("status") if isinstance(response,dict) else "invalid",
            "eda_result":value if isinstance(value,dict) else None}
        self.write(result_path,result)
        return {"status":result["status"],"attempt_key":attempt_key,
            "created_device_uuid":value.get("created_device_uuid") if isinstance(value,dict) else None,
            "action_sha256":result.get("action_sha256"),"attempt_path":attempt_path.relative_to(self.root).as_posix(),
            "result_path":result_path.relative_to(self.root).as_posix()}

    def create_board_from_schematic(self,copy_id,source_board_name,source_pcb_uuid,schematic_uuid):
        cid=identity(copy_id);record=self._copy_record(cid)
        workspace_kind=record.get("workspace_kind")
        if workspace_kind not in {"native_copy","imported_reference_project","gui_test_copy"}:
            raise DrawingError("Fresh-layout creation requires an exact registered native project or isolated test copy.")
        if any(not isinstance(value,str) or not value for value in (source_board_name,source_pcb_uuid,schematic_uuid)):
            raise DrawingError("Select one exact source Board, PCB UUID, and schematic UUID.")
        project_uuid=record.get("project_uuid")
        if not project_uuid:
            identity_path=self.safe(self.base/"copies"/f"{cid}.identity.json")
            if not identity_path.is_file():raise DrawingError("Working-copy project identity is not recorded.")
            project_uuid=self.load(identity_path).get("project_uuid")
        if not isinstance(project_uuid,str) or not project_uuid:
            raise DrawingError("Working-copy project identity is invalid.")
        if workspace_kind=="imported_reference_project":
            expected_source=(record.get("source_board_name"),record.get("source_pcb_uuid"),
                             record.get("source_schematic_uuid"))
        elif workspace_kind=="gui_test_copy":
            expected_source=(record.get("copy_board_name"),record.get("pcb_uuid"),record.get("schematic_uuid"))
        else:
            expected_source=(record.get("source_board_name"),record.get("source_pcb_uuid"),
                             record.get("source_schematic_uuid"))
        if all(expected_source) and expected_source!=(source_board_name,source_pcb_uuid,schematic_uuid):
            raise DrawingError("Source Board identity differs from the exact registered project/copy source.")
        creation_id=uuid.uuid4().hex;root=self.safe(self.base/"board-creations");root.mkdir(parents=True,exist_ok=True)
        attempt=self.safe(root/f"{creation_id}.attempt.json")
        evidence_path=self.safe(root/f"{creation_id}.g0.json")
        baseline_path=self.safe(root/f"{creation_id}.baseline.json")
        self.write(attempt,{"creation_id":creation_id,"copy_id":cid,"project_uuid":project_uuid,
            "source_board_name":source_board_name,"source_pcb_uuid":source_pcb_uuid,"schematic_uuid":schematic_uuid,
            "evidence_path":evidence_path.as_posix(),"baseline_path":baseline_path.as_posix()})
        result=None
        try:
            self.bound(record)
            baseline_transport=self.client.invoke_script("inspect_project",record["session_id"],
                {"expected_project_uuid":project_uuid},backend="cli",timeout_seconds=30)
            baseline_value=baseline_transport.get("value")
            if (not isinstance(baseline_value,dict) or baseline_value.get("ok") is not True or
                    baseline_value.get("project",{}).get("uuid")!=project_uuid or
                    not isinstance(baseline_value.get("boards"),list) or
                    not isinstance(baseline_value.get("pcbs"),list) or
                    not isinstance(baseline_value.get("schematics"),list)):
                self.write(self.safe(root/f"{creation_id}.result.json"),{"ok":False,"status":"baseline_unverified",
                    "creation_id":creation_id,"copy_id":cid,"project_uuid":project_uuid,
                    "baseline_transport":baseline_transport})
                raise DrawingError("Exact project Board inventory could not be captured before schematic import.")
            boards=[{"name":board.get("name"),"pcb_uuid":(board.get("pcb") or {}).get("uuid"),
                     "schematic_uuid":(board.get("schematic") or {}).get("uuid")}
                    for board in baseline_value["boards"] if isinstance(board,dict)]
            source_board_record=next((board for board in baseline_value["boards"] if isinstance(board,dict) and
                board.get("name")==source_board_name and (board.get("pcb") or {}).get("uuid")==source_pcb_uuid and
                ((board.get("schematic") or {}).get("uuid") or None)==schematic_uuid),None)
            if not any(board.get("name")==source_board_name and board.get("pcb_uuid")==source_pcb_uuid and
                       board.get("schematic_uuid")==schematic_uuid for board in boards):
                self.write(self.safe(root/f"{creation_id}.result.json"),{"ok":False,"status":"baseline_target_mismatch",
                    "creation_id":creation_id,"copy_id":cid,"project_uuid":project_uuid,
                    "baseline_board_count":len(boards)})
                raise DrawingError("The exact source Board/PCB/schematic triple is absent from the pre-import project inventory.")
            source_pages=(source_board_record.get("schematic") or {}).get("pages")
            if not isinstance(source_pages,list) or not source_pages or not isinstance(source_pages[0].get("uuid"),str):
                self.write(self.safe(root/f"{creation_id}.result.json"),{"ok":False,"status":"baseline_schematic_page_unavailable",
                    "creation_id":creation_id,"copy_id":cid,"project_uuid":project_uuid,"baseline_board_count":len(boards)})
                raise DrawingError("Exact source SCH page UUID is unavailable for timeout attribution.")
            first_page_uuid=source_pages[0]["uuid"]
            source_page_open=self.client.invoke_script("open_project_schematic_page",record["session_id"],{
                "expected_project_uuid":project_uuid,"board_name":source_board_name,
                "pcb_uuid":source_pcb_uuid,"schematic_uuid":schematic_uuid,
                "page_uuid":first_page_uuid},backend="cli",timeout_seconds=40)
            source_page_value=source_page_open.get("value")
            snapshot_root=self.safe(self.root/"local"/"eda-snapshots")
            snapshot_root.mkdir(parents=True,exist_ok=True)
            source_netlist_path=self.safe(snapshot_root/f"g0-source-{creation_id}.netlist.json")
            if (not isinstance(source_page_value,dict) or source_page_value.get("ok") is not True or
                    source_netlist_path.exists()):
                self.write(self.safe(root/f"{creation_id}.result.json"),{"ok":False,"status":"baseline_schematic_capture_failed",
                    "creation_id":creation_id,"copy_id":cid,"project_uuid":project_uuid,"source_page_open":source_page_open})
                raise DrawingError("Exact source schematic page could not be opened for timeout attribution.")
            source_netlist_capture=self.client.invoke_script("export_connectivity",record["session_id"],{
                "expected_project_uuid":project_uuid,"expected_document_uuid":first_page_uuid,
                "pcb_uuid":source_pcb_uuid,"component_offset":0,"limit":1,"pad_offset":0,
                "artifact_path":source_netlist_path.as_posix()},backend="cli",timeout_seconds=40)
            capture_value=source_netlist_capture.get("value")
            captured_file_exists=source_netlist_path.is_file() and not source_netlist_path.is_symlink()
            capture_mode="file_export"
            capture_attempts=[self._netlist_capture_summary("export_connectivity",source_netlist_capture)]
            output_stream_timeout=(source_netlist_capture.get("status")=="unsupported" and
                source_netlist_capture.get("reason")=="CLI output streams did not close within the local limit.")
            save_not_confirmed=(source_netlist_capture.get("status")=="rejected" and isinstance(capture_value,dict) and
                capture_value.get("reason")=="Native netlist file save was not confirmed.")
            missing_saved_artifact=(source_netlist_capture.get("status")=="observed" and isinstance(capture_value,dict) and
                capture_value.get("ok") is True and not captured_file_exists)
            if not captured_file_exists and (output_stream_timeout or save_not_confirmed or missing_saved_artifact):
                transfer=self.client.invoke_script("capture_native_netlist",record["session_id"],{
                    "expected_project_uuid":project_uuid,"expected_document_uuid":first_page_uuid,
                    "pcb_uuid":source_pcb_uuid},backend="cli",timeout_seconds=40)
                transfer_value=transfer.get("value")
                transfer_netlist=transfer_value.get("native_netlist") if isinstance(transfer_value,dict) else None
                capture_attempts.append(self._netlist_capture_summary("capture_native_netlist",transfer))
                if (transfer.get("status")!="observed" or not isinstance(transfer_value,dict) or
                        transfer_value.get("ok") is not True or transfer_value.get("kind")!="schematic" or
                        transfer_value.get("project_uuid")!=project_uuid or
                        transfer_value.get("document_uuid")!=first_page_uuid or
                        transfer_value.get("pcb_uuid")!=source_pcb_uuid or
                        transfer_value.get("schematic_uuid")!=schematic_uuid or
                        transfer_value.get("board_name")!=source_board_name or
                        not isinstance(transfer_value.get("source_document_sha256"),str) or
                        not re.fullmatch(r"[0-9a-f]{64}",transfer_value["source_document_sha256"]) or
                        not isinstance(transfer_netlist,dict) or transfer_netlist.get("format")!="JLCEDA" or
                        type(transfer_netlist.get("bytes")) is not int or
                        not 0<transfer_netlist["bytes"]<=4*1024*1024 or
                        not re.fullmatch(r"[0-9a-f]{64}",transfer_netlist.get("sha256","")) or
                        not isinstance(transfer_netlist.get("bytes_base64"),str) or
                        len(transfer_netlist["bytes_base64"])>6*1024*1024 or
                        source_netlist_path.exists() or source_netlist_path.is_symlink()):
                    self.write(self.safe(root/f"{creation_id}.result.json"),{"ok":False,"status":"baseline_netlist_capture_failed",
                        "creation_id":creation_id,"copy_id":cid,"project_uuid":project_uuid,
                        "source_netlist_capture_attempts":capture_attempts})
                    raise DrawingError("Exact source SCH-native netlist could not be captured through the bounded transfer fallback.")
                try:
                    transferred_bytes=base64.b64decode(transfer_netlist["bytes_base64"],validate=True)
                except (ValueError,base64.binascii.Error):
                    transferred_bytes=b""
                if (len(transferred_bytes)!=transfer_netlist["bytes"] or
                        digest(transferred_bytes)!=transfer_netlist["sha256"]):
                    self.write(self.safe(root/f"{creation_id}.result.json"),{"ok":False,"status":"baseline_netlist_capture_failed",
                        "creation_id":creation_id,"copy_id":cid,"project_uuid":project_uuid,
                        "source_netlist_capture_attempts":capture_attempts})
                    raise DrawingError("Transferred source SCH-native netlist failed its exact byte-count or SHA-256 check.")
                try:
                    with source_netlist_path.open("xb") as stream:
                        stream.write(transferred_bytes)
                        stream.flush()
                except OSError as exc:
                    self.write(self.safe(root/f"{creation_id}.result.json"),{"ok":False,"status":"baseline_netlist_capture_failed",
                        "creation_id":creation_id,"copy_id":cid,"project_uuid":project_uuid,
                        "source_netlist_capture_attempts":capture_attempts,"artifact_error":type(exc).__name__})
                    raise DrawingError("Transferred source SCH-native netlist could not be persisted locally.") from exc
                capture_mode="bounded_byte_transfer"
                capture_value={**transfer_value,"native_netlist":{"format":transfer_netlist["format"],
                    "sha256":transfer_netlist["sha256"],"bytes":transfer_netlist["bytes"],
                    "artifact_path":source_netlist_path.as_posix()}}
                source_netlist_capture=transfer
                captured_file_exists=True
            if (not isinstance(capture_value,dict) or capture_value.get("ok") is not True or
                    capture_value.get("kind")!="schematic" or capture_value.get("project_uuid")!=project_uuid or
                    capture_value.get("document_uuid")!=first_page_uuid or capture_value.get("pcb_uuid")!=source_pcb_uuid or
                    capture_value.get("schematic_uuid")!=schematic_uuid or
                    not isinstance(capture_value.get("source_document_sha256"),str) or
                    not re.fullmatch(r"[0-9a-f]{64}",capture_value["source_document_sha256"]) or
                    not captured_file_exists):
                self.write(self.safe(root/f"{creation_id}.result.json"),{"ok":False,"status":"baseline_netlist_capture_failed",
                    "creation_id":creation_id,"copy_id":cid,"project_uuid":project_uuid,
                    "source_netlist_capture_attempts":capture_attempts})
                raise DrawingError("Exact source SCH-native netlist could not be saved before import.")
            native=capture_value.get("native_netlist")
            source_bytes=source_netlist_path.read_bytes()
            if (not isinstance(native,dict) or native.get("artifact_path")!=source_netlist_path.as_posix() or
                    native.get("sha256")!=digest(source_bytes) or native.get("bytes")!=len(source_bytes)):
                self.write(self.safe(root/f"{creation_id}.result.json"),{"ok":False,"status":"baseline_netlist_unverified",
                    "creation_id":creation_id,"copy_id":cid,"project_uuid":project_uuid,
                    "source_netlist_capture_attempts":capture_attempts})
                raise DrawingError("Pre-import SCH-native netlist artifact failed its content/hash verification.")
            source_netlist=json.loads(source_bytes.decode("utf-8"))
            source_signature=native_schematic_connectivity_signature(source_netlist)
            board_inventory=native_schematic_board_inventory(source_netlist)
            if source_signature.get("project_uuid")!=project_uuid:
                self.write(self.safe(root/f"{creation_id}.result.json"),{"ok":False,"status":"baseline_netlist_target_mismatch",
                    "creation_id":creation_id,"copy_id":cid,"project_uuid":project_uuid,
                    "source_netlist_sha256":native.get("sha256"),"source_signature":source_signature})
                raise DrawingError("Pre-import native SCH netlist belongs to a different project.")
            if (not board_inventory["board_component_count"] or board_inventory["unresolved_board_components"] or
                    board_inventory["unknown_conversion_components"]):
                failure={"ok":False,"status":"schematic_board_inventory_unresolved",
                    "creation_id":creation_id,"copy_id":cid,"project_uuid":project_uuid,
                    "source_schematic_component_count":source_signature["component_count"],
                    "source_schematic_pin_count":source_signature["pin_count"],
                    "expected_physical_board_component_count":board_inventory["board_component_count"],
                    "unresolved_board_components":board_inventory["unresolved_board_components"],
                    "unknown_conversion_components":board_inventory["unknown_conversion_components"]}
                self.write(self.safe(root/f"{creation_id}.result.json"),failure)
                raise DrawingError("Schematic-to-PCB inventory has convertible symbols without exact Footprints or explicit conversion status.")
            baseline={"format":"JLCEDA G0 pre-import project inventory v1","creation_id":creation_id,
                "copy_id":cid,"project_uuid":project_uuid,"source_board_name":source_board_name,
                "source_pcb_uuid":source_pcb_uuid,"source_schematic_uuid":schematic_uuid,
                "source_schematic_page_uuid":first_page_uuid,
                "source_schematic_native_netlist":{"path":source_netlist_path.relative_to(self.root).as_posix(),
                    "sha256":native["sha256"],"bytes":native["bytes"],"capture_mode":capture_mode,
                    "source_document_sha256":capture_value["source_document_sha256"],
                    "capture_attempts":capture_attempts,"connectivity_signature":source_signature,
                    "board_inventory":board_inventory},
                "editor_version":(baseline_value.get("environment") or {}).get("version"),
                "captured_at_utc":baseline_value.get("captured_at_utc"),"boards":boards,
                "pcb_documents":[{"uuid":item.get("uuid"),"parent_project_uuid":item.get("parent_project_uuid") or item.get("parentProjectUuid"),
                    "name":item.get("name"),"parent_board_name":item.get("parent_board_name") or item.get("parentBoardName")}
                    for item in baseline_value["pcbs"] if isinstance(item,dict)],
                "schematic_documents":[{"uuid":item.get("uuid"),"parent_project_uuid":item.get("parent_project_uuid") or item.get("parentProjectUuid"),
                    "name":item.get("name"),"page_count":len(item.get("pages",[])) if isinstance(item.get("pages"),list) else None}
                    for item in baseline_value["schematics"] if isinstance(item,dict)],
                "inspect_action_sha256":(baseline_transport.get("evidence") or {}).get("script_sha256")}
            baseline_raw=json.dumps(baseline,ensure_ascii=False,sort_keys=True,separators=(",",":" )).encode("utf-8")
            baseline["sha256"]=digest(baseline_raw)
            self.write(baseline_path,baseline)
            attempt_record=self.load(attempt)
            attempt_record.update({"baseline_sha256":baseline["sha256"],"baseline_board_count":len(boards),
                "source_schematic_native_netlist_sha256":native["sha256"],
                "source_schematic_connectivity_signature_sha256":source_signature["sha256"],
                "source_schematic_capture_mode":capture_mode,
                "baseline_captured_at_utc":baseline.get("captured_at_utc"),"baseline_action_sha256":baseline.get("inspect_action_sha256")})
            self.rewrite(attempt,attempt_record)
            transport=self.client.invoke_script("create_board_from_schematic",record["session_id"],{
                "expected_project_uuid":project_uuid,"source_board_name":source_board_name,
                "source_pcb_uuid":source_pcb_uuid,"schematic_uuid":schematic_uuid,
                "expected_component_count":board_inventory["board_component_count"],
                "expected_schematic_component_count":source_signature["component_count"],
                "expected_pin_count":source_signature["pin_count"],
                "expected_connectivity_signature_sha256":source_signature["sha256"]},backend="cli",timeout_seconds=600)
            value=transport.get("value")
            if not isinstance(value,dict):
                value={"ok":False,"status":transport.get("status"),
                       "reason":transport.get("reason") or "Fixed Board creation action returned no structured result.",
                       "outcome_unknown":transport.get("status") in {"timeout","unknown","unavailable"}}
            result={**value,"creation_id":creation_id,"copy_id":cid,"source_board_name":source_board_name,
                "source_pcb_uuid":source_pcb_uuid,"project_uuid":project_uuid}
            result["baseline_path"]=baseline_path.relative_to(self.root).as_posix()
            result["baseline_sha256"]=baseline["sha256"]
            result["transport_status"]=transport.get("status")
            if (workspace_kind=="gui_test_copy" and
                    all(isinstance(value.get(key),str) and value.get(key) for key in
                        ("layout_board_name","layout_pcb_uuid","layout_schematic_uuid"))):
                self._register_derived_test_board(cid,project_uuid,value["layout_board_name"],
                    value["layout_pcb_uuid"],value["layout_schematic_uuid"],creation_id=creation_id,
                    status=value.get("status"),reason=value.get("reason"))
            if (value.get("ok") is not True or value.get("status")!="imported_pending_validation" or
                    value.get("import_returned") is not True or value.get("layout_ready_for_placement") is not False or
                    value.get("expected_component_count")!=board_inventory["board_component_count"] or
                    value.get("component_count")!=board_inventory["board_component_count"] or
                    value.get("expected_schematic_component_count")!=source_signature["component_count"] or
                    value.get("schematic_component_count")!=source_signature["component_count"] or
                    value.get("expected_pin_count")!=source_signature["pin_count"] or
                    value.get("imported_schematic_connectivity_signature_sha256")!=source_signature["sha256"] or
                    value.get("import_save",{}).get("returned_true") is not True):
                result.update({"ok":False,"status":"import_checkpoint_failed",
                    "reason":"EDA did not return the exact schematic, physical-board, and initial document-save checkpoint"})
                self.write(self.safe(root/f"{creation_id}.result.json"),result)
                raise DrawingError(result["reason"])
            target_board_name=value.get("board_name");target_pcb_uuid=value.get("pcb_uuid");target_schematic_uuid=value.get("schematic_uuid")
            if not all(isinstance(item,str) and item for item in (target_board_name,target_pcb_uuid,target_schematic_uuid)):
                result.update({"ok":False,"status":"import_identity_missing","reason":"Imported Board/PCB/SCH identity tuple is incomplete"})
                self.write(self.safe(root/f"{creation_id}.result.json"),result)
                raise DrawingError(result["reason"])
            pending={**result,"ok":False,"status":"imported_pending_validation","board_name":target_board_name,
                "pcb_uuid":target_pcb_uuid,"schematic_uuid":target_schematic_uuid,"import_checkpoint":value}
            result=pending
            self.write(self.safe(root/f"{creation_id}.result.json"),pending)
            completed=self._validate_created_import(record,creation_id,value,source_netlist,source_signature,
                baseline["sha256"],evidence_path)
            result.update({"ok":True,"status":"fresh_board_ready","board_name":target_board_name,
                "pcb_uuid":target_pcb_uuid,"schematic_uuid":target_schematic_uuid,
                "source_board_still_present":True,"source_board_association_unchanged":True,
                "source_board_association_intact":value.get("source_board_still_present") is True,
                "layout_copied":False,"layout_ready_for_placement":True,"comparison_status":"pass",
                "save_confirmed":True,"component_count":completed["validation"].get("counts",{}).get("live_pcb_components"),
                "expected_component_count":board_inventory["board_component_count"],
                "schematic_component_count":source_signature["component_count"],
                "schematic_pin_count":source_signature["pin_count"],
                "physical_pad_count":completed["validation"].get("counts",{}).get("live_physical_pads"),
                "device_footprint_library_verification":{key:completed["library_validation"][key] for key in
                    ("status","pair_count","device_found_count","footprint_found_count",
                     "device_primary_footprint_match_count","schematic_selected_footprint_override_count")},
                "g0_evidence_path":completed["evidence_path"],"g0_evidence_bytes":completed["evidence_bytes"],
                "g0_evidence_sha256":completed["evidence_sha256"],
                "validation_summary":{"comparison_status":"pass","counts":completed["validation"].get("counts"),
                    "schematic_native_netlist":completed["validation"].get("schematic_native_netlist"),
                    "pcb_native_netlist":completed["validation"].get("pcb_native_netlist")}})
            if workspace_kind=="imported_reference_project":
                record.update({"pcb_uuid":target_pcb_uuid,"layout_board_name":target_board_name,
                    "layout_schematic_uuid":target_schematic_uuid,"layout_ready_for_placement":True,
                    "source_board_still_present":True,"source_board_association_unchanged":True,
                    "layout_mode":"schematic-derived","schematic_linked_devices":True})
                self.rewrite(self.base/"references"/f"{cid}.json",record)
            self.rewrite(self.safe(root/f"{creation_id}.result.json"),result)
            reopen=self._verify_saved_board_in_fresh_session(record,creation_id,target_board_name,
                target_pcb_uuid,target_schematic_uuid,completed["library_validation"])
            g0_evidence_path=self.safe(self.root/completed["evidence_path"])
            g0_evidence=self.load(g0_evidence_path)
            if (g0_evidence.get("creation_id")!=creation_id or
                    g0_evidence.get("project_uuid")!=project_uuid or
                    g0_evidence.get("layout_pcb_uuid")!=target_pcb_uuid or
                    g0_evidence.get("g0_acceptance_status")!="pending_independent_reopen" or
                    reopen.get("reopen_validation",{}).get("comparison_status")!="pass"):
                raise DrawingError("Independent reopen evidence does not match the saved G0 Board validation.")
            g0_evidence.update({"g0_acceptance_status":"pass",
                "independent_project_reopen":True,
                "independent_reopen_report_path":reopen["final_report_path"],
                "independent_reopen_report_sha256":reopen["final_report_sha256"]})
            self.rewrite(g0_evidence_path,g0_evidence)
            completed["evidence_bytes"]=g0_evidence_path.stat().st_size
            completed["evidence_sha256"]=digest(g0_evidence_path.read_bytes())
            result["reopen_verified"]=True
            result["device_footprint_library_verification"]={key:completed["library_validation"][key] for key in
                ("status","pair_count","device_found_count","footprint_found_count",
                 "device_primary_footprint_match_count","schematic_selected_footprint_override_count")}
            result["reopen_validation"]=reopen["reopen_validation"]
            result["old_session_released"]=reopen["old_session_released"]
            result["verification_session_id"]=reopen["verification_session_id"]
            result["g0_complete_report_path"]=reopen["final_report_path"]
            result["g0_complete_report_sha256"]=reopen["final_report_sha256"]
            self.rewrite(self.safe(root/f"{creation_id}.result.json"),result)
            return result
        except Exception as exc:
            result_path=self.safe(root/f"{creation_id}.result.json")
            if result_path.exists() and isinstance(result,dict) and result.get("status") not in {"timeout","unknown","unavailable"}:
                failure_status="reopen_unverified" if result.get("ok") is True else \
                    "validation_failed" if result.get("status")=="imported_pending_validation" else result.get("status")
                self.rewrite(result_path,{**result,"ok":False,"status":failure_status,"reason":str(exc)[:400]})
            elif not result_path.exists():
                self.write(result_path,{"status":"recovery_required","creation_id":creation_id,"copy_id":cid,
                    "project_uuid":project_uuid,"source_board_name":source_board_name,"source_pcb_uuid":source_pcb_uuid,
                    "schematic_uuid":schematic_uuid,"error_type":type(exc).__name__,"reason":str(exc)[:400]})
            if isinstance(exc,DrawingError):raise
            raise DrawingError("New Board creation outcome is uncertain; inspect its result record before retrying.") from exc

    def create_empty_pcb_for_schematic_only_board(self,copy_id,board_name,schematic_uuid,page_uuid):
        cid=identity(copy_id);record=self._copy_record(cid)
        if record.get("workspace_kind") not in {None,"native_copy"}:
            raise DrawingError("Only a registered native copy can initialize its schematic-only Board.")
        if any(not isinstance(value,str) or not value for value in (board_name,schematic_uuid,page_uuid)):
            raise DrawingError("Select one exact Board, schematic, and page identity.")
        project_uuid=record.get("project_uuid")
        if not project_uuid:
            identity_path=self.safe(self.base/"copies"/f"{cid}.identity.json")
            if not identity_path.is_file():
                raise DrawingError("Working-copy project identity is not recorded.")
            project_uuid=self.load(identity_path).get("project_uuid")
        if not isinstance(project_uuid,str) or not project_uuid:
            raise DrawingError("Working-copy project identity is invalid.")

        self.bound(record)
        baseline_transport=self.client.invoke_script("inspect_project",record["session_id"],
            {"expected_project_uuid":project_uuid},backend="cli",timeout_seconds=40)
        baseline=baseline_transport.get("value") if isinstance(baseline_transport,dict) else None
        if (not isinstance(baseline_transport,dict) or baseline_transport.get("status")!="observed" or
                not isinstance(baseline,dict) or baseline.get("ok") is not True or
                baseline.get("project",{}).get("uuid")!=project_uuid or
                not isinstance(baseline.get("boards"),list) or
                not isinstance(baseline.get("pcbs"),list) or
                not isinstance(baseline.get("schematics"),list)):
            raise DrawingError("The exact schematic-only project inventory could not be captured before PCB creation.")
        boards=baseline["boards"]
        pcbs=baseline["pcbs"]
        schematics=baseline["schematics"]
        source_boards=[board for board in boards if isinstance(board,dict) and
            board.get("name")==board_name and board.get("project_uuid")==project_uuid]
        source_schematics=[schematic for schematic in schematics if isinstance(schematic,dict) and
            schematic.get("uuid")==schematic_uuid and schematic.get("parent_board_name")==board_name]
        source_pages=source_schematics[0].get("pages") if len(source_schematics)==1 else None
        if (len(boards)!=1 or len(pcbs)!=0 or len(schematics)!=1 or len(source_boards)!=1 or
                source_boards[0].get("pcb") is not None or
                (source_boards[0].get("schematic") or {}).get("uuid")!=schematic_uuid or
                not isinstance(source_pages,list) or
                [page.get("uuid") for page in source_pages if isinstance(page,dict)]!=[page_uuid]):
            raise DrawingError("The source is not the exact one-Board, one-SCH, no-PCB project.")

        creations=self.safe(self.base/"board-creations");creations.mkdir(parents=True,exist_ok=True)
        for prior_attempt_path in creations.glob("*.schematic-only.attempt.json"):
            prior_attempt=self.load(prior_attempt_path)
            if prior_attempt.get("copy_id")!=cid:
                continue
            prior_result_path=self.safe(prior_attempt_path.with_name(
                prior_attempt_path.name.replace(".attempt.json",".result.json")
            ))
            prior_result=self.load(prior_result_path) if prior_result_path.is_file() else {}
            if (prior_attempt.get("operation")!="create_empty_pcb_for_schematic_only_board" or
                    prior_result.get("status")!="precondition_failed_no_write" or
                    prior_result.get("write_started") is not False or
                    prior_result.get("retry_allowed") is not True):
                raise DrawingError("A prior schematic-only PCB attempt may have changed this copy; do not replay it.")

        creation_id=uuid.uuid4().hex
        attempt_path=self.safe(creations/f"{creation_id}.schematic-only.attempt.json")
        result_path=self.safe(creations/f"{creation_id}.schematic-only.result.json")
        attempt={"creation_id":creation_id,"operation":"create_empty_pcb_for_schematic_only_board",
            "copy_id":cid,"project_uuid":project_uuid,"board_name":board_name,
            "schematic_uuid":schematic_uuid,"page_uuid":page_uuid,
            "workspace_kind":"native_copy","status":"started","retry_allowed":False}
        self.write(attempt_path,attempt)
        action_args={"expected_project_uuid":project_uuid,"board_name":board_name,
            "schematic_uuid":schematic_uuid,"page_uuid":page_uuid,"attempt_id":creation_id}
        try:
            transport=self.client.invoke_script("create_empty_pcb_for_schematic_only_board",
                record["session_id"],action_args,backend="cli",timeout_seconds=180)
        except Exception as exc:
            result={**attempt,"status":"outcome_unknown","write_started":True,
                "retry_allowed":False,"error_type":type(exc).__name__,"error_message":str(exc)[:400]}
            self.write(result_path,result)
            raise DrawingError("Schematic-only PCB creation outcome is unknown. Preserve the copy and do not retry.") from exc

        value=transport.get("value") if isinstance(transport,dict) else None
        if (isinstance(value,dict) and value.get("write_started") is False and
                value.get("retry_allowed") is True and value.get("status") in {
                    "precondition_failed","target_mismatch","unsupported","rejected","unavailable"
                }):
            result={**attempt,"status":"precondition_failed_no_write","write_started":False,
                "retry_allowed":True,"transport_status":transport.get("status"),
                "action_sha256":(transport.get("evidence") or {}).get("script_sha256"),"eda_result":value}
            self.write(result_path,result)
            return {"status":result["status"],"creation_id":creation_id,"copy_id":cid,
                "project_uuid":project_uuid,"result_path":result_path.relative_to(self.root).as_posix(),
                "reason":value.get("reason")}

        pcb_uuid=value.get("pcb_uuid") if isinstance(value,dict) else None
        inventory=value.get("inventory") if isinstance(value,dict) else None
        successful=(isinstance(value,dict) and value.get("ok") is True and
            value.get("status")=="empty_schematic_only_pcb_created" and
            value.get("attempt_id")==creation_id and value.get("write_started") is True and
            value.get("pcb_created") is True and value.get("retry_allowed") is False and
            value.get("project_uuid")==project_uuid and value.get("board_name")==board_name and
            value.get("schematic_uuid")==schematic_uuid and value.get("page_uuid")==page_uuid and
            isinstance(pcb_uuid,str) and pcb_uuid and isinstance(inventory,dict) and
            all(type(inventory.get(key)) is int and inventory[key]==0 for key in
                ("component_count","net_count","track_count","via_count","outline_count")))
        if not successful:
            result={**attempt,"status":"partial_or_unknown","write_started":True,
                "retry_allowed":False,"source_project_may_have_changed":True,
                "transport_status":transport.get("status") if isinstance(transport,dict) else None,
                "action_status":value.get("status") if isinstance(value,dict) else None,
                "action_sha256":(transport.get("evidence") or {}).get("script_sha256") if isinstance(transport,dict) else None,
                "eda_result":value if isinstance(value,dict) else None}
            self.write(result_path,result)
            raise DrawingError("EDA did not confirm an empty schematic-only PCB. Preserve the copy and do not retry.")

        after_transport=self.client.invoke_script("inspect_project",record["session_id"],
            {"expected_project_uuid":project_uuid},backend="cli",timeout_seconds=40)
        after=after_transport.get("value") if isinstance(after_transport,dict) else None
        after_boards=after.get("boards") if isinstance(after,dict) else None
        after_pcbs=after.get("pcbs") if isinstance(after,dict) else None
        target_boards=[board for board in after_boards if isinstance(board,dict) and
            board.get("name")==board_name and board.get("project_uuid")==project_uuid] if isinstance(after_boards,list) else []
        target_pcbs=[pcb for pcb in after_pcbs if isinstance(pcb,dict) and pcb.get("uuid")==pcb_uuid] if isinstance(after_pcbs,list) else []
        if (not isinstance(after_transport,dict) or after_transport.get("status")!="observed" or
                not isinstance(after,dict) or after.get("ok") is not True or
                after.get("project",{}).get("uuid")!=project_uuid or len(target_boards)!=1 or
                (target_boards[0].get("pcb") or {}).get("uuid")!=pcb_uuid or
                (target_boards[0].get("schematic") or {}).get("uuid")!=schematic_uuid or len(target_pcbs)!=1):
            result={**attempt,"status":"created_unverified","write_started":True,
                "retry_allowed":False,"source_project_may_have_changed":True,"pcb_uuid":pcb_uuid,
                "action_sha256":(transport.get("evidence") or {}).get("script_sha256"),
                "eda_result":value,"readback":after_transport}
            self.write(result_path,result)
            raise DrawingError("The new PCB exists but its Board association could not be verified. Do not retry.")

        result={**attempt,"status":"empty_schematic_pcb_created","write_started":True,
            "retry_allowed":False,"pcb_uuid":pcb_uuid,"inventory":inventory,
            "source_schematic_netlist_sha256":value.get("source_schematic_netlist_sha256"),
            "native_save_returned_true":value.get("native_save_returned_true"),
            "action_sha256":(transport.get("evidence") or {}).get("script_sha256"),
            "project_readback_status":"observed"}
        self.write(result_path,result)
        record.update({"workspace_kind":"native_copy","project_uuid":project_uuid,
            "source_board_name":board_name,"source_pcb_uuid":pcb_uuid,
            "source_schematic_uuid":schematic_uuid,"source_page_uuid":page_uuid})
        self.rewrite(self.base/"copies"/f"{cid}.json",record)
        result["copy_registration_updated"]=True
        self.rewrite(result_path,result)
        return {"status":result["status"],"creation_id":creation_id,"copy_id":cid,
            "project_uuid":project_uuid,"board_name":board_name,"pcb_uuid":pcb_uuid,
            "schematic_uuid":schematic_uuid,"page_uuid":page_uuid,"inventory":inventory,
            "source_schematic_netlist_sha256":result["source_schematic_netlist_sha256"],
            "result_path":result_path.relative_to(self.root).as_posix()}

    def apply_rp2040_source_no_connect(self,copy_id,creation_id):
        """Apply the one source-verified RP2040 No-Connect lost by EPRJ3 import."""
        cid=identity(copy_id)
        if not isinstance(creation_id,str) or not re.fullmatch(r"[0-9a-f]{32}",creation_id):
            raise DrawingError("Expected an exact locally generated schematic-import attempt ID.")
        record=self._copy_record(cid)
        if record.get("workspace_kind")!="native_copy":
            raise DrawingError("Source No-Connect transfer requires the registered native EPRJ3 working copy.")
        project_uuid=record.get("project_uuid")
        if not isinstance(project_uuid,str) or not project_uuid:
            raise DrawingError("Registered native copy has no project UUID.")
        self.bound(record)

        creations=self.safe(self.base/"board-creations")
        creation_result_path=self.safe(creations/f"{creation_id}.result.json")
        if not creation_result_path.is_file():
            raise DrawingError("The exact imported Board has no persisted creation result.")
        creation_result=self.load(creation_result_path)
        imported=creation_result.get("import_checkpoint")
        if (creation_result.get("creation_id")!=creation_id or creation_result.get("copy_id")!=cid or
                creation_result.get("project_uuid")!=project_uuid or
                creation_result.get("status")!="validation_failed" or not isinstance(imported,dict) or
                imported.get("ok") is not True or imported.get("import_returned") is not True or
                imported.get("project_uuid")!=project_uuid or imported.get("layout_ready_for_placement") is not False or
                type(imported.get("component_count")) is not int or imported["component_count"]!=34 or
                imported.get("expected_component_count")!=34 or
                imported.get("expected_schematic_component_count")!=37 or imported.get("expected_pin_count")!=202 or
                not all(isinstance(imported.get(key),str) and imported[key] for key in
                    ("board_name","pcb_uuid","schematic_uuid","source_board_name","source_pcb_uuid","source_schematic_uuid"))):
            raise DrawingError("The saved import checkpoint is not the exact 34-component RP2040 target eligible for No-Connect repair.")

        project_root=Path("local/board-challenges/native-projects/rp2040-schematic-only-eprj3-20261203")
        source_path=self.safe(self.root/RP2040_SOURCE_SCHEMATIC_PATH)
        source_record=self.safe(self.root/"local/board-challenges/native-projects/rp2040-schematic-only-eprj3-20261203/conversion-receipt.json")
        for path in (source_path,source_record):
            if path.is_symlink() or getattr(path,"is_junction",lambda:False)() or not path.is_file():
                raise DrawingError("Pinned RP2040 schematic or its binding receipt is absent or linked.")
        try:
            conversion=self.load(source_record)
        except Exception as exc:
            raise DrawingError("Pinned RP2040 source receipt is malformed.") from exc
        source_bytes=source_path.read_bytes()
        source_sha256=digest(source_bytes)
        registered_source=conversion.get("source_schematic",{})
        original_path_text=record.get("original_path")
        if not isinstance(original_path_text,str):
            raise DrawingError("Registered working copy lacks its exact original EPRJ3 index path.")
        original_index=self.safe(self.root/original_path_text).resolve(strict=False)
        binding=None;binding_path=None;expected_project=None
        for project_directory,receipt_relative in RP2040_PHYSICAL_34_BINDING_PROJECT_VARIANTS:
            candidate_project=(self.root/project_root/project_directory).resolve(strict=False)
            candidate_index=(candidate_project/"RPI-RP2040-MINIMAL_R3-S1.eprj3").resolve(strict=False)
            if original_index==candidate_index:
                binding_path=self.safe(self.root/receipt_relative)
                if binding_path.is_symlink() or getattr(binding_path,"is_junction",lambda:False)() or not binding_path.is_file():
                    raise DrawingError("The exact registered RP2040 binding receipt is absent or linked.")
                try:
                    binding=self.load(binding_path)
                except Exception as exc:
                    raise DrawingError("The exact registered RP2040 binding receipt is malformed.") from exc
                expected_project=candidate_project
                break
        if binding is None or expected_project is None:
            raise DrawingError("Registered native copy is not one of the hash-pinned RP2040 physical-34 EPRJ3 projects.")
        output_project=Path(binding.get("output_project","")).resolve(strict=False)
        expected_index=(expected_project/"RPI-RP2040-MINIMAL_R3-S1.eprj3").resolve()
        expected_files={item.get("path"):item.get("sha256") for item in binding.get("output_files",[])
            if isinstance(item,dict)}
        copied_files=record.get("original_hashes")
        if not isinstance(binding.get("output_files"),list) or not expected_files or len(expected_files)!=len(binding["output_files"]):
            raise DrawingError("RP2040 binding receipt file inventory is malformed or duplicated.")
        if not isinstance(copied_files,dict):
            raise DrawingError("Registered RP2040 copy file manifest is malformed.")
        for relative_path,expected_hash in expected_files.items():
            relative=Path(relative_path)
            if (not isinstance(relative_path,str) or relative.is_absolute() or ".." in relative.parts or
                    not re.fullmatch(r"[0-9a-f]{64}",expected_hash or "")):
                raise DrawingError("RP2040 bound EPRJ3 file manifest contains an unsafe path or digest.")
            original_file=self.safe(expected_project/relative)
            if (original_file.is_symlink() or getattr(original_file,"is_junction",lambda:False)() or
                    not original_file.is_file() or digest(original_file.read_bytes())!=expected_hash or
                    copied_files.get(relative_path)!=expected_hash):
                raise DrawingError("Bound RP2040 EPRJ3 source files differ from the registered import snapshot.")
        if (source_sha256!=RP2040_SOURCE_SCHEMATIC_SHA256 or registered_source.get("sha256")!=source_sha256 or
                registered_source.get("bytes")!=len(source_bytes) or output_project!=expected_project or
                binding.get("status")!="schematic_footprint_bindings_created" or
                binding.get("source_schematic_component_count")!=37 or binding.get("expected_physical_board_component_count")!=34 or
                binding.get("nonphysical_symbols_excluded_from_pcb")!=["PCB1","SBREV1","VARIANT1"] or
                not isinstance(copied_files,dict) or not isinstance(record.get("original_path"),str) or
                original_index!=expected_index or
                copied_files.get("RPI-RP2040-MINIMAL_R3-S1.eprj3")!=expected_files.get("RPI-RP2040-MINIMAL_R3-S1.eprj3") or
                copied_files.get("sch/RPI-RP2040-MINIMAL_R3-S1/RPI-RP2040-MINIMAL_R3-S1.esch2")!=
                    expected_files.get("sch/RPI-RP2040-MINIMAL_R3-S1/RPI-RP2040-MINIMAL_R3-S1.esch2")):
            raise DrawingError("RP2040 source/binding evidence does not match the registered exact challenge project.")
        tools_root=str(self.root/"tools")
        if tools_root not in sys.path:
            sys.path.insert(0,tools_root)
        try:
            from board_challenge import extract_kicad_schematic_connectivity
            source=extract_kicad_schematic_connectivity(source_path,component_references=["J1"])
        except Exception as exc:
            raise DrawingError("Pinned RP2040 schematic No-Connect evidence could not be parsed.") from exc
        source_markers=[(component.get("reference"),pin.get("number"))
            for component in source.get("components",[]) for pin in component.get("pins",[])
            if pin.get("no_connect") is True]
        j1_pins=[pin for component in source.get("components",[]) if component.get("reference")=="J1"
            for pin in component.get("pins",[]) if pin.get("number")=="4"]
        if (source.get("status")!="observed" or source.get("source_sha256")!=source_sha256 or
                source.get("component_count")!=1 or source.get("pin_entry_count")!=11 or
                source_markers!=[("J1","4")] or len(j1_pins)!=1 or j1_pins[0].get("status")!="explicit_no_connect" or
                j1_pins[0].get("net_id") is not None):
            raise DrawingError("Source parser did not confirm J1 pin 4 as the sole explicit No-Connect marker.")

        for prior_attempt in creations.glob(f"{creation_id}.no-connect-*.attempt.json"):
            prior_result=self.safe(prior_attempt.with_name(prior_attempt.name.replace(".attempt.json",".result.json")))
            if not prior_result.is_file():
                raise DrawingError("A prior No-Connect action has no terminal receipt; do not repeat it.")
            prior_attempt_record=self.load(prior_attempt)
            prior_result_record=self.load(prior_result)
            if (prior_attempt_record.get("copy_id")!=cid or prior_attempt_record.get("creation_id")!=creation_id or
                    prior_result_record.get("write_started") is not False or
                    prior_result_record.get("retry_allowed") is not True or
                    prior_result_record.get("status")!="precondition_failed_no_write"):
                raise DrawingError("This exact imported target already has a No-Connect attempt; inspect its receipt.")
        for prior_path in creations.glob(f"{creation_id}.no-connect-*.result.json"):
            prior=self.load(prior_path)
            if (prior.get("write_started") is not False or prior.get("retry_allowed") is not True or
                    prior.get("status")!="precondition_failed_no_write"):
                raise DrawingError("This exact imported target already has a No-Connect attempt; inspect its receipt.")
        attempt_id=uuid.uuid4().hex
        attempt_path=self.safe(creations/f"{creation_id}.no-connect-{attempt_id}.attempt.json")
        result_path=self.safe(creations/f"{creation_id}.no-connect-{attempt_id}.result.json")
        attempt={"attempt_id":attempt_id,"operation":"mark_rp2040_source_no_connect","status":"started",
            "retry_allowed":False,"copy_id":cid,"creation_id":creation_id,"project_uuid":project_uuid,
            "board_name":imported["board_name"],"pcb_uuid":imported["pcb_uuid"],
            "schematic_uuid":imported["schematic_uuid"],"source_board_name":imported["source_board_name"],
            "source_pcb_uuid":imported["source_pcb_uuid"],"source_schematic_uuid":imported["source_schematic_uuid"],
            "source_sha256":source_sha256,"designator":"J1","pin_number":"4"}
        self.write(attempt_path,attempt)
        action_args={"expected_project_uuid":project_uuid,"board_name":imported["board_name"],
            "pcb_uuid":imported["pcb_uuid"],"schematic_uuid":imported["schematic_uuid"],
            "page_uuid":creation_result.get("recovery_page_uuid"),"source_sha256":source_sha256,
            "attempt_id":attempt_id}
        if not action_args["page_uuid"]:
            # Recover only the exact newly created Board/page tuple through a read-only project inventory.
            inventory=self.client.invoke_script("inspect_project",record["session_id"],
                {"expected_project_uuid":project_uuid},backend="cli",timeout_seconds=40)
            observed=inventory.get("value") if isinstance(inventory,dict) else None
            matches=[board for board in observed.get("boards",[]) if isinstance(board,dict) and
                board.get("name")==imported["board_name"] and board.get("project_uuid")==project_uuid and
                (board.get("pcb") or {}).get("uuid")==imported["pcb_uuid"] and
                (board.get("schematic") or {}).get("uuid")==imported["schematic_uuid"]] if isinstance(observed,dict) else []
            pages=(matches[0].get("schematic") or {}).get("pages") if len(matches)==1 else None
            if (not isinstance(inventory,dict) or inventory.get("status")!="observed" or
                    not isinstance(observed,dict) or observed.get("ok") is not True or len(matches)!=1 or
                    not isinstance(pages,list) or len(pages)!=1 or not isinstance(pages[0].get("uuid"),str)):
                self.write(result_path,{**attempt,"status":"precondition_failed_no_write","write_started":False,
                    "retry_allowed":True,"reason":"Exact imported SCH page could not be recovered from the read-only project inventory."})
                return {"status":"precondition_failed_no_write","copy_id":cid,"creation_id":creation_id,
                    "result_path":result_path.relative_to(self.root).as_posix(),
                    "reason":"Exact imported SCH page could not be recovered."}
            action_args["page_uuid"]=pages[0]["uuid"]
        try:
            transport=self.client.invoke_script("mark_rp2040_source_no_connect",record["session_id"],
                action_args,backend="cli",timeout_seconds=180)
        except Exception as exc:
            result={**attempt,"status":"outcome_unknown","write_started":True,"retry_allowed":False,
                "error_type":type(exc).__name__,"reason":str(exc)[:400]}
            self.write(result_path,result)
            raise DrawingError("RP2040 No-Connect transfer outcome is unknown; preserve its receipt and do not repeat it.") from exc
        value=transport.get("value") if isinstance(transport,dict) else None
        if (isinstance(value,dict) and value.get("write_started") is False and value.get("retry_allowed") is True and
                value.get("status") in {"unsupported","rejected","target_mismatch","unavailable"}):
            result={**attempt,"status":"precondition_failed_no_write","write_started":False,"retry_allowed":True,
                "transport_status":transport.get("status"),"action_sha256":(transport.get("evidence") or {}).get("script_sha256"),
                "page_uuid":action_args["page_uuid"],"eda_result":value}
            self.write(result_path,result)
            return {"status":result["status"],"copy_id":cid,"creation_id":creation_id,
                "page_uuid":action_args["page_uuid"],"result_path":result_path.relative_to(self.root).as_posix(),
                "reason":value.get("reason")}
        successful=(isinstance(value,dict) and value.get("ok") is True and
            value.get("status") in {"source_verified_no_connect_marked","already_marked"} and
            value.get("attempt_id")==attempt_id and value.get("source_sha256")==source_sha256 and
            value.get("project_uuid")==project_uuid and value.get("board_name")==imported["board_name"] and
            value.get("pcb_uuid")==imported["pcb_uuid"] and value.get("schematic_uuid")==imported["schematic_uuid"] and
            value.get("page_uuid")==action_args["page_uuid"] and value.get("designator")=="J1" and
            value.get("pin_number")=="4" and value.get("after_no_connected") is True and
            value.get("retry_allowed") is False and re.fullmatch(r"[0-9a-f]{64}",value.get("connectivity_signature_sha256_before","")) and
            value.get("connectivity_signature_sha256_before")==value.get("connectivity_signature_sha256_after") and
            value.get("connectivity_signature_sha256_before")==imported.get("imported_schematic_connectivity_signature_sha256") and
            value.get("native_netlist_sha256_before")==imported.get("copied_schematic_native_netlist_sha256") and
            re.fullmatch(r"[0-9a-f]{64}",value.get("native_netlist_sha256_after","")) and
            re.fullmatch(r"[0-9a-f]{64}",value.get("source_page_sha256_before","")) and
            re.fullmatch(r"[0-9a-f]{64}",value.get("source_page_sha256_after","")))
        if not successful:
            result={**attempt,"status":"partial_or_unknown","write_started":True,"retry_allowed":False,
                "transport_status":transport.get("status") if isinstance(transport,dict) else None,
                "action_sha256":(transport.get("evidence") or {}).get("script_sha256") if isinstance(transport,dict) else None,
                "page_uuid":action_args["page_uuid"],"eda_result":value if isinstance(value,dict) else None}
            self.write(result_path,result)
            raise DrawingError("EDA did not confirm the source-verified J1 pin 4 No-Connect transfer; do not repeat it.")
        result={**attempt,"status":"source_no_connect_marked" if value.get("status")=="source_verified_no_connect_marked" else "already_marked",
            "write_started":value.get("write_started") is True,"retry_allowed":False,"page_uuid":action_args["page_uuid"],
            "action_sha256":(transport.get("evidence") or {}).get("script_sha256"),"eda_result":value}
        self.write(result_path,result)
        return {"status":result["status"],"copy_id":cid,"creation_id":creation_id,
            "project_uuid":project_uuid,"board_name":imported["board_name"],"pcb_uuid":imported["pcb_uuid"],
            "schematic_uuid":imported["schematic_uuid"],"page_uuid":action_args["page_uuid"],
            "source_sha256":source_sha256,"connectivity_signature_sha256":value.get("connectivity_signature_sha256_after"),
            "source_page_sha256_before":value.get("source_page_sha256_before"),
            "source_page_sha256_after":value.get("source_page_sha256_after"),
            "native_netlist_sha256_before":value.get("native_netlist_sha256_before"),
            "native_netlist_sha256_after":value.get("native_netlist_sha256_after"),
            "result_path":result_path.relative_to(self.root).as_posix()}

    def resume_rp2040_schematic_import_validation(self,copy_id,creation_id):
        """Validate an already imported/saved RP2040 Board without replaying importChanges."""
        cid=identity(copy_id)
        if not isinstance(creation_id,str) or not re.fullmatch(r"[0-9a-f]{32}",creation_id):
            raise DrawingError("Expected an exact locally generated schematic-import attempt ID.")
        record=self._copy_record(cid)
        if record.get("workspace_kind")!="native_copy" or not isinstance(record.get("project_uuid"),str):
            raise DrawingError("Import validation recovery requires the exact registered native project copy.")
        self.bound(record)
        creations=self.safe(self.base/"board-creations")
        creation_result_path=self.safe(creations/f"{creation_id}.result.json")
        if not creation_result_path.is_file():
            raise DrawingError("The exact schematic import result is absent.")
        creation_result=self.load(creation_result_path)
        imported=creation_result.get("import_checkpoint")
        if (creation_result.get("creation_id")!=creation_id or creation_result.get("copy_id")!=cid or
                creation_result.get("project_uuid")!=record["project_uuid"] or
                creation_result.get("status")!="validation_failed" or not isinstance(imported,dict) or
                imported.get("ok") is not True or imported.get("import_returned") is not True or
                imported.get("project_uuid")!=record["project_uuid"] or
                imported.get("expected_component_count")!=34 or imported.get("component_count")!=34 or
                imported.get("expected_schematic_component_count")!=37 or imported.get("expected_pin_count")!=202 or
                not all(isinstance(imported.get(key),str) and imported[key] for key in
                    ("board_name","pcb_uuid","schematic_uuid","source_board_name","source_pcb_uuid","source_schematic_uuid"))):
            raise DrawingError("Only the persisted successful 34-component RP2040 import checkpoint can resume G0 validation.")
        marker_results=[]
        for path in creations.glob(f"{creation_id}.no-connect-*.result.json"):
            value=self.load(path)
            if (value.get("copy_id")==cid and value.get("creation_id")==creation_id and
                    value.get("status") in {"source_no_connect_marked","already_marked"}):
                marker_results.append(value)
        if len(marker_results)!=1:
            raise DrawingError("Exact source-verified J1 pin 4 No-Connect evidence is absent or ambiguous.")
        marker_receipt=marker_results[0]
        transfer=marker_receipt.get("eda_result")
        if (not isinstance(transfer,dict) or transfer.get("ok") is not True or
                transfer.get("source_sha256")!=RP2040_SOURCE_SCHEMATIC_SHA256 or
                transfer.get("designator")!="J1" or transfer.get("pin_number")!="4" or
                transfer.get("after_no_connected") is not True or
                transfer.get("connectivity_signature_sha256_before")!=imported.get("imported_schematic_connectivity_signature_sha256") or
                transfer.get("connectivity_signature_sha256_after")!=imported.get("imported_schematic_connectivity_signature_sha256") or
                transfer.get("native_netlist_sha256_before")!=imported.get("copied_schematic_native_netlist_sha256")):
            raise DrawingError("Source No-Connect receipt does not bind to the saved import checkpoint.")

        baseline_path=self.safe(self.root/creation_result.get("baseline_path", ""))
        if not baseline_path.is_file():
            raise DrawingError("The pre-import Board/SCH inventory receipt is absent.")
        baseline=self.load(baseline_path)
        captured=baseline.get("source_schematic_native_netlist",{})
        relative_netlist=captured.get("path") if isinstance(captured,dict) else None
        if not isinstance(relative_netlist,str) or not relative_netlist:
            raise DrawingError("The hash-bound pre-import native schematic netlist path is absent.")
        netlist_path=self.safe(self.root/relative_netlist)
        if not netlist_path.is_file():
            raise DrawingError("The hash-bound pre-import native schematic netlist artifact is absent.")
        netlist_bytes=netlist_path.read_bytes()
        if digest(netlist_bytes)!=captured.get("sha256") or len(netlist_bytes)!=captured.get("bytes"):
            raise DrawingError("The pre-import native schematic netlist artifact changed after the original attempt.")
        try:
            source_netlist=json.loads(netlist_bytes.decode("utf-8"))
        except (UnicodeDecodeError,json.JSONDecodeError) as exc:
            raise DrawingError("The saved pre-import schematic netlist is not valid UTF-8 JSON.") from exc
        source_signature=native_schematic_connectivity_signature(source_netlist)
        if (source_signature.get("project_uuid")!=record["project_uuid"] or
                source_signature.get("component_count")!=37 or source_signature.get("pin_count")!=202 or
                source_signature.get("sha256")!=imported.get("imported_schematic_connectivity_signature_sha256")):
            raise DrawingError("Pre-import schematic connectivity no longer matches the exact 37/202 import signature.")

        for prior_path in creations.glob(f"{creation_id}.validation-resume-*.attempt.json"):
            prior=self.load(prior_path)
            prior_result=self.safe(prior_path.with_name(prior_path.name.replace(".attempt.json",".result.json")))
            if (prior.get("copy_id")==cid and prior.get("creation_id")==creation_id and
                    not prior_result.is_file()):
                raise DrawingError("A prior Board validation resume has an incomplete receipt; inspect it before continuing.")
            if prior_result.is_file() and self.load(prior_result).get("status")=="g0_complete":
                return self.load(prior_result)
        resume_id=uuid.uuid4().hex
        attempt_path=self.safe(creations/f"{creation_id}.validation-resume-{resume_id}.attempt.json")
        result_path=self.safe(creations/f"{creation_id}.validation-resume-{resume_id}.result.json")
        attempt={"resume_id":resume_id,"operation":"resume_rp2040_schematic_import_validation",
            "status":"started","retry_allowed":False,"copy_id":cid,"creation_id":creation_id,
            "project_uuid":record["project_uuid"],"target_board_name":imported["board_name"],
            "target_pcb_uuid":imported["pcb_uuid"],"target_schematic_uuid":imported["schematic_uuid"],
            "source_connectivity_signature_sha256":source_signature["sha256"],
            "source_no_connect_result_path":marker_receipt.get("result_path")}
        self.write(attempt_path,attempt)
        value=dict(imported)
        value["source_verified_no_connect_transfer"]=transfer
        evidence_path=self.safe(creations/f"{creation_id}.validation-resume-{resume_id}.g0.json")
        try:
            completed=self._validate_created_import(record,creation_id,value,source_netlist,source_signature,
                baseline.get("sha256"),evidence_path)
            record.update({"layout_board_name":imported["board_name"],"layout_pcb_uuid":imported["pcb_uuid"],
                "layout_schematic_uuid":imported["schematic_uuid"],"layout_mode":"schematic-derived",
                "schematic_linked_devices":True,"layout_ready_for_placement":False,
                "g0_source_import_validation":"pass"})
            copy_path=self.safe(self.base/"copies"/f"{cid}.json")
            self.rewrite(copy_path,record)
            cleanup_path=self.safe(creations/f"{cid}.cleanup-documents.json")
            cleanup={"copy_id":cid,"project_uuid":record["project_uuid"],
                "source":{"board_name":record.get("source_board_name"),"pcb_uuid":record.get("source_pcb_uuid"),
                    "schematic_uuid":record.get("source_schematic_uuid")},"documents":[],"cleanup_verified":False}
            if cleanup_path.is_file():
                old=self.load(cleanup_path)
                if old.get("copy_id")!=cid or old.get("project_uuid")!=record["project_uuid"] or not isinstance(old.get("documents"),list):
                    raise DrawingError("Native copy derived-document cleanup registry is malformed.")
                cleanup=old
            matches=[item for item in cleanup["documents"] if isinstance(item,dict) and
                item.get("pcb_uuid")==imported["pcb_uuid"]]
            if matches and (len(matches)!=1 or matches[0].get("board_name")!=imported["board_name"] or
                            matches[0].get("schematic_uuid")!=imported["schematic_uuid"]):
                raise DrawingError("Derived imported Board conflicts with the native-copy cleanup registry.")
            if not matches:
                cleanup["documents"].append({"board_name":imported["board_name"],"pcb_uuid":imported["pcb_uuid"],
                    "schematic_uuid":imported["schematic_uuid"],"creation_id":creation_id,
                    "status":"derived_g0_verified_requires_explicit_cleanup"})
            self.rewrite(cleanup_path,cleanup) if cleanup_path.exists() else self.write(cleanup_path,cleanup)
            evidence_path_for_g0=self.safe(self.root/completed["evidence_path"])
            evidence=self.load(evidence_path_for_g0)
            if (evidence.get("creation_id")!=creation_id or evidence.get("copy_id")!=cid or
                    evidence.get("layout_pcb_uuid")!=imported["pcb_uuid"] or
                    evidence.get("g0_acceptance_status")!="pending_independent_reopen"):
                raise DrawingError("G0 evidence does not bind to this saved schematic import attempt.")
            reopen=self._verify_saved_board_in_fresh_session(record,creation_id,imported["board_name"],
                imported["pcb_uuid"],imported["schematic_uuid"],completed["library_validation"])
            if reopen.get("reopen_validation",{}).get("comparison_status")!="pass":
                raise DrawingError("Independent native project reopen did not pass the exact G0 comparison.")
            evidence.update({"g0_acceptance_status":"pass","independent_project_reopen":True,
                "independent_reopen_report_path":reopen["final_report_path"],
                "independent_reopen_report_sha256":reopen["final_report_sha256"],
                "source_verified_no_connect_transfer":marker_receipt.get("result_path"),
                "native_schematic_netlist_sha256_before_marker":transfer.get("native_netlist_sha256_before"),
                "native_schematic_netlist_sha256_after_marker":transfer.get("native_netlist_sha256_after")})
            self.rewrite(evidence_path_for_g0,evidence)
            final={**attempt,"status":"g0_complete","retry_allowed":False,
                "g0_evidence_path":evidence_path_for_g0.relative_to(self.root).as_posix(),
                "g0_evidence_sha256":digest(evidence_path_for_g0.read_bytes()),
                "verification_report_path":reopen["final_report_path"],
                "verification_report_sha256":reopen["final_report_sha256"],
                "same_session_comparison":completed["validation"].get("comparison_status"),
                "independent_reopen_comparison":reopen["reopen_validation"].get("comparison_status"),
                "counts":completed["validation"].get("counts"),
                "no_connect_transfer_result_path":marker_receipt.get("result_path"),
                "native_netlist_sha256_before_marker":transfer.get("native_netlist_sha256_before"),
                "native_netlist_sha256_after_marker":transfer.get("native_netlist_sha256_after"),
                "connectivity_signature_sha256":source_signature["sha256"]}
            self.write(result_path,final)
            return {key:value for key,value in final.items() if key not in {"session_id","import_checkpoint"}}
        except Exception as exc:
            failure={**attempt,"status":"validation_failed","retry_allowed":False,
                "g0_evidence_path":evidence_path.relative_to(self.root).as_posix() if evidence_path.exists() else None,
                "error_type":type(exc).__name__,"reason":str(exc)[:400]}
            self.write(result_path,failure)
            if isinstance(exc,DrawingError):
                raise
            raise DrawingError("G0 resume validation failed after the already completed import. Do not replay importChanges.") from exc

    def recover_schematic_import_attempt(self,copy_id,creation_id):
        """Identify objects from an uncertain import by comparing a persisted pre-write Board inventory."""
        cid=identity(copy_id)
        if not isinstance(creation_id,str) or not re.fullmatch(r"[0-9a-f]{32}",creation_id):
            raise DrawingError("Expected an exact locally generated schematic-import attempt ID.")
        record=self._copy_record(cid)
        if record.get("workspace_kind") not in {"gui_test_copy","imported_reference_project","native_copy"}:
            raise DrawingError("Timeout recovery requires a registered isolated native project copy.")
        root=self.safe(self.base/"board-creations")
        attempt_path=self.safe(root/f"{creation_id}.attempt.json")
        result_path=self.safe(root/f"{creation_id}.result.json")
        if not attempt_path.is_file() or not result_path.is_file():
            raise DrawingError("The exact import attempt and uncertain result must both be persisted before recovery.")
        attempt=self.load(attempt_path);prior=self.load(result_path)
        if (attempt.get("creation_id")!=creation_id or attempt.get("copy_id")!=cid or
                attempt.get("project_uuid")!=record.get("project_uuid") or
                prior.get("creation_id")!=creation_id or prior.get("copy_id")!=cid or
                prior.get("project_uuid")!=record.get("project_uuid")):
            raise DrawingError("The attempt, result, and managed copy identities do not agree.")
        transport_outcome_unknown=(prior.get("status")=="import_checkpoint_failed" and (
            prior.get("transport_status") in {"unsupported","timeout","unknown","unavailable"} or
            (prior.get("transport_status")=="error" and prior.get("import_returned") is False and
             all(isinstance(prior.get(key),str) and prior[key] for key in
                 ("layout_board_name","layout_pcb_uuid","layout_schematic_uuid")))))
        if (prior.get("status") not in {"timeout","unknown","recovery_required","unavailable"} and
                prior.get("outcome_unknown") is not True and not transport_outcome_unknown):
            raise DrawingError("Only an explicitly uncertain import attempt can use timeout recovery.")
        baseline_path=attempt.get("baseline_path")
        baseline_sha=attempt.get("baseline_sha256")
        if not isinstance(baseline_path,str) or not isinstance(baseline_sha,str) or not re.fullmatch(r"[0-9a-f]{64}",baseline_sha):
            recovery={"creation_id":creation_id,"copy_id":cid,"project_uuid":record["project_uuid"],
                "status":"recovery_not_possible","reason":"The uncertain attempt has no persisted pre-import Board inventory.",
                "original_result_status":prior.get("status"),"import_replayed":False}
            recovery_path=self.safe(root/f"{creation_id}.recovery.result.json")
            self.write(recovery_path,recovery) if not recovery_path.exists() else None
            raise DrawingError("This uncertain attempt predates the Board inventory baseline; no import was repeated.")
        baseline_path=self.safe(Path(baseline_path))
        if not baseline_path.is_file():raise DrawingError("The exact pre-import Board inventory artifact is missing.")
        baseline=self.load(baseline_path)
        unsigned={key:value for key,value in baseline.items() if key!="sha256"}
        raw=json.dumps(unsigned,ensure_ascii=False,sort_keys=True,separators=(",", ":")).encode("utf-8")
        if (baseline.get("sha256")!=baseline_sha or digest(raw)!=baseline_sha or
                baseline.get("creation_id")!=creation_id or baseline.get("copy_id")!=cid or
                baseline.get("project_uuid")!=record.get("project_uuid")):
            raise DrawingError("Pre-import Board inventory identity or SHA-256 is invalid.")
        source_capture=baseline.get("source_schematic_native_netlist")
        source_netlist_file=self.safe(Path(source_capture["path"])) if isinstance(source_capture,dict) and isinstance(source_capture.get("path"),str) else None
        if (not isinstance(source_capture,dict) or not source_netlist_file or
                not source_netlist_file.is_file() or source_netlist_file.is_symlink() or
                digest(source_netlist_file.read_bytes())!=source_capture.get("sha256")):
            recovery={"creation_id":creation_id,"copy_id":cid,"project_uuid":record["project_uuid"],
                "status":"recovery_not_possible","reason":"The saved source schematic native-netlist fingerprint is absent or corrupt.",
                "original_result_status":prior.get("status"),"baseline_sha256":baseline_sha,"import_replayed":False}
            recovery_path=self.safe(root/f"{creation_id}.recovery.result.json")
            self.write(recovery_path,recovery) if not recovery_path.exists() else self.rewrite(recovery_path,recovery)
            raise DrawingError("Timeout recovery lacks an intact source-connectivity fingerprint; no import was repeated.")
        source_netlist=json.loads(source_netlist_file.read_text(encoding="utf-8"))
        source_signature=native_schematic_connectivity_signature(source_netlist)
        if source_signature!=source_capture.get("connectivity_signature"):
            raise DrawingError("Saved source schematic connectivity fingerprint does not match its baseline metadata.")
        session_id=record.get("session_id")
        sessions=self.client.list_sessions()
        live=[item for item in sessions.get("sessions",[]) if isinstance(item,dict) and
              item.get("session_id")==session_id and item.get("backend")=="cli" and item.get("status")=="alive"]
        if len(live)!=1:
            recovery={"creation_id":creation_id,"copy_id":cid,"project_uuid":record["project_uuid"],
                "session_id":session_id,"status":"session_unavailable","import_replayed":False,
                "baseline_sha256":baseline_sha,"next_step":"Open the registered project in a new EDA session, then run recovery again."}
            recovery_path=self.safe(root/f"{creation_id}.recovery.result.json")
            self.write(recovery_path,recovery) if not recovery_path.exists() else self.rewrite(recovery_path,recovery)
            raise DrawingError("The recorded EDA session is unavailable; timeout recovery did not invoke schematic import.")
        self.bound(record)
        observed=self.client.invoke_script("inspect_project",session_id,{
            "expected_project_uuid":record["project_uuid"]},backend="cli",timeout_seconds=30)
        current=observed.get("value")
        if (not isinstance(current,dict) or current.get("ok") is not True or
                current.get("project",{}).get("uuid")!=record["project_uuid"] or
                not isinstance(current.get("boards"),list)):
            recovery={"creation_id":creation_id,"copy_id":cid,"project_uuid":record["project_uuid"],
                "session_id":session_id,"status":"project_tree_unavailable","import_replayed":False,
                "baseline_sha256":baseline_sha,"inspection":observed}
            recovery_path=self.safe(root/f"{creation_id}.recovery.result.json")
            self.write(recovery_path,recovery) if not recovery_path.exists() else self.rewrite(recovery_path,recovery)
            raise DrawingError("The project Board tree could not be reread after the uncertain attempt.")
        before={(item.get("name"),item.get("pcb_uuid"),item.get("schematic_uuid"))
                for item in baseline.get("boards",[]) if isinstance(item,dict)}
        before_pcb_ids={item.get("uuid") for item in baseline.get("pcb_documents",[]) if isinstance(item,dict)}
        before_schematic_ids={item.get("uuid") for item in baseline.get("schematic_documents",[]) if isinstance(item,dict)}
        current_pcbs=current.get("pcbs") if isinstance(current.get("pcbs"),list) else []
        current_schematics=current.get("schematics") if isinstance(current.get("schematics"),list) else []
        new_pcb_documents=[item for item in current_pcbs if isinstance(item,dict) and item.get("uuid") not in before_pcb_ids]
        new_schematic_documents=[item for item in current_schematics if isinstance(item,dict) and item.get("uuid") not in before_schematic_ids]
        now=[]
        for board in current["boards"]:
            if not isinstance(board,dict):continue
            row=(board.get("name"),(board.get("pcb") or {}).get("uuid"),
                 (board.get("schematic") or {}).get("uuid"))
            if row not in before:now.append({"name":row[0],"pcb_uuid":row[1],"schematic_uuid":row[2],
                "schematic_pages":((board.get("schematic") or {}).get("pages") or [])})
        exact=[item for item in now if isinstance(item.get("name"),str) and item.get("name") and
               isinstance(item.get("pcb_uuid"),str) and item.get("pcb_uuid") and
               isinstance(item.get("schematic_uuid"),str) and item.get("schematic_uuid") and
               item.get("pcb_uuid")!=attempt.get("source_pcb_uuid") and
               item.get("schematic_uuid")!=attempt.get("schematic_uuid")]
        attributed=[]
        for item in exact[:16]:
            page_rows=item.get("schematic_pages")
            if not isinstance(page_rows,list) or not page_rows or not isinstance(page_rows[0],dict) or not page_rows[0].get("uuid"):
                attributed.append({**item,"attribution_status":"schematic_page_missing"});continue
            page_uuid=page_rows[0]["uuid"]
            page_open=self.client.invoke_script("open_project_schematic_page",session_id,{
                "expected_project_uuid":record["project_uuid"],"board_name":item["name"],
                "pcb_uuid":item["pcb_uuid"],"schematic_uuid":item["schematic_uuid"],
                "page_uuid":page_uuid},backend="cli",timeout_seconds=40)
            page_value=page_open.get("value")
            if not isinstance(page_value,dict) or page_value.get("ok") is not True:
                attributed.append({**item,"attribution_status":"page_open_failed","page_open":page_open});continue
            snapshot_root=self.safe(self.root/"local"/"eda-snapshots")
            snapshot_root.mkdir(parents=True,exist_ok=True)
            netlist_path=self.safe(snapshot_root/f"g0-recovery-{creation_id}-{uuid.uuid4().hex}.netlist.json")
            capture=self.client.invoke_script("export_connectivity",session_id,{
                "expected_project_uuid":record["project_uuid"],"expected_document_uuid":page_uuid,
                "pcb_uuid":item["pcb_uuid"],"component_offset":0,"limit":1,"pad_offset":0,
                "artifact_path":netlist_path.as_posix()},backend="cli",timeout_seconds=45)
            capture_value=capture.get("value")
            native=capture_value.get("native_netlist") if isinstance(capture_value,dict) else None
            if (not isinstance(capture_value,dict) or capture_value.get("ok") is not True or
                    capture_value.get("kind")!="schematic" or not isinstance(native,dict) or
                    not netlist_path.is_file() or netlist_path.is_symlink() or
                    digest(netlist_path.read_bytes())!=native.get("sha256")):
                attributed.append({**item,"attribution_status":"netlist_capture_failed",
                    "capture_status":capture.get("status"),"capture_reason":capture.get("reason")});continue
            candidate_signature=native_schematic_connectivity_signature(json.loads(netlist_path.read_text(encoding="utf-8")))
            attributed.append({**item,"attribution_status":"matched_source_schematic" if candidate_signature==source_signature else "different_schematic",
                "captured_page_uuid":page_uuid,"native_netlist_sha256":native.get("sha256"),
                "connectivity_signature":candidate_signature,"source_connectivity_signature_sha256":source_signature.get("sha256"),
                "netlist_artifact":netlist_path.relative_to(self.root).as_posix()})
        pcb_restore=self.client.invoke_script("open_project_pcb",session_id,{
            "expected_project_uuid":record["project_uuid"],"pcb_uuid":attempt["source_pcb_uuid"]},backend="cli",timeout_seconds=40)
        pcb_restore_value=pcb_restore.get("value")
        pcb_focus_restored=isinstance(pcb_restore_value,dict) and pcb_restore_value.get("ok") is True and \
            pcb_restore_value.get("pcb_uuid")==attempt["source_pcb_uuid"]
        matching=[item for item in attributed if item.get("attribution_status")=="matched_source_schematic"]
        recovery={"format":"JLCEDA G0 uncertain import recovery v1","creation_id":creation_id,
            "copy_id":cid,"project_uuid":record["project_uuid"],"session_id":session_id,
            "status":"no_new_board" if len(exact)==0 else "no_matching_source_schematic" if not matching else
                "ambiguous_new_boards" if len(matching)!=1 else "new_board_identified",
            "import_replayed":False,"baseline_sha256":baseline_sha,
            "current_project_board_count":len(current["boards"]),"new_board_count":len(now),
            "source_connectivity_signature":source_signature,"candidate_board_attribution":attributed[:16],
            "pcb_focus_restored":pcb_focus_restored,
            "new_pcb_documents":new_pcb_documents[:32],"new_schematic_documents":new_schematic_documents[:32],
            "inspection_action_sha256":(observed.get("evidence") or {}).get("script_sha256"),
            "captured_at_utc":current.get("captured_at_utc")}
        recovery_path=self.safe(root/f"{creation_id}.recovery.result.json")
        self.write(recovery_path,recovery) if not recovery_path.exists() else self.rewrite(recovery_path,recovery)
        if len(matching)!=1:
            raise DrawingError("The pre/post Board tree and copied SCH native connectivity do not identify exactly one new target. Import was not replayed.")
        identified=matching[0]
        if record.get("workspace_kind")=="gui_test_copy":
            cleanup_path=self._register_derived_test_board(cid,record["project_uuid"],identified["name"],
                identified["pcb_uuid"],identified["schematic_uuid"],creation_id=creation_id,
                status="timeout_recovered_identity",reason="Identified by pre/post Board inventory. Schematic import was not replayed.")
            recovery["cleanup_registry"]=cleanup_path.relative_to(self.root).as_posix()
        elif record.get("workspace_kind")=="native_copy":
            record.update({"recovered_layout_board_name":identified["name"],
                "recovered_layout_pcb_uuid":identified["pcb_uuid"],
                "recovered_layout_schematic_uuid":identified["schematic_uuid"],
                "recovered_layout_connectivity_signature_sha256":identified["connectivity_signature"].get("sha256"),
                "recovered_layout_status":"identified_timeout_attempt_requires_full_validation"})
            copy_path=self.safe(self.base/"copies"/f"{cid}.json")
            self.rewrite(copy_path,record)
            recovery["native_copy_record_path"]=copy_path.relative_to(self.root).as_posix()
        else:
            reference_path=self.safe(self.base/"references"/f"{cid}.json")
            if not reference_path.is_file():raise DrawingError("The registered reference project record is missing.")
            reference=self.load(reference_path)
            if reference.get("copy_id")!=cid or reference.get("project_uuid")!=record.get("project_uuid"):
                raise DrawingError("The registered reference project identity changed during timeout recovery.")
            reference.update({"recovered_layout_board_name":identified["name"],
                "recovered_layout_pcb_uuid":identified["pcb_uuid"],
                "recovered_layout_schematic_uuid":identified["schematic_uuid"],
                "recovered_layout_connectivity_signature_sha256":identified["connectivity_signature"].get("sha256"),
                "recovered_layout_status":"identified_timeout_attempt_requires_full_validation"})
            self.rewrite(reference_path,reference)
            recovery["reference_record_path"]=reference_path.relative_to(self.root).as_posix()
        recovery.update({"status":"new_board_identified","identified_board":{key:identified.get(key) for key in
            ("name","pcb_uuid","schematic_uuid","captured_page_uuid","native_netlist_sha256","connectivity_signature")}})
        self.rewrite(recovery_path,recovery)
        return recovery

    def initialize_copy_layout_board(self,copy_id,source_board_name,source_pcb_uuid,source_schematic_uuid,
                                     layout_board_name,layout_schematic_uuid,layout_pcb_uuid=None):
        cid=identity(copy_id);record=self._copy_record(cid)
        if record.get("workspace_kind")!="gui_test_copy":
            raise DrawingError("This path requires the exact registered test Board clone as its source.")
        expected=(record.get("copy_board_name"),record.get("pcb_uuid"),record.get("schematic_uuid"))
        if (expected!=(source_board_name,source_pcb_uuid,source_schematic_uuid) or
                layout_pcb_uuid is not None and (not isinstance(layout_pcb_uuid,str) or not layout_pcb_uuid or layout_pcb_uuid==source_pcb_uuid)):
            raise DrawingError("Source or target layout identities differ from the registered test-copy contract.")
        if layout_pcb_uuid is not None:self._require_registered_test_pcb(record,layout_pcb_uuid)
        return self.initialize_layout_board(cid,source_board_name,source_pcb_uuid,source_schematic_uuid,
            layout_board_name,layout_schematic_uuid,layout_pcb_uuid=layout_pcb_uuid)

    def initialize_layout_board(self,copy_id,source_board_name,source_pcb_uuid,source_schematic_uuid,
                                layout_board_name,layout_schematic_uuid,layout_pcb_uuid=None,session_id=None):
        cid=identity(copy_id);record=self._copy_record(cid)
        project_uuid=record.get("project_uuid")
        workspace_kind=record.get("workspace_kind")
        if workspace_kind not in {"imported_reference_project","gui_test_copy"}:
            raise DrawingError("Fresh schematic import requires a registered reference project or isolated GUI test copy.")
        if workspace_kind=="gui_test_copy":
            expected_source=(record.get("copy_board_name"),record.get("pcb_uuid"),record.get("schematic_uuid"))
        else:
            expected_source=(record.get("source_board_name"),record.get("source_pcb_uuid"),record.get("source_schematic_uuid"))
        if (expected_source!=(source_board_name,source_pcb_uuid,source_schematic_uuid) or
                (layout_pcb_uuid is not None and
                 (not isinstance(layout_pcb_uuid,str) or not layout_pcb_uuid or layout_pcb_uuid==source_pcb_uuid)) or
                not isinstance(layout_schematic_uuid,str) or not layout_schematic_uuid):
            raise DrawingError("Layout Board identities do not match the registered source and PCB copy.")
        layout_recovery_signature=None
        recovery_receipt_sha256=None
        if workspace_kind=="gui_test_copy" and layout_pcb_uuid is not None:
            registry_path=self.safe(self.base/"board-creations"/f"{cid}.cleanup-documents.json")
            if not registry_path.is_file():
                raise DrawingError("The existing layout PCB is not registered as a derived test document.")
            registry=self.load(registry_path)
            matches=[item for item in registry.get("documents",[]) if isinstance(item,dict) and
                     item.get("board_name")==layout_board_name and item.get("pcb_uuid")==layout_pcb_uuid and
                     item.get("schematic_uuid")==layout_schematic_uuid]
            if registry.get("copy_id")!=cid or registry.get("project_uuid")!=record.get("project_uuid") or len(matches)!=1:
                raise DrawingError("The layout PCB is not the exact derived test document registered for recovery.")
            prior_creation_id=matches[0].get("creation_id")
            if matches[0].get("status")=="timeout_recovered_identity":
                if not isinstance(prior_creation_id,str) or not re.fullmatch(r"[0-9a-f]{32}",prior_creation_id):
                    raise DrawingError("Recovered layout PCB lacks an exact original-creation identity.")
                recovery_path=self.safe(self.base/"board-creations"/f"{prior_creation_id}.recovery.result.json")
                if not recovery_path.is_file():
                    raise DrawingError("Recovered layout PCB has no persisted connectivity attribution receipt.")
                recovery=self.load(recovery_path)
                identified=recovery.get("identified_board",{})
                signature=identified.get("connectivity_signature",{}) if isinstance(identified,dict) else {}
                if (recovery.get("status")!="new_board_identified" or recovery.get("import_replayed") is not False or
                        recovery.get("copy_id")!=cid or recovery.get("project_uuid")!=project_uuid or
                        identified.get("name")!=layout_board_name or identified.get("pcb_uuid")!=layout_pcb_uuid or
                        identified.get("schematic_uuid")!=layout_schematic_uuid or
                        signature.get("project_uuid")!=project_uuid or
                        type(signature.get("component_count")) is not int or
                        type(signature.get("pin_count")) is not int or
                        not re.fullmatch(r"[0-9a-f]{64}",signature.get("sha256",""))):
                    raise DrawingError("Recovered Board connectivity attribution does not match the exact layout target.")
                layout_recovery_signature=signature
                recovery_receipt_sha256=digest(recovery_path.read_bytes())
        if session_id is not None:
            if not isinstance(session_id,str) or not session_id:raise DrawingError("An exact native CLI session is required.")
            sessions=self.client.list_sessions().get("sessions",[])
            live=[item for item in sessions if item.get("session_id")==session_id and
                  item.get("backend")=="cli" and item.get("status")=="alive"]
            if len(live)!=1:raise DrawingError("The supplied native CLI session is not exactly one live session.")
        recovery_id=uuid.uuid4().hex
        root=self.safe(self.base/"board-creations");root.mkdir(parents=True,exist_ok=True)
        attempt=self.safe(root/f"{recovery_id}.attempt.json")
        result_path=self.safe(root/f"{recovery_id}.result.json")
        attempt_record={"recovery_id":recovery_id,"operation":"initialize_layout_board","status":"started",
            "copy_id":cid,"project_uuid":project_uuid,"source_board_name":source_board_name,
            "source_pcb_uuid":source_pcb_uuid,"source_schematic_uuid":source_schematic_uuid,
            "layout_board_name":layout_board_name,"layout_schematic_uuid":layout_schematic_uuid,
            "layout_pcb_uuid":layout_pcb_uuid}
        if layout_recovery_signature is not None:
            attempt_record.update({"connectivity_signature":layout_recovery_signature,
                "recovered_creation_id":prior_creation_id,
                "recovery_receipt_sha256":recovery_receipt_sha256})
        self.write(attempt,attempt_record)
        try:
            action_args={
            "expected_project_uuid":project_uuid,"source_board_name":source_board_name,"source_pcb_uuid":source_pcb_uuid,
                "source_schematic_uuid":source_schematic_uuid,"layout_board_name":layout_board_name,
                "layout_schematic_uuid":layout_schematic_uuid}
            if layout_pcb_uuid is not None:
                action_args["layout_pcb_uuid"]=layout_pcb_uuid
            if layout_recovery_signature is not None:
                action_args.update({
                    "expected_component_count":layout_recovery_signature["component_count"],
                    "expected_pin_count":layout_recovery_signature["pin_count"],
                    "expected_connectivity_signature_sha256":layout_recovery_signature["sha256"],
                })
                if workspace_kind=="gui_test_copy":
                    registry_path=self.safe(self.base/"board-creations"/f"{cid}.cleanup-documents.json")
                    if not registry_path.is_file():
                        raise DrawingError("Recovered layout PCB has no persisted Board cleanup registry.")
                    registry=self.load(registry_path)
                    matches=[item for item in registry.get("documents",[]) if isinstance(item,dict) and
                        item.get("board_name")==layout_board_name and item.get("pcb_uuid")==layout_pcb_uuid and
                        item.get("schematic_uuid")==layout_schematic_uuid]
                    if registry.get("copy_id")!=cid or registry.get("project_uuid")!=project_uuid or len(matches)!=1:
                        raise DrawingError("Recovered layout PCB identity is absent or ambiguous in the cleanup registry.")
                    creation_id=matches[0].get("creation_id")
                    if not isinstance(creation_id,str) or not re.fullmatch(r"[0-9a-f]{32}",creation_id):
                        raise DrawingError("Recovered layout PCB lacks an exact Board-creation receipt identity.")
                    recovery_path=self.safe(self.base/"board-creations"/f"{creation_id}.recovery.result.json")
                    if not recovery_path.is_file():
                        raise DrawingError("Recovered layout PCB has no persisted connectivity attribution receipt.")
                    recovery=self.load(recovery_path)
                    identified=recovery.get("identified_board",{})
                    signature=identified.get("connectivity_signature",{}) if isinstance(identified,dict) else {}
                    if (recovery.get("status")!="new_board_identified" or recovery.get("import_replayed") is not False or
                            recovery.get("copy_id")!=cid or recovery.get("project_uuid")!=project_uuid or
                            identified.get("name")!=layout_board_name or identified.get("pcb_uuid")!=layout_pcb_uuid or
                            identified.get("schematic_uuid")!=layout_schematic_uuid or
                            signature.get("project_uuid")!=project_uuid or
                            type(signature.get("component_count")) is not int or
                            type(signature.get("pin_count")) is not int or
                            not re.fullmatch(r"[0-9a-f]{64}",signature.get("sha256",""))):
                        raise DrawingError("Recovered Board connectivity attribution does not match the exact layout target.")
                    action_args.update({
                        "expected_component_count":signature["component_count"],
                        "expected_pin_count":signature["pin_count"],
                        "expected_connectivity_signature_sha256":signature["sha256"],
                    })
                    attempt_record={**attempt_record,"recovered_creation_id":creation_id,
                        "connectivity_signature":signature,"recovery_receipt_sha256":digest(recovery_path.read_bytes())}
                    self.rewrite(attempt,attempt_record)
            action_record=record if session_id is None else {**record,"session_id":session_id}
            transport=self.client.invoke_script("initialize_layout_board",action_record["session_id"],
                action_args,backend="cli")
            value=transport.get("value")
            if not isinstance(value,dict):
                value={"ok":False,"status":transport.get("status"),
                       "reason":transport.get("reason") or "Fixed layout initialization returned no structured result."}
            result={**value,"recovery_id":recovery_id,"copy_id":cid,"layout_pcb_uuid":value.get("layout_pcb_uuid",layout_pcb_uuid)}
            self.write(result_path,result)
            if result.get("ok") is not True:
                if (workspace_kind=="gui_test_copy" and
                        all(isinstance(result.get(key),str) and result.get(key) for key in
                            ("layout_board_name","layout_pcb_uuid","layout_schematic_uuid"))):
                    self._register_derived_test_board(cid,project_uuid,result["layout_board_name"],
                        result["layout_pcb_uuid"],result["layout_schematic_uuid"],recovery_id=recovery_id,
                        status=result.get("status"),reason=result.get("reason"))
                raise DrawingError("Fresh Board initialization did not pass: "+str(result.get("reason")))
            if (result.get("source_board_still_present") is not True or
                    result.get("source_board_association_unchanged") is not True or
                    result.get("layout_copied") is not False or result.get("layout_ready_for_placement") is not True):
                raise DrawingError("Fresh Board verification did not prove source preservation and independent placement geometry.")
            if workspace_kind=="imported_reference_project":
                record.update({"pcb_uuid":result["layout_pcb_uuid"],"layout_board_name":layout_board_name,
                    "layout_schematic_uuid":layout_schematic_uuid,"layout_ready_for_placement":True,
                    "layout_mode":"schematic-derived","schematic_linked_devices":True,
                    "source_board_still_present":True,
                    "source_board_association_intact":result.get("source_board_association_intact") is True,
                    "source_board_association_unchanged":True,
                    "fresh_board_metrics":{key:result.get(key) for key in ("component_count","net_count","existing_track_count","existing_via_count","existing_outline_count")}})
                if session_id is not None:record["session_id"]=session_id
                self.rewrite(self.base/"references"/f"{cid}.json",record)
            elif workspace_kind=="gui_test_copy":
                self._register_derived_test_board(cid,project_uuid,layout_board_name,
                    result["layout_pcb_uuid"],layout_schematic_uuid,recovery_id=recovery_id,
                    status=result.get("status"))
            else:
                registry_path=self.safe(root/f"{cid}.cleanup-documents.json")
                registry=self.load(registry_path) if registry_path.is_file() else {
                    "copy_id":cid,"project_uuid":project_uuid,"documents":[]}
                documents=registry.get("documents")
                if not isinstance(documents,list):raise DrawingError("Test-document cleanup registry is malformed.")
                entry={"board_name":layout_board_name,"pcb_uuid":result["layout_pcb_uuid"],
                    "schematic_uuid":layout_schematic_uuid,"recovery_id":recovery_id}
                if entry not in documents:documents.append(entry)
                self.rewrite(registry_path,registry) if registry_path.is_file() else self.write(registry_path,registry)
            return result
        except Exception as exc:
            if not result_path.exists():
                self.write(result_path,{"status":"recovery_required","recovery_id":recovery_id,"copy_id":cid,
                    "project_uuid":project_uuid,"source_board_name":source_board_name,"source_pcb_uuid":source_pcb_uuid,
                    "source_schematic_uuid":source_schematic_uuid,"layout_board_name":layout_board_name,
                    "layout_schematic_uuid":layout_schematic_uuid,"layout_pcb_uuid":layout_pcb_uuid,
                    "error_type":type(exc).__name__,"reason":str(exc)[:400]})
            if isinstance(exc,DrawingError):raise
            raise DrawingError("Fresh Board recovery outcome is uncertain; inspect its result before any retry.") from exc

    def resume_recovered_schematic_import(self,copy_id,creation_id):
        cid=identity(copy_id)
        if not isinstance(creation_id,str) or not re.fullmatch(r"[0-9a-f]{32}",creation_id):
            raise DrawingError("Expected an exact locally generated recovered import ID.")
        record=self._copy_record(cid)
        if record.get("workspace_kind") not in {"imported_reference_project","native_copy"}:
            raise DrawingError("Recovered Board import requires the exact registered native or reference project copy.")
        root=self.safe(self.base/"board-creations")
        recovery_path=self.safe(root/f"{creation_id}.recovery.result.json")
        original_attempt_path=self.safe(root/f"{creation_id}.attempt.json")
        baseline_path=self.safe(Path(self.load(original_attempt_path).get("baseline_path",""))) if original_attempt_path.is_file() else None
        if not recovery_path.is_file() or not original_attempt_path.is_file() or not baseline_path or not baseline_path.is_file():
            raise DrawingError("Recovered import identity or its hash-pinned pre-import baseline is missing.")
        recovery=self.load(recovery_path);original_attempt=self.load(original_attempt_path);baseline=self.load(baseline_path)
        if (recovery.get("status")!="new_board_identified" or recovery.get("creation_id")!=creation_id or
                recovery.get("copy_id")!=cid or recovery.get("project_uuid")!=record.get("project_uuid") or
                original_attempt.get("creation_id")!=creation_id or original_attempt.get("copy_id")!=cid or
                original_attempt.get("project_uuid")!=record.get("project_uuid")):
            raise DrawingError("Recovered import, pre-import attempt and registered project identities disagree.")
        baseline_sha=original_attempt.get("baseline_sha256")
        unsigned={key:value for key,value in baseline.items() if key!="sha256"}
        if (not isinstance(baseline_sha,str) or not re.fullmatch(r"[0-9a-f]{64}",baseline_sha) or
                baseline.get("sha256")!=baseline_sha or
                digest(json.dumps(unsigned,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode("utf-8"))!=baseline_sha or
                baseline.get("creation_id")!=creation_id or baseline.get("copy_id")!=cid or
                baseline.get("project_uuid")!=record.get("project_uuid")):
            raise DrawingError("Recovered import baseline identity or SHA-256 is invalid.")
        target=recovery.get("identified_board")
        source_capture=baseline.get("source_schematic_native_netlist")
        if (not isinstance(target,dict) or not isinstance(source_capture,dict) or
                not all(isinstance(target.get(key),str) and target[key] for key in ("name","pcb_uuid","schematic_uuid")) or
                target.get("pcb_uuid")==original_attempt.get("source_pcb_uuid") or
                target.get("schematic_uuid")==original_attempt.get("schematic_uuid")):
            raise DrawingError("Recovered Board triple or source-netlist fingerprint metadata is incomplete.")
        source_netlist_path=self.safe(Path(source_capture.get("path","")))
        if (not source_netlist_path.is_file() or source_netlist_path.is_symlink() or
                digest(source_netlist_path.read_bytes())!=source_capture.get("sha256")):
            raise DrawingError("Recovered source schematic netlist is missing or has a different SHA-256.")
        source_netlist=json.loads(source_netlist_path.read_text(encoding="utf-8"))
        source_signature=native_schematic_connectivity_signature(source_netlist)
        if (source_signature!=source_capture.get("connectivity_signature") or
                source_signature!=recovery.get("source_connectivity_signature") or
                source_signature.get("sha256")!=target.get("connectivity_signature",{}).get("sha256")):
            raise DrawingError("Recovered Board schematic signature differs from the exact pre-import source fingerprint.")
        if (record.get("source_board_name")!=original_attempt.get("source_board_name") or
                record.get("source_pcb_uuid")!=original_attempt.get("source_pcb_uuid") or
                record.get("source_schematic_uuid")!=(original_attempt.get("source_schematic_uuid") or
                    original_attempt.get("schematic_uuid"))):
            raise DrawingError("Recovered import source Board identity differs from the registered project copy.")
        prior_resumes=sorted(root.glob(f"{creation_id}.resume-*.attempt.json"))
        if len(prior_resumes)>1:
            raise DrawingError("Multiple recovered-board attempts exist; inspect their receipts before continuing.")
        existing_checkpoint=None
        if prior_resumes:
            attempt_path=prior_resumes[0]
            result_path=self.safe(root/attempt_path.name.replace(".attempt.json",".result.json"))
            if not result_path.is_file():
                raise DrawingError("A recovered-board attempt has no result receipt; never replay importChanges.")
            attempt=self.load(attempt_path);previous=self.load(result_path)
            existing_checkpoint=previous.get("import_checkpoint")
            if (attempt.get("recovery_creation_id")!=creation_id or attempt.get("copy_id")!=cid or
                    attempt.get("project_uuid")!=record.get("project_uuid") or
                    attempt.get("layout_board_name")!=target.get("name") or
                    attempt.get("layout_pcb_uuid")!=target.get("pcb_uuid") or
                    attempt.get("layout_schematic_uuid")!=target.get("schematic_uuid") or
                    attempt.get("source_connectivity_signature")!=source_signature or
                    previous.get("status")!="imported_comparison_failed" or
                    not isinstance(existing_checkpoint,dict) or existing_checkpoint.get("ok") is not True or
                    existing_checkpoint.get("import_returned") is not True or
                    existing_checkpoint.get("layout_pcb_uuid")!=target.get("pcb_uuid") or
                    existing_checkpoint.get("component_count")!=source_signature.get("component_count")):
                raise DrawingError("Existing recovered-board attempt is not a verified completed import eligible for read-only continuation.")
            resume_id=attempt.get("resume_id")
            if not isinstance(resume_id,str) or not re.fullmatch(r"[0-9a-f]{32}",resume_id):
                raise DrawingError("Existing recovered-board resume identity is invalid.")
        else:
            resume_id=uuid.uuid4().hex
            attempt_path=self.safe(root/f"{creation_id}.resume-{resume_id}.attempt.json")
            result_path=self.safe(root/f"{creation_id}.resume-{resume_id}.result.json")
            attempt={"resume_id":resume_id,"recovery_creation_id":creation_id,"copy_id":cid,
                "project_uuid":record["project_uuid"],"session_id":record.get("session_id"),
                "source_board_name":original_attempt["source_board_name"],
                "source_pcb_uuid":original_attempt["source_pcb_uuid"],
                "source_schematic_uuid":original_attempt.get("source_schematic_uuid") or original_attempt.get("schematic_uuid"),
                "layout_board_name":target["name"],"layout_pcb_uuid":target["pcb_uuid"],
                "layout_schematic_uuid":target["schematic_uuid"],"baseline_sha256":baseline_sha,
                "source_connectivity_signature":source_signature,"status":"started"}
            self.write(attempt_path,attempt)
        try:
            self.bound(record)
            if existing_checkpoint is not None:
                value=existing_checkpoint
                transport=None
            else:
                action_args={"expected_project_uuid":record["project_uuid"],
                    "source_board_name":attempt["source_board_name"],"source_pcb_uuid":attempt["source_pcb_uuid"],
                    "source_schematic_uuid":attempt["source_schematic_uuid"],"layout_board_name":attempt["layout_board_name"],
                    "layout_pcb_uuid":attempt["layout_pcb_uuid"],"layout_schematic_uuid":attempt["layout_schematic_uuid"],
                    "expected_component_count":source_signature["component_count"],
                    "expected_pin_count":source_signature["pin_count"],
                    "expected_connectivity_signature_sha256":source_signature["sha256"]}
                transport=self.client.invoke_script("initialize_layout_board",record["session_id"],
                    action_args,backend="cli",timeout_seconds=120)
                value=transport.get("value") if isinstance(transport,dict) else None
        except Exception as exc:
            receipt={**attempt,"status":"unknown","retry_allowed":False,
                "error_type":type(exc).__name__,"reason":str(exc)[:400]}
            self.rewrite(result_path,receipt) if result_path.is_file() else self.write(result_path,receipt)
            raise DrawingError("Recovered schematic import result is unknown; its exact Board must not be replayed.") from exc
        if (not isinstance(value,dict) or value.get("ok") is not True or value.get("status")!="fresh_board_ready" or
                value.get("project_uuid")!=record["project_uuid"] or value.get("layout_board_name")!=attempt["layout_board_name"] or
                value.get("layout_pcb_uuid")!=attempt["layout_pcb_uuid"] or
                value.get("layout_schematic_uuid")!=attempt["layout_schematic_uuid"] or
                value.get("import_returned") is not True or
                value.get("component_count")!=source_signature["component_count"] or
                value.get("preimport_schematic_signature",{}).get("connectivity_signature_sha256")!=source_signature["sha256"]):
            receipt={**attempt,"status":"import_failed_or_unknown","retry_allowed":False,
                "transport_status":transport.get("status") if isinstance(transport,dict) else "reused_persisted_import_checkpoint",
                "transport_reason":transport.get("reason") if isinstance(transport,dict) else None,
                "transport_evidence":transport.get("evidence") if isinstance(transport,dict) else None,
                "eda_result":value if isinstance(value,dict) else None}
            self.rewrite(result_path,receipt) if result_path.is_file() else self.write(result_path,receipt)
            raise DrawingError("Exact recovered Board did not confirm one full schematic import; preserve this receipt and do not retry.")
        verify_args={"expected_project_uuid":record["project_uuid"],"expected_document_uuid":target["pcb_uuid"],
            "pcb_uuid":target["pcb_uuid"],"source_board_name":attempt["source_board_name"],
            "source_pcb_uuid":attempt["source_pcb_uuid"],"source_schematic_uuid":attempt["source_schematic_uuid"],
            "layout_board_name":target["name"],"layout_schematic_uuid":target["schematic_uuid"]}
        verification=self.client.invoke_script("verify_imported_board",record["session_id"],
            verify_args,backend="cli",timeout_seconds=180)
        validation=verification.get("value") if isinstance(verification,dict) else None
        if (not isinstance(validation,dict) or validation.get("ok") is not True or
                verification.get("status")!="reopen_verified" or validation.get("comparison_status")!="pass" or
                validation.get("schematic_connectivity_signature",{}).get("sha256")!=source_signature["sha256"]):
            receipt={**attempt,"status":"imported_comparison_failed","retry_allowed":False,
                "import_checkpoint":value,"verification_transport_status":verification.get("status") if isinstance(verification,dict) else None,
                "verification":validation if isinstance(validation,dict) else None}
            self.rewrite(result_path,receipt) if result_path.is_file() else self.write(result_path,receipt)
            raise DrawingError("Recovered Board component/physical-pad/net validation failed after schematic import.")
        source_pairs=sorted({(component.get("props",{}).get("Device"),component.get("props",{}).get("Footprint"))
            for component in source_netlist.get("components",{}).values() if isinstance(component,dict) and
            component.get("props",{}).get("Convert to PCB")=="yes"})
        pairs=[{"device_uuid":device,"footprint_uuid":footprint} for device,footprint in source_pairs]
        library=self._verify_component_library_bindings(record,resume_id,target["pcb_uuid"],pairs,
            source_capture.get("sha256"))
        mapping_status=library.get("device_library_mapping_audit_status")
        independent_reopen=None
        try:
            independent_reopen=self._verify_saved_board_in_fresh_session(record,resume_id,target["name"],
                target["pcb_uuid"],target["schematic_uuid"],library)
        except Exception as exc:
            resume_receipt={**attempt,"status":"independent_reopen_failed","retry_allowed":False,
                "import_checkpoint":value,"same_session_validation":validation,
                "library_status":library.get("status"),"device_library_mapping_audit_status":mapping_status,
                "error_type":type(exc).__name__,"reason":str(exc)[:400]}
            self.rewrite(result_path,resume_receipt) if result_path.is_file() else self.write(result_path,resume_receipt)
            raise DrawingError("Schematic import and same-session mapping validation passed, but fresh-session reopen did not pass.") from exc
        record=self._copy_record(cid)
        complete=(library.get("status")=="pass" and
            verification.get("status")=="reopen_verified" and validation.get("comparison_status")=="pass" and
            independent_reopen.get("reopen_validation",{}).get("comparison_status")=="pass")
        evidence={"format":"JLCEDA recovered G0 Board import validation v1","resume_id":resume_id,
            "recovery_creation_id":creation_id,"copy_id":cid,"project_uuid":record["project_uuid"],
            "source_board_name":attempt["source_board_name"],"source_pcb_uuid":attempt["source_pcb_uuid"],
            "source_schematic_uuid":attempt["source_schematic_uuid"],"layout_board_name":target["name"],
            "layout_pcb_uuid":target["pcb_uuid"],"layout_schematic_uuid":target["schematic_uuid"],
            "baseline_sha256":baseline_sha,"source_connectivity_signature":source_signature,
            "import_checkpoint":value,"same_session_validation":validation,
            "device_footprint_library_validation":library,"g0_acceptance_status":"pass" if complete else "not_pass",
            "physical_pin_pad_net_mapping_status":"pass" if validation.get("comparison_status")=="pass" else "fail",
            "device_library_crosswalk_source_status":mapping_status,
            "independent_project_reopen":independent_reopen,
            "limitations":["A separate Device-library crosswalk source record was unavailable; the imported Board's exact schematic-pin/physical-pad/net multiset was independently compared.",
                "Copper geometry continuity, DRC, DFM, fabrication acceptance, and functional behavior were not verified."]}
        evidence_path=self.safe(root/f"{creation_id}.resume-{resume_id}.g0.json")
        self.write(evidence_path,evidence)
        record.update({"recovered_layout_board_name":target["name"],"recovered_layout_pcb_uuid":target["pcb_uuid"],
            "recovered_layout_schematic_uuid":target["schematic_uuid"],"layout_ready_for_placement":complete,
            "layout_mode":"schematic-derived","schematic_linked_devices":True,
            "source_board_still_present":value.get("source_board_still_present") is True,
            "same_session_import_validation":"pass" if validation.get("comparison_status")=="pass" else "fail",
            "device_library_mapping_audit_status":mapping_status,
            "independent_project_reopen_verified":True,
            "independent_reopen_validation":independent_reopen.get("reopen_validation")})
        if record.get("workspace_kind")=="native_copy":
            copy_path=self.safe(self.base/"copies"/f"{cid}.json")
            cleanup_path=self.safe(root/f"{cid}.cleanup-documents.json")
            if cleanup_path.exists():
                raise DrawingError("A native-copy derived-document cleanup registry already exists.")
            cleanup_documents={"copy_id":cid,"project_uuid":record["project_uuid"],
                "source":{"board_name":attempt["source_board_name"],
                    "pcb_uuid":attempt["source_pcb_uuid"],
                    "schematic_uuid":attempt["source_schematic_uuid"]},
                "documents":[{"board_name":target["name"],"pcb_uuid":target["pcb_uuid"],
                    "schematic_uuid":target["schematic_uuid"],"creation_id":creation_id,
                    "status":"derived_recovered_target_requires_explicit_cleanup"}],
                "cleanup_verified":False}
            self.write(cleanup_path,cleanup_documents)
            evidence["derived_document_registry_path"]=cleanup_path.relative_to(self.root).as_posix()
            self.rewrite(copy_path,record)
            self.rewrite(evidence_path,evidence)
        else:
            reference_path=self.safe(self.base/"references"/f"{cid}.json")
            self.rewrite(reference_path,record)
        receipt={**attempt,"status":"g0_imported_pending_independent_reopen" if not complete else "g0_validation_complete",
            "retry_allowed":False,"import_checkpoint":value,"same_session_validation":validation,
            "library_status":library.get("status"),"device_library_mapping_audit_status":mapping_status,
            "g0_evidence_path":evidence_path.relative_to(self.root).as_posix(),
            "g0_evidence_sha256":digest(evidence_path.read_bytes())}
        self.rewrite(result_path,receipt) if result_path.is_file() else self.write(result_path,receipt)
        return {key:item for key,item in receipt.items() if key not in {"session_id","import_checkpoint","same_session_validation"}}

    def associate_reference_layout_board(self,copy_id,source_board_name,source_pcb_uuid,source_schematic_uuid,
                                         layout_pcb_uuid,layout_schematic_uuid):
        cid=identity(copy_id);record=self._copy_record(cid)
        if record.get("workspace_kind")!="imported_reference_project":
            raise DrawingError("Orphan-board recovery is restricted to a registered open-source reference project.")
        if (record.get("source_board_name")!=source_board_name or record.get("source_pcb_uuid")!=source_pcb_uuid or
                record.get("source_schematic_uuid")!=source_schematic_uuid or layout_pcb_uuid==source_pcb_uuid or
                not isinstance(layout_schematic_uuid,str) or not layout_schematic_uuid):
            raise DrawingError("Orphan PCB/schematic identities do not match the registered reference.")
        project_uuid=record.get("project_uuid")
        board_root=self.safe(self.base/"board-creations")
        if board_root.is_dir():
            for prior_path in sorted(board_root.glob("*.resume-*.result.json")):
                prior=self.load(prior_path)
                if (prior.get("copy_id")==cid and prior.get("project_uuid")==project_uuid and
                        prior.get("layout_pcb_uuid")==layout_pcb_uuid and prior.get("retry_allowed") is False):
                    raise DrawingError(
                        "A persisted recovered-board attempt already consumed this PCB import; do not retry it."
                    )
            for prior_path in sorted(board_root.glob("*.associate-reference.attempt.json")):
                prior=self.load(prior_path)
                if (prior.get("copy_id")==cid and prior.get("project_uuid")==project_uuid and
                        prior.get("layout_pcb_uuid")==layout_pcb_uuid):
                    raise DrawingError("This exact recovered PCB already has an association/import attempt; inspect its receipt.")
        attempt_id=digest(f"{cid}:{project_uuid}:{layout_pcb_uuid}".encode("utf-8"))[:32]
        attempt_path=self.safe(board_root/f"{attempt_id}.associate-reference.attempt.json")
        result_path=self.safe(board_root/f"{attempt_id}.associate-reference.result.json")
        if attempt_path.exists() or result_path.exists():
            raise DrawingError("This exact recovered PCB already has an association/import attempt; inspect its receipt.")
        attempt={"attempt_id":attempt_id,"copy_id":cid,"project_uuid":project_uuid,
            "session_id":record.get("session_id"),
            "source_board_name":source_board_name,"source_pcb_uuid":source_pcb_uuid,
            "source_schematic_uuid":source_schematic_uuid,"layout_pcb_uuid":layout_pcb_uuid,
            "layout_schematic_uuid":layout_schematic_uuid,"retry_allowed":False,"status":"started"}
        self.bound(record)
        self.write(attempt_path,attempt)
        try:
            response=self.client.invoke_script("associate_reference_layout_board",record["session_id"],{
                "expected_project_uuid":record["project_uuid"],"source_board_name":source_board_name,
                "source_pcb_uuid":source_pcb_uuid,"source_schematic_uuid":source_schematic_uuid,
                "layout_pcb_uuid":layout_pcb_uuid,"layout_schematic_uuid":layout_schematic_uuid},
                backend="cli",timeout_seconds=180)
        except Exception as exc:
            self.write(result_path,{**attempt,"status":"unknown","error_type":type(exc).__name__,
                "reason":str(exc)[:400]})
            raise DrawingError("Recovered PCB association/import outcome is unknown; do not retry this target.") from exc
        result=response.get("value") if isinstance(response,dict) else None
        if (not isinstance(result,dict) or result.get("ok") is not True or
                result.get("layout_ready_for_placement") is not True or
                result.get("project_uuid")!=project_uuid or result.get("layout_pcb_uuid")!=layout_pcb_uuid or
                result.get("layout_schematic_uuid")!=layout_schematic_uuid or result.get("import_returned") is not True or
                result.get("source_board_still_present") is not True or
                result.get("source_board_association_intact") is not True or
                type(result.get("component_count")) is not int or result["component_count"]<=0 or
                type(result.get("net_count")) is not int or result["net_count"]<=0 or
                any(result.get(key)!=0 for key in ("existing_track_count","existing_via_count","existing_outline_count"))):
            failure_reason=result.get("reason") if isinstance(result,dict) else None
            if not isinstance(failure_reason,str) or not failure_reason:
                failure_reason="EDA action returned no complete fresh-Board verification"
            failure={**attempt,"status":"failed","transport_status":response.get("status") if isinstance(response,dict) else None,
                "action_sha256":(response.get("evidence") or {}).get("script_sha256") if isinstance(response,dict) else None,
                "reason":failure_reason[:400],
                "eda_status":result.get("status") if isinstance(result,dict) else None,
                "component_count":result.get("component_count") if isinstance(result,dict) else None,
                "import_returned":result.get("import_returned") if isinstance(result,dict) else None}
            self.write(result_path,failure)
            raise DrawingError("Orphan PCB schematic import failed; preserve this receipt and do not retry: "+failure["reason"])
        record.update({"pcb_uuid":layout_pcb_uuid,"layout_board_name":result.get("layout_board_name"),
            "layout_schematic_uuid":layout_schematic_uuid,"layout_ready_for_placement":True,
            "source_board_still_present":result.get("source_board_still_present") is True,
            "source_board_association_intact":result.get("source_board_association_intact") is True,
            "fresh_board_metrics":{key:result.get(key) for key in ("component_count","net_count","existing_track_count","existing_via_count","existing_outline_count")}})
        try:
            self.rewrite(self.base/"references"/f"{cid}.json",record)
        except Exception as exc:
            self.write(result_path,{**attempt,"status":"registry_update_failed","transport_status":response.get("status"),
                "action_sha256":(response.get("evidence") or {}).get("script_sha256"),
                "result":result,"error_type":type(exc).__name__,"reason":str(exc)[:400]})
            raise DrawingError("EDA import succeeded but local registration failed; preserve the receipt and do not repeat the import.") from exc
        self.write(result_path,{**attempt,"status":"fresh_board_ready","transport_status":response.get("status"),
            "action_sha256":(response.get("evidence") or {}).get("script_sha256"),"result":result})
        return {"copy_id":cid,**result}

    def register_visual_layout_target(self,copy_id,source_board_name,source_pcb_uuid,layout_board_name,layout_pcb_uuid):
        cid=identity(copy_id);record=self._copy_record(cid)
        if record.get("workspace_kind")!="imported_reference_project":
            raise DrawingError("Visual target registration requires an imported public reference project.")
        if (record.get("source_board_name")!=source_board_name or record.get("source_pcb_uuid")!=source_pcb_uuid or
                layout_pcb_uuid==source_pcb_uuid):
            raise DrawingError("Visual target identifiers do not match the registered reference project.")
        value=self.invoke(record,"register_visual_layout_target",{
            "expected_project_uuid":record["project_uuid"],"source_board_name":source_board_name,
            "source_pcb_uuid":source_pcb_uuid,"layout_board_name":layout_board_name,"layout_pcb_uuid":layout_pcb_uuid})
        if (value.get("ok") is not True or value.get("component_count")!=0 or value.get("track_count")!=0 or
                value.get("via_count")!=0 or value.get("outline_count")!=0):
            raise DrawingError("Target PCB is not a verified blank visual layout surface.")
        record.update({"pcb_uuid":layout_pcb_uuid,"layout_board_name":layout_board_name,
            "layout_schematic_uuid":value.get("layout_schematic_uuid"),"layout_ready_for_placement":True,
            "layout_mode":"visual-only-footprints","schematic_linked_devices":False,
            "source_board_still_present":True,"source_board_association_intact":value.get("source_board_schematic_uuid")==record.get("source_schematic_uuid")})
        self.rewrite(self.base/"references"/f"{cid}.json",record)
        return {"copy_id":cid,**value}

    def _require_registered_test_pcb(self,record,pcb_uuid):
        if record.get("workspace_kind")!="gui_test_copy":return
        if pcb_uuid==record.get("source_pcb_uuid"):
            raise DrawingError("A test-copy workflow cannot mutate the registered source PCB.")
        if pcb_uuid==record.get("pcb_uuid"):return
        registry_path=self.safe(self.base/"board-creations"/f"{record['copy_id']}.cleanup-documents.json")
        if not registry_path.is_file():raise DrawingError("PCB target is not registered as a derived test-copy document.")
        registry=self.load(registry_path);documents=registry.get("documents")
        if registry.get("copy_id")!=record.get("copy_id") or registry.get("project_uuid")!=record.get("project_uuid") or not isinstance(documents,list):
            raise DrawingError("Derived test-copy document registry is malformed.")
        matches=[item for item in documents if isinstance(item,dict) and item.get("pcb_uuid")==pcb_uuid]
        if len(matches)!=1:
            raise DrawingError("PCB target is absent or ambiguous in the derived test-copy registry.")

    def create_gui_pcb_copy(self,session_id,expected_project_uuid,source_pcb_uuid):
        sessions=self.client.list_sessions()
        live=[s for s in sessions.get("sessions",[]) if s.get("session_id")==session_id and s.get("backend")=="cli" and
              s.get("status")=="alive" and s.get("headless") is False and s.get("origin") in {"user","cli"}]
        if len(live)!=1:raise DrawingError("A single exact live non-headless EDA session is required for the test PCB copy.")
        cid=uuid.uuid4().hex
        result=self.client.invoke_script("create_gui_pcb_copy",session_id,
            {"expected_project_uuid":expected_project_uuid,"source_pcb_uuid":source_pcb_uuid},backend="cli")
        value=result.get("value",{})
        if not isinstance(value,dict) or value.get("ok") is not True or value.get("project_uuid")!=expected_project_uuid or value.get("source_pcb_uuid")!=source_pcb_uuid:
            raise DrawingError("EDA did not confirm the new test PCB copy; inspect the live project tree before retrying.")
        record={"copy_id":cid,"workspace_kind":"gui_test_copy","session_id":session_id,
                "session_origin":live[0].get("origin"),"session_headless":False,
                "project_uuid":expected_project_uuid,"source_pcb_uuid":source_pcb_uuid,
                "pcb_uuid":value["copy_pcb_uuid"],"pcb_name":value.get("copy_pcb_name"),
                "source_board_name":value["source_board_name"],"source_schematic_uuid":value["source_schematic_uuid"],
                "copy_board_name":value["copy_board_name"],"schematic_uuid":value["copy_schematic_uuid"],
                "parent_board_name":value.get("parent_board_name"),"status":"active","cleanup_required":True}
        self.write(self.base/"gui-copies"/f"{cid}.json",record)
        return {"status":"test_copy_created","copy_id":cid,"source_pcb_uuid":source_pcb_uuid,
                "copy_pcb_uuid":record["pcb_uuid"],"copy_pcb_name":record["pcb_name"],"cleanup_required":True}

    def resume_gui_pcb_copy(self,copy_id,session_id):
        cid=identity(copy_id);record=self._copy_record(cid)
        if record.get("workspace_kind")!="gui_test_copy":
            raise DrawingError("Only a registered GUI test copy can be resumed.")
        sessions=self.client.list_sessions()
        live=[s for s in sessions.get("sessions",[]) if s.get("session_id")==session_id and
              s.get("backend")=="cli" and s.get("origin")=="cli" and s.get("headless") is True and s.get("status")=="alive"]
        if len(live)!=1:
            raise DrawingError("Resume requires one live headless CLI session created for this task.")
        if record.get("session_id")==session_id and record.get("session_headless") is True:
            self.bound(record)
            return {"status":"test_copy_already_resumed","copy_id":cid,"pcb_uuid":record["pcb_uuid"]}
        for path in (self.base/"routes").glob("*.job.json"):
            job=self.load(path)
            if job.get("copy_id")==cid and job.get("state") not in {"completed","canceled","failed"}:
                raise DrawingError("The test copy has a route job without a verified terminal state.")
        result=self.client.invoke_script("inspect_project",session_id,
            {"expected_project_uuid":record["project_uuid"]},backend="cli")
        value=result.get("value",{})
        if result.get("status")!="observed" or value.get("ok") is not True or \
                value.get("project",{}).get("uuid")!=record["project_uuid"]:
            raise DrawingError("The headless session is not open on the registered test-copy project.")
        boards=value.get("boards")
        if not isinstance(boards,list):
            raise DrawingError("The project Board tree could not be verified.")
        source=[board for board in boards if board.get("name")==record.get("source_board_name") and
                (board.get("pcb") or {}).get("uuid")==record.get("source_pcb_uuid") and
                (board.get("schematic") or {}).get("uuid")==record.get("source_schematic_uuid")]
        copied=[board for board in boards if board.get("name")==record.get("copy_board_name") and
                (board.get("pcb") or {}).get("uuid")==record.get("pcb_uuid") and
                (board.get("schematic") or {}).get("uuid")==record.get("schematic_uuid")]
        if len(source)!=1 or len(copied)!=1 or record.get("pcb_uuid")==record.get("source_pcb_uuid") or \
                record.get("schematic_uuid")==record.get("source_schematic_uuid"):
            raise DrawingError("The registered copy and preserved source Board/SCH identities do not match the live project.")
        previous_session=record.get("session_id")
        record["session_id"]=session_id
        record["session_origin"]="cli"
        record["session_headless"]=True
        record["previous_session_id"]=previous_session
        record["resume_project_verified"]=True
        self.rewrite(self.base/"gui-copies"/f"{cid}.json",record)
        self.bound(record)
        return {"status":"test_copy_resumed","copy_id":cid,"project_uuid":record["project_uuid"],
                "source_pcb_uuid":record["source_pcb_uuid"],"source_schematic_uuid":record["source_schematic_uuid"],
                "pcb_uuid":record["pcb_uuid"],"schematic_uuid":record["schematic_uuid"],
                "session_rebound":previous_session!=session_id,"source_board_preserved":True}

    def _copy_record(self,copy_id):
        cid=identity(copy_id)
        for path in (self.base/"copies"/f"{cid}.json",self.base/"gui-copies"/f"{cid}.json",
                     self.base/"references"/f"{cid}.json"):
            if path.is_file():
                record=self.load(path)
                if record.get("copy_id")!=cid:raise DrawingError("Registered copy identity mismatch.")
                return record
        raise DrawingError("No managed working copy has this ID.")

    def cleanup_gui_pcb_copy(self,copy_id):
        cid=identity(copy_id);record=self._copy_record(cid)
        if record.get("workspace_kind")!="gui_test_copy":raise DrawingError("This copy was not created as a GUI PCB test clone.")
        receipt=self.base/"gui-copies"/f"{cid}.cleanup.json"
        if receipt.exists() and self.load(receipt).get("status")=="cleanup_verified":return self.load(receipt)
        for path in (self.base/"routes").glob("*.json"):
            plan=self.load(path)
            if plan.get("copy_id")==cid and path.name.endswith(".json"):
                job=self.base/"routes"/f"{plan.get('plan_id')}.job.json"
                if job.exists() and self.load(job).get("state") in {"queued","running"}:
                    raise DrawingError("A route job is still active on the test PCB copy.")
        self.bound(record)
        additional_documents=[]
        registry_path=self.safe(self.base/"board-creations"/f"{cid}.cleanup-documents.json")
        if registry_path.is_file():
            registry=self.load(registry_path)
            additional_documents=registry.get("documents")
            if (registry.get("copy_id")!=cid or registry.get("project_uuid")!=record.get("project_uuid") or
                    not isinstance(additional_documents,list) or len(additional_documents)>16):
                raise DrawingError("The registered additional test-document cleanup identities are invalid.")
            for item in additional_documents:
                if (not isinstance(item,dict) or
                        any(not isinstance(item.get(key),str) or not item[key]
                            for key in ("board_name","pcb_uuid","schematic_uuid"))):
                    raise DrawingError("An additional test-document cleanup identity is malformed.")
        result=self.client.invoke_script("delete_gui_pcb_copy",record["session_id"],{
            "expected_project_uuid":record["project_uuid"],"source_pcb_uuid":record["source_pcb_uuid"],
            "source_schematic_uuid":record["source_schematic_uuid"],"copy_board_name":record["copy_board_name"],
            "copy_pcb_uuid":record["pcb_uuid"],"copy_schematic_uuid":record["schematic_uuid"],
            "additional_test_documents":additional_documents},backend="cli")
        value=result.get("value",{})
        if isinstance(value,dict) and value.get("status")=="cleanup_incomplete":
            evidence={"status":"cleanup_incomplete","copy_id":cid,"result":value,
                "next_step":"Resolve the exact orphan document in EDA, then rerun cleanup verification."}
            self.rewrite(receipt,evidence) if receipt.exists() else self.write(receipt,evidence)
            raise DrawingError("The cloned Board was removed, but a copied PCB or schematic document remains orphaned.")
        if (not isinstance(value,dict) or value.get("ok") is not True or value.get("cleanup_verified") is not True or
                value.get("source_pcb_still_present") is not True or value.get("source_schematic_still_present") is not True or
                value.get("copy_pcb_document_present") is not False or value.get("copy_schematic_document_present") is not False):
            evidence={"status":"cleanup_unverified","copy_id":cid,"result":value,
                "next_step":"Inspect the registered project documents before retrying cleanup."}
            self.rewrite(receipt,evidence) if receipt.exists() else self.write(receipt,evidence)
            raise DrawingError("EDA could not verify cleanup of the registered test PCB copy.")
        receipt_value={"status":"cleanup_verified","copy_id":cid,"result":value}
        self.rewrite(receipt,receipt_value) if receipt.exists() else self.write(receipt,receipt_value)
        return receipt_value

    def bound(self, record):
        if record.get("workspace_kind")=="imported_reference_project":
            sessions=self.client.list_sessions().get("sessions",[])
            live=[item for item in sessions if item.get("session_id")==record.get("session_id") and
                  item.get("backend")=="cli" and item.get("status")=="alive"]
            if len(live)!=1:raise DrawingError("The imported reference project EDA session is not available.")
            result=self.client.invoke_script("focus_working_copy",record["session_id"],{},backend="cli")
            value=result.get("value")
            if not isinstance(value,dict) or value.get("ok") is not True or value.get("project_uuid")!=record.get("project_uuid"):
                raise DrawingError("The active project differs from the registered imported reference project.")
            return
        if record.get("workspace_kind")=="gui_test_copy":
            result=self.client.list_sessions();rows=result.get("sessions")
            live=[x for x in rows or [] if x.get("session_id")==record.get("session_id") and x.get("backend")=="cli" and
                  x.get("status")=="alive" and x.get("origin")==record.get("session_origin") and
                  x.get("headless") is record.get("session_headless")]
            if len(live)!=1:raise DrawingError("The registered live GUI session is not available.")
            if not re.fullmatch(r"[0-9a-f]{16,64}",record.get("pcb_uuid","")) or record.get("pcb_uuid")==record.get("source_pcb_uuid"):
                raise DrawingError("The GUI test-copy identity is invalid.")
            return
        expected=self.safe(Path(record["path"]))
        if not expected.is_relative_to(self.base/"copies"/record["copy_id"]):raise DrawingError("Unregistered copy path.")
        result=self.client._run_cli(["session","list"],"verify_copy_session")
        if (result.get("status")=="unsupported" and
                result.get("reason")=="CLI output streams did not close within the local limit."):
            result=self.client._run_cli(["session","list"],"verify_copy_session_retry")
        rows=result.get("value")
        if result.get("status")!="ok" or not isinstance(rows,list):raise DrawingError("Cannot verify copy session.")
        matches=[x for x in rows if x.get("sessionId")==record["session_id"] and x.get("status")=="alive" and x.get("origin")=="cli" and isinstance(x.get("path"),str) and Path(x["path"]).resolve()==expected.resolve()]
        if len(matches)!=1:raise DrawingError("Session does not match the live registered native copy.")

    def invoke(self,record,action,args):
        self.bound(record)
        result=self.client.invoke_script(action,record["session_id"],args,backend="cli")
        value=result.get("value")
        if not isinstance(value,dict) or value.get("ok") is not True:
            raise DrawingError("Fixed EDA action did not succeed: "+str(value.get("reason") if isinstance(value,dict) else result.get("status")))
        return value

    def project_identity(self,record):
        value=self.invoke(record,"focus_working_copy",{})
        if record.get("workspace_kind")=="gui_test_copy" and value.get("project_uuid")!=record.get("project_uuid"):
            raise DrawingError("Live session has switched away from the registered project.")
        return value

    def prepare(self,copy_id,pcb_uuid,operations,constraints):
        return self._prepare(copy_id, pcb_uuid, operations, constraints)

    def placement_candidate_preflight(self, experiment_id, candidate_id):
        """Recheck an offline experiment's hard gates without calling EDA."""
        root_text = str(self.root)
        if root_text not in sys.path:
            sys.path.insert(0, root_text)
        try:
            preflight = importlib.import_module("tools.placement_preflight")
            return preflight.inspect_placement_candidate_preflight(
                self.root, experiment_id, candidate_id
            )
        except (ImportError, AttributeError, TypeError, ValueError, OSError) as exc:
            raise DrawingError(
                f"Placement experiment preflight rejected the artifacts ({type(exc).__name__})."
            ) from exc

    @staticmethod
    def _derive_mechanical_axis_basis(problem, native_components):
        fixed_holes = getattr(problem, "fixed_mechanical_holes", ())
        if not fixed_holes:
            return None
        source_components = {component.component_id: component for component in problem.components}
        native_by_reference = {
            row.get("designator"): row for row in native_components
            if isinstance(row, dict) and isinstance(row.get("designator"), str)
        }
        if len(native_by_reference) != len(native_components):
            raise DrawingError("Native target has duplicate or missing designators for mechanical datums.")
        target_pad_ids = [
            pad.get("id")
            for component in native_components if isinstance(component, dict)
            for pad in component.get("pads", []) if isinstance(pad, dict)
        ]
        if (any(not isinstance(pad_id, str) or not pad_id for pad_id in target_pad_ids)
                or len(target_pad_ids) != len(set(target_pad_ids))):
            raise DrawingError("Native target physical Pad IDs are incomplete or duplicated.")
        basis = []
        for hole in fixed_holes:
            component = source_components.get(hole.component_id)
            native = native_by_reference.get(component.reference) if component is not None else None
            if native is None or hole.pad_primitive_id is None:
                raise DrawingError("A source-bound mounting hole has no exact target component and Pad identity.")
            matching_pads = []
            for pad in native.get("pads", []):
                native_hole = pad.get("hole")
                if (pad.get("number") not in (None, "")
                        or pad.get("net") not in (None, "")
                        or pad.get("metallization") is not False
                        or not isinstance(native_hole, (list, tuple))
                        or len(native_hole) != 2
                        or native_hole[0] not in {"ROUND", "CIRCLE"}
                        or type(native_hole[1]) not in {int, float}
                        or not math.isfinite(native_hole[1])
                        or native_hole[1] <= 0
                        or abs(native_hole[1] / 39.37007874015748 - hole.drill_diameter_mm) > 0.003
                        or type(pad.get("x")) not in {int, float}
                        or type(pad.get("y")) not in {int, float}):
                    continue
                matching_pads.append(pad)
            if len(matching_pads) != 1:
                raise DrawingError(
                    f"Source hole {hole.hole_id} does not have one exact target NPTH Pad."
                )
            pad = matching_pads[0]
            if math.hypot(pad["x"] - native.get("x"), pad["y"] - native.get("y")) > 0.15:
                raise DrawingError(
                    f"Target Pad for {hole.hole_id} is not centered on its component datum."
                )
            basis.append({
                "name": hole.hole_id,
                "source_point_mm": [hole.center.x_mm, hole.center.y_mm],
                "target_point_mil": [pad["x"], pad["y"]],
            })
        if len(basis) < 3:
            raise DrawingError("At least three source-bound mounting-hole datums are required.")
        return basis

    def prepare_placement_candidate(
        self,
        copy_id,
        pcb_uuid,
        problem,
        candidate,
        geometry_check,
        native_target,
        footprint_crosswalk,
        coordinate_frame,
        constraints,
        optimizer_config,
    ):
        root_text = str(self.root)
        if root_text not in sys.path:
            sys.path.insert(0, root_text)
        copy_record = self._copy_record(copy_id)
        project_path = self.safe(copy_record.get("path", ""))
        copies_root = self.safe(self.base / "copies")
        source_pcb_uuid = copy_record.get("source_pcb_uuid")
        if (not project_path.is_relative_to(copies_root)
                or project_path.suffix.casefold() not in {".eprj2", ".eprj3"}
                or not project_path.is_file()
                or not isinstance(source_pcb_uuid, str) or not source_pcb_uuid
                or source_pcb_uuid == pcb_uuid):
            raise DrawingError("Placement requires a registered local native copy with distinct source and target PCB identities.")
        if (native_target.get("copy_id") != copy_id or native_target.get("pcb_uuid") != pcb_uuid
                or native_target.get("source_pcb_uuid") != source_pcb_uuid
                or native_target.get("project_uuid") != copy_record.get("project_uuid")):
            raise DrawingError("Caller placement target identities differ from the registered local native copy.")
        self.bound(copy_record)
        target_args = {"expected_project_uuid": copy_record["project_uuid"], "pcb_uuid": pcb_uuid}
        self.invoke(copy_record, "focus_working_copy", target_args)
        live_target = self.invoke(copy_record, "drawing_state", target_args)
        if (live_target.get("ok") is not True or not isinstance(live_target.get("source"), str)
                or not isinstance(live_target.get("source_sha256"), str)
                or digest(live_target["source"].encode()) != live_target["source_sha256"]):
            raise DrawingError("The registered native placement target could not be freshly observed.")
        if native_target.get("source_sha256") != live_target["source_sha256"]:
            raise DrawingError("Caller placement target snapshot is stale relative to the live native copy.")
        outline_rows = live_target.get("board_outline_geometry")
        if not isinstance(outline_rows, list) or len(outline_rows) != 1 or not isinstance(outline_rows[0], dict):
            raise DrawingError("Placement requires one uniquely read native board-outline polygon on the exact target.")
        polygon_source = outline_rows[0].get("polygon_source")
        if (not isinstance(polygon_source, list) or len(polygon_source) < 9
                or polygon_source[2] != "L" or (len(polygon_source) - 3) % 2 != 0):
            raise DrawingError("Native target board outline has an unsupported primitive encoding.")
        native_outline = [[polygon_source[0], polygon_source[1]]]
        native_outline.extend([[polygon_source[index], polygon_source[index + 1]]
                               for index in range(3, len(polygon_source), 2)])
        if outline_rows[0].get("layer") != 11 or native_outline[-1] != native_outline[0]:
            raise DrawingError("Placement requires an explicitly closed native board outline on layer 11.")
        target_components = []
        for component in live_target.get("components", []):
            device = component.get("device") if isinstance(component.get("device"), dict) else {}
            footprint = component.get("footprint") if isinstance(component.get("footprint"), dict) else {}
            target_components.append({"id": component.get("id"), "designator": component.get("designator"),
                "x": component.get("x"), "y": component.get("y"),
                "rotation": component.get("rotation"), "layer": component.get("layer"),
                "device_uuid": device.get("uuid"), "footprint_uuid": footprint.get("uuid"),
                "footprint_library_uuid": footprint.get("libraryUuid"),
                "pads": component.get("pads")})
        observed_native_target = {
            "copy_id": copy_id,
            "project_uuid": copy_record["project_uuid"],
            "pcb_uuid": pcb_uuid,
            "source_pcb_uuid": source_pcb_uuid,
            "source_sha256": live_target["source_sha256"],
            "saved_native_copy": True,
            "components": target_components,
            "layers": live_target.get("layers"),
            "footprint_geometry_sources": live_target.get("footprint_geometry_sources"),
            "board_outline_geometry": native_outline,
        }
        coordinate_frame = dict(coordinate_frame)
        axis_basis = self._derive_mechanical_axis_basis(problem, target_components)
        if axis_basis is not None:
            coordinate_frame["axis_basis"] = axis_basis
        else:
            coordinate_frame.pop("axis_basis", None)
        try:
            adapter = importlib.import_module("tools.placement_eda_adapter")
            target_outline_points = adapter._outline_points(
                observed_native_target["board_outline_geometry"], "live target board outline"
            )
            outline_hash = adapter._outline_sha256(target_outline_points)
            placement_constraints = dict(constraints)
            placement_constraints.update({
                "units": "mil",
                "source": f"live native PCB outline sha256:{outline_hash}",
                "region": [
                    min(point[0] for point in target_outline_points),
                    min(point[1] for point in target_outline_points),
                    max(point[0] for point in target_outline_points),
                    max(point[1] for point in target_outline_points),
                ],
            })
            prepared = adapter.prepare_jlceda_placement_batches(
                problem,
                candidate,
                geometry_check,
                observed_native_target,
                footprint_crosswalk,
                coordinate_frame,
                constraints=placement_constraints,
                optimizer_config=optimizer_config,
                max_operations=64,
            )
        except (ImportError, AttributeError, TypeError, ValueError) as exc:
            raise DrawingError(f"Placement adapter rejected the candidate ({type(exc).__name__}).") from exc
        if prepared.get("batch_count") != 1 or len(prepared.get("batches", [])) != 1:
            raise DrawingError("A full placement candidate must fit one atomic EDA command group.")
        batch = prepared["batches"][0]
        if (batch.get("copy_id") != copy_id or batch.get("pcb_uuid") != pcb_uuid
                or batch.get("operation_count") != prepared.get("component_count")
                or batch.get("operation_count") != len(observed_native_target["components"])):
            raise DrawingError("Placement candidate identities or complete-component inventory do not match the registered target.")
        result = self._prepare(
            copy_id,
            pcb_uuid,
            batch["operations"],
            placement_constraints,
            placement_candidate_id=candidate.get("candidate_id"),
            expected_native_source_sha256=observed_native_target.get("source_sha256"),
            placement_evidence={
                "problem_id": problem.problem_id,
                "source_sha256": problem.source_sha256,
                "problem_input_sha256": candidate.get("problem_input_sha256"),
                "candidate_id": candidate.get("candidate_id"),
                "operations_sha256": batch.get("operations_sha256"),
                "pose_sha256": geometry_check.get("pose_sha256"),
                "crosswalk_receipt_sha256": footprint_crosswalk.get("receipt_sha256"),
                "coordinate_frame_receipt_sha256": coordinate_frame.get("source_sha256"),
                "target_baseline_sha256": observed_native_target.get("source_sha256"),
            },
        )
        result["candidate_id"] = candidate["candidate_id"]
        result["candidate_operations_sha256"] = batch["operations_sha256"]
        result["component_count"] = prepared["component_count"]
        result["atomic_placement_candidate"] = True
        return result

    def _prepare(
        self,
        copy_id,
        pcb_uuid,
        operations,
        constraints,
        *,
        placement_candidate_id=None,
        expected_native_source_sha256=None,
        placement_evidence=None,
    ):
        placement_candidate = placement_candidate_id is not None
        maximum_operations = 64 if placement_candidate else 20
        if placement_candidate and (not isinstance(placement_candidate_id, str)
                                   or not re.fullmatch(r"[0-9a-f]{20}", placement_candidate_id)):
            raise DrawingError("Placement candidate requires its exact optimizer candidate ID.")
        cid=identity(copy_id)
        if not isinstance(pcb_uuid,str) or not 1<=len(pcb_uuid)<=256:raise DrawingError("Explicit PCB UUID required.")
        record=self._copy_record(cid)
        self._require_registered_test_pcb(record,pcb_uuid)
        registered_board_name=record.get("layout_board_name") or record.get("copy_board_name")
        if record.get("workspace_kind")=="imported_reference_project" and (
                record.get("layout_ready_for_placement") is not True or record.get("pcb_uuid")!=pcb_uuid):
            raise DrawingError("Imported-reference visual prototypes must use the specifically registered blank target PCB UUID.")
        project={"project_uuid":record.get("project_uuid")}
        if not project["project_uuid"]:project=self.load(self.base/"copies"/f"{cid}.identity.json")
        env=self.invoke(record,"inspect_environment",{})
        capabilities=env.get("capabilities",{})
        needed={"sys_FileManager.getDocumentSource","pcb_Document.beginCommandGroup","pcb_Document.commitCommandGroup",
                "pcb_Document.rollbackCommandGroup"}
        for op in operations if isinstance(operations,list) else []:
            if isinstance(op,dict) and op.get("kind")=="move":needed.update({"pcb_PrimitiveComponent.modify","pcb_PrimitiveComponent.get"})
            if isinstance(op,dict) and op.get("kind") in {"place","place_on_layer"}:needed.update({"pcb_PrimitiveComponent.modify","pcb_PrimitiveComponent.get","sys_Math.rotate"})
            if isinstance(op,dict) and op.get("kind")=="footprint":needed.update({"lib_Footprint.get","pcb_PrimitiveComponent.create","pcb_PrimitiveComponent.modify","pcb_PrimitiveComponent.get"})
            if isinstance(op,dict) and op.get("kind")=="line":needed.update({"pcb_PrimitiveLine.create","pcb_PrimitiveLine.get"})
            if isinstance(op,dict) and op.get("kind")=="via":needed.update({"pcb_PrimitiveVia.create","pcb_PrimitiveVia.get"})
            if isinstance(op,dict) and op.get("kind")=="outline":needed.update({"pcb_MathPolygon.createPolygon","pcb_PrimitivePolyline.create","pcb_PrimitivePolyline.get","pcb_PrimitivePolyline.getAll"})
            if isinstance(op,dict) and op.get("kind")=="replace_outline":needed.update({"pcb_MathPolygon.createPolygon","pcb_PrimitivePolyline.modify","pcb_PrimitivePolyline.get","pcb_PrimitivePolyline.getAll"})
        if placement_candidate:
            needed.update({"pcb_Document.save","dmt_Project.waitForReady","dmt_Project.getCurrentProjectInfo",
                           "dmt_SelectControl.getCurrentDocumentInfo"})
            if not registered_board_name:
                needed.update({"dmt_Board.getAllBoardsInfo","dmt_EditorControl.openDocument",
                               "dmt_EditorControl.activateDocument","dmt_EditorControl.waitForDocumentReady"})
        absent=sorted(method for method in needed if capabilities.get(method) is not True)
        if absent:raise DrawingError("This EDA version lacks required drawing APIs: "+", ".join(absent))
        args={"pcb_uuid":pcb_uuid,"expected_project_uuid":project["project_uuid"]}
        self.invoke(record,"focus_working_copy",args)
        if placement_candidate and not registered_board_name:
            board_identity=self.invoke(record,"open_project_pcb",args)
            if (board_identity.get("ok") is not True or board_identity.get("project_uuid")!=project["project_uuid"]
                    or board_identity.get("pcb_uuid")!=pcb_uuid
                    or not isinstance(board_identity.get("board_name"),str) or not board_identity["board_name"]):
                raise DrawingError("The exact target PCB Board name could not be observed for independent reopen.")
            registered_board_name=board_identity["board_name"]
        if placement_candidate and (not isinstance(registered_board_name,str) or not registered_board_name):
            raise DrawingError("Atomic placement requires the exact registered target Board name for independent reopen.")
        snapshot=self.invoke(record,"drawing_state",args)
        if digest(snapshot["source"].encode())!=snapshot["source_sha256"]:raise DrawingError("Snapshot digest mismatch.")
        if placement_candidate and (len(operations) != len(snapshot.get("components", []))
                                    or any(not isinstance(operation, dict)
                                           or operation.get("kind") != "place_on_layer"
                                           for operation in operations)):
            raise DrawingError("Atomic placement requires one place_on_layer operation for every target component.")
        if placement_candidate and snapshot.get("source_sha256") != expected_native_source_sha256:
            raise DrawingError("Native target changed since the placement identity and mapping receipts were captured.")
        validate_operations(operations,constraints,snapshot,maximum_operations=maximum_operations)
        pid=uuid.uuid4().hex
        plan={"plan_id":pid,"copy_id":cid,"target":args,"operations":operations,"constraints":constraints,
              "baseline":snapshot,"operation_profile":"placement_candidate" if placement_candidate else None,
              "placement_candidate_id":placement_candidate_id,
              "board_name":registered_board_name,
              "placement_evidence":placement_evidence,
              "expected_component_ids":sorted(component["id"] for component in snapshot["components"])
              if placement_candidate else None}
        self.write(self.base/"plans"/f"{pid}.json",plan)
        raw=json.dumps(plan,ensure_ascii=False,sort_keys=True,allow_nan=False).encode()
        self.write(self.base/"plans"/f"{pid}.sha256.json",{"sha256":digest(raw)})
        return {"status":"prepared","plan_id":pid,"copy_id":cid,"baseline_sha256":snapshot["source_sha256"],
                "operations":operations,"constraints":constraints,"backup":f"local/drawing/plans/{pid}.json",
                "checks":["existing net IDs","unlocked signal layers","finite mil geometry","declared limits","duplicate operations"],
                "not_checked":["actual board outline/keepouts","clearances/obstacles","impedance/current","DRC","schematic equivalence"],
                "design_writes":False}

    @staticmethod
    def _validate_saved_placement_readback(plan, readback):
        if not isinstance(readback, list):
            raise DrawingError("Placement save result omitted its complete component readback.")
        baseline_components = plan["baseline"].get("components")
        operations = plan.get("operations")
        if not isinstance(baseline_components, list) or not isinstance(operations, list):
            raise DrawingError("Placement plan omitted its component baseline or operation inventory.")
        baseline_by_id = {component.get("id"): component for component in baseline_components}
        actual_by_id = {component.get("id"): component for component in readback if isinstance(component, dict)}
        operation_by_id = {operation.get("component_id"): operation for operation in operations}
        if (len(actual_by_id) != len(readback) or set(actual_by_id) != set(baseline_by_id)
                or set(operation_by_id) != set(baseline_by_id)):
            raise DrawingError("Saved placement readback does not cover the exact unique component inventory.")

        def uuid_of(value):
            return value.get("uuid") if isinstance(value, dict) else None

        def library_uuid_of(value):
            return value.get("libraryUuid") if isinstance(value, dict) else None

        def close(actual, expected, tolerance):
            return (not isinstance(actual, bool) and isinstance(actual, (int, float))
                    and math.isfinite(actual) and abs(actual - expected) <= tolerance)

        pad_count = 0
        for component_id, baseline in baseline_by_id.items():
            actual = actual_by_id[component_id]
            operation = operation_by_id[component_id]
            if (actual.get("designator") != baseline.get("designator")
                    or actual.get("device_uuid", uuid_of(actual.get("device"))) != uuid_of(baseline.get("device"))
                    or actual.get("device_library_uuid", library_uuid_of(actual.get("device"))) != library_uuid_of(baseline.get("device"))
                    or actual.get("footprint_uuid", uuid_of(actual.get("footprint"))) != uuid_of(baseline.get("footprint"))
                    or actual.get("footprint_library_uuid", library_uuid_of(actual.get("footprint"))) != library_uuid_of(baseline.get("footprint"))
                    or actual.get("locked") != baseline.get("locked")
                    or actual.get("layer") != operation.get("layer")
                    or not close(actual.get("x"), operation["x"], 0.02)
                    or not close(actual.get("y"), operation["y"], 0.02)
                    or not close(actual.get("rotation"), operation["rotation"], 0.001)):
                raise DrawingError(f"Saved placement readback differs for component {component_id}.")
            before_pads = baseline.get("pads")
            after_pads = actual.get("pads")
            if not isinstance(before_pads, list) or not isinstance(after_pads, list) or len(before_pads) != len(after_pads):
                raise DrawingError(f"Saved placement Pad inventory differs for component {component_id}.")
            before_by_id = {pad.get("id"): pad for pad in before_pads if isinstance(pad, dict)}
            after_by_id = {pad.get("id"): pad for pad in after_pads if isinstance(pad, dict)}
            if len(before_by_id) != len(before_pads) or set(before_by_id) != set(after_by_id):
                raise DrawingError(f"Saved placement physical Pad identities differ for component {component_id}.")
            side_changed = operation["layer"] != baseline.get("layer")
            for pad_id, old_pad in before_by_id.items():
                new_pad = after_by_id[pad_id]
                expected_layer = operation["layer"] if old_pad.get("layer") == baseline.get("layer") else old_pad.get("layer")
                if (new_pad.get("number") != old_pad.get("number") or new_pad.get("net") != old_pad.get("net")
                        or new_pad.get("layer") != expected_layer):
                    raise DrawingError(f"Saved placement Pad semantics differ for {component_id}/{pad_id}.")
                pad_count += 1
            if not _placement_pad_positions_match(
                operation.get("expected_pad_positions"), after_pads
            ):
                raise DrawingError(f"Saved placement Pad coordinates differ from source geometry for {component_id}.")
            for pad_id, old_pad in before_by_id.items():
                new_pad = after_by_id[pad_id]
                if any(new_pad[key] != old_pad.get(key)
                       for key in ("pad_shape", "hole", "metallization")):
                    raise DrawingError(f"Saved placement native Pad geometry changed for {component_id}/{pad_id}.")
        return {"component_count": len(actual_by_id), "physical_pad_count": pad_count}

    def _verify_placement_candidate_in_fresh_session(
        self, record, plan, expected_readback, saved_source_sha256, saved_semantic_source_sha256
    ):
        if not re.fullmatch(r"[0-9a-f]{64}", saved_semantic_source_sha256 or ""):
            raise DrawingError("Saved placement semantic source digest is invalid.")
        plan_id = plan["plan_id"]
        attempt_path = self.safe(self.base / "plans" / f"{plan_id}.reopen.attempt.json")
        result_path = self.safe(self.base / "plans" / f"{plan_id}.reopen.result.json")
        if attempt_path.exists() or result_path.exists():
            raise DrawingError("Placement independent-reopen attempt already exists; inspect its saved evidence.")
        attempt = {"plan_id": plan_id, "copy_id": plan["copy_id"], "project_uuid": plan["target"]["expected_project_uuid"],
                   "pcb_uuid": plan["target"]["pcb_uuid"], "candidate_id": plan["placement_candidate_id"],
                   "placement_evidence": plan.get("placement_evidence"),
                   "status": "started", "saved_source_sha256": saved_source_sha256,
                   "saved_semantic_source_sha256": saved_semantic_source_sha256,
                   "started_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        self.write(attempt_path, attempt)
        session_id = None
        close_result = None
        try:
            old_session_id = record.get("session_id")
            copy_index = None
            open_arguments = ["open", "--headless"]
            if record.get("path"):
                copy_id = identity(plan["copy_id"])
                copy_record_path = self.safe(self.base / "copies" / f"{copy_id}.json")
                copy_index = self.safe(record["path"])
                if (copy_index.suffix.casefold() not in {".eprj2", ".eprj3"} or not copy_index.is_file()
                        or not copy_index.is_relative_to(self.base / "copies" / copy_id)
                        or self.load(copy_record_path) != record):
                    raise DrawingError("The exact saved native-copy registration changed before reopen.")
                resolved_index = copy_index.resolve()

                def verify_copy_session(session, operation):
                    listing = self.client._run_cli(["session", "list"], operation, timeout_seconds=60)
                    rows = listing.get("value")
                    if listing.get("status") != "ok" or not isinstance(rows, list):
                        raise DrawingError("The exact native-copy session inventory could not be read.")
                    matching_path = [row for row in rows if isinstance(row, dict)
                                     and row.get("status") == "alive" and isinstance(row.get("path"), str)
                                     and Path(row["path"]).resolve() == resolved_index]
                    if (len(matching_path) != 1 or matching_path[0].get("sessionId") != session
                            or matching_path[0].get("origin") != "cli" or matching_path[0].get("headless") is not True):
                        raise DrawingError("The saved project path must have one exact managed headless CLI session.")

                verify_copy_session(old_session_id, "placement_verify_previous_session_path")
                close_result = self.client._run_cli(["session", "close", "--session", old_session_id, "--destroy", "true"],
                    "placement_release_previous_session", timeout_seconds=60)
                closed = close_result.get("value")
                if close_result.get("status") != "ok" or not isinstance(closed, dict) or closed.get("status") != "closed":
                    raise DrawingError("Previous managed placement session did not close before independent reopen.")
                attempt.update({"previous_session_id": old_session_id, "previous_session_closed": True})
                self.rewrite(attempt_path, {**attempt, "status": "previous_session_closed"})
                open_arguments = ["open", "--path", str(copy_index), "--headless", "true"]
            opened = self.client._run_cli(open_arguments, "placement_open_fresh_verification_session", timeout_seconds=60)
            opened_value = opened.get("value")
            if (opened.get("status") != "ok" or not isinstance(opened_value, dict)
                    or not isinstance(opened_value.get("sessionId"), str) or not opened_value["sessionId"]):
                raise DrawingError("Fresh placement verification session did not open unambiguously.")
            session_id = opened_value["sessionId"]
            if session_id == old_session_id:
                raise DrawingError("Fresh placement verification reused the pre-save EDA session.")
            self.rewrite(attempt_path, {**attempt, "status": "opened_verification_session", "verification_session_id": session_id})
            if copy_index is None:
                project_open = self.client.invoke_script("open_project_by_uuid", session_id,
                    {"expected_project_uuid": attempt["project_uuid"]}, backend="cli", timeout_seconds=60)
                project_value = project_open.get("value")
                if not isinstance(project_value, dict) or project_value.get("ok") is not True or project_value.get("project_uuid") != attempt["project_uuid"]:
                    raise DrawingError("Saved native placement project did not open in the fresh session.")
            else:
                verify_copy_session(session_id, "placement_verify_fresh_session_path")
            pcb_open = self.client.invoke_script("open_project_pcb", session_id,
                {"expected_project_uuid": attempt["project_uuid"], "pcb_uuid": attempt["pcb_uuid"]},
                backend="cli", timeout_seconds=60)
            pcb_value = pcb_open.get("value")
            if (not isinstance(pcb_value, dict) or pcb_value.get("ok") is not True
                    or pcb_value.get("project_uuid") != attempt["project_uuid"]
                    or pcb_value.get("pcb_uuid") != attempt["pcb_uuid"]
                    or pcb_value.get("board_name") != plan.get("board_name")):
                raise DrawingError("Exact saved placement PCB did not reopen in the fresh session.")
            current = self.client.invoke_script("drawing_state", session_id,
                {"expected_project_uuid": attempt["project_uuid"], "pcb_uuid": attempt["pcb_uuid"]},
                backend="cli", timeout_seconds=90)
            state = current.get("value")
            if not isinstance(state, dict) or state.get("ok") is not True:
                raise DrawingError("Fresh placement readback did not return a complete PCB snapshot.")
            reopened_semantic_source_sha256 = state.get("semantic_source_sha256")
            if (not isinstance(reopened_semantic_source_sha256, str)
                    or not re.fullmatch(r"[0-9a-f]{64}", reopened_semantic_source_sha256)
                    or reopened_semantic_source_sha256 != saved_semantic_source_sha256):
                raise DrawingError("Independent reopen PCB semantic source differs from the saved placement snapshot.")
            for field in ("nets", "layers", "outline_primitive_ids", "visual_geometry"):
                if state.get(field) != plan["baseline"].get(field):
                    raise DrawingError(f"Independent reopen changed the saved PCB {field} inventory.")
            counts = self._validate_saved_placement_readback(plan, expected_readback)
            reopened_counts = self._validate_saved_placement_readback(plan, state.get("components"))
            if reopened_counts != counts:
                raise DrawingError("Independent reopen component or physical Pad counts differ from saved readback.")
            expected_by_id = {component["id"]: component for component in expected_readback}
            reopened_by_id = {component["id"]: component for component in state["components"]}
            uuid_of = lambda value: value.get("uuid") if isinstance(value, dict) else None
            library_uuid_of = lambda value: value.get("libraryUuid") if isinstance(value, dict) else None
            close = self._placement_readback_close
            for component_id in expected_by_id:
                expected = expected_by_id[component_id]
                reopened = reopened_by_id[component_id]
                if (expected["designator"] != reopened.get("designator")
                        or expected["device_uuid"] != uuid_of(reopened.get("device"))
                        or expected["device_library_uuid"] != library_uuid_of(reopened.get("device"))
                        or expected["footprint_uuid"] != uuid_of(reopened.get("footprint"))
                        or expected["footprint_library_uuid"] != library_uuid_of(reopened.get("footprint"))
                        or expected["layer"] != reopened.get("layer")
                        or expected["locked"] != reopened.get("locked")
                        or not close(expected["x"], reopened.get("x"), 0.02)
                        or not close(expected["y"], reopened.get("y"), 0.02)
                        or not close(expected["rotation"], reopened.get("rotation"), 0.001)):
                    raise DrawingError(f"Independent reopen pose or library mapping differs for {component_id}.")
                expected_pads = {pad["id"]: pad for pad in expected["pads"]}
                reopened_pads = {pad["id"]: pad for pad in reopened["pads"]}
                if set(expected_pads) != set(reopened_pads):
                    raise DrawingError(f"Independent reopen physical Pad IDs differ for {component_id}.")
                for pad_id, expected_pad in expected_pads.items():
                    reopened_pad = reopened_pads[pad_id]
                    if (expected_pad["number"] != reopened_pad.get("number")
                            or expected_pad["net"] != reopened_pad.get("net")
                            or expected_pad["layer"] != reopened_pad.get("layer")
                            or not close(expected_pad["x"], reopened_pad.get("x"), 0.15)
                            or not close(expected_pad["y"], reopened_pad.get("y"), 0.15)):
                        raise DrawingError(f"Independent reopen physical Pad readback differs for {component_id}/{pad_id}.")

            if copy_index is None:
                sessions = self.client.list_sessions()
                session_rows = sessions.get("sessions") if isinstance(sessions, dict) else None
                if not any(item.get("session_id") == session_id and item.get("status") == "alive"
                           for item in session_rows or [] if isinstance(item, dict)):
                    raise DrawingError("Fresh placement verification session is not alive after readback.")
            else:
                verify_copy_session(session_id, "placement_verify_final_session_path")
                if self.load(copy_record_path) != record:
                    raise DrawingError("The saved native-copy registration changed during independent reopen.")
                self.rewrite(copy_record_path, {**record, "session_id": session_id,
                    "session_origin": "cli", "session_headless": True, "previous_session_id": old_session_id})
            evidence = {**attempt, "status": "placement_reopen_verified", "verification_session_id": session_id,
                "opened_project_uuid": attempt["project_uuid"], "opened_pcb_uuid": attempt["pcb_uuid"],
                "candidate_id": plan["placement_candidate_id"], "component_count": counts["component_count"],
                "physical_pad_count": counts["physical_pad_count"],
                "reopened_source_sha256": state.get("source_sha256"),
                "expected_saved_source_sha256": saved_source_sha256,
                "reopened_semantic_source_sha256": reopened_semantic_source_sha256,
                "expected_saved_semantic_source_sha256": saved_semantic_source_sha256,
                "native_copy_session_rebound": copy_index is not None,
                "session_close": close_result}
            self.write(result_path, evidence)
            return {"status": evidence["status"], "receipt_path": result_path.relative_to(self.root).as_posix(),
                    "receipt_sha256": digest(result_path.read_bytes()), "component_count": counts["component_count"],
                    "physical_pad_count": counts["physical_pad_count"], "verification_session_id": session_id}
        except Exception as exc:
            failure = {**attempt, "status": "recovery_required", "verification_session_id": session_id,
                       "error_type": type(exc).__name__, "error_message_sha256": digest(str(exc).encode("utf-8", "replace"))}
            if not result_path.exists():
                self.write(result_path, failure)
            raise DrawingError("Independent placement reopen did not verify; inspect the saved receipt before any retry.") from exc

    @staticmethod
    def _placement_readback_close(actual, expected, tolerance):
        return (not isinstance(actual, bool) and isinstance(actual, (int, float))
                and math.isfinite(actual) and abs(actual - expected) <= tolerance)

    def apply(self,plan_id):
        pid=identity(plan_id);plan=self.load(self.base/"plans"/f"{pid}.json")
        integrity=self.load(self.base/"plans"/f"{pid}.sha256.json")
        if digest(json.dumps(plan,ensure_ascii=False,sort_keys=True,allow_nan=False).encode())!=integrity["sha256"]:
            raise DrawingError("Saved plan changed; prepare a new plan.")
        receipt=self.base/"plans"/f"{pid}.result.json"
        if receipt.exists():return self.load(receipt)
        record=self._copy_record(plan['copy_id'])
        self.bound(record)
        placement_candidate=plan.get("operation_profile")=="placement_candidate"
        validate_operations(plan["operations"],plan["constraints"],plan["baseline"],
                            maximum_operations=64 if placement_candidate else 20)
        # Exclusive attempt file survives crashes/timeouts. Replays never issue another write.
        attempt=self.safe(self.base/"plans"/f"{pid}.attempt.json")
        if attempt.exists():return {"status":"recovery_required","plan_id":pid,"reason":"A previous write attempt has an unknown outcome; inspect the copy and baseline before making a new plan."}
        self.write(attempt,{"plan_id":pid,"copy_id":plan["copy_id"]})
        args={**plan["target"],"expected_source_sha256":plan["baseline"]["source_sha256"],"plan_id":pid,
              "operations":plan["operations"],"constraints":plan["constraints"]}
        if plan.get("operation_profile") == "placement_candidate":
            args["operation_profile"] = "placement_candidate"
            args["placement_candidate_id"] = plan["placement_candidate_id"]
            args["expected_component_ids"] = plan["expected_component_ids"]
        try:
            result=self.client.invoke_script("apply_drawing_batch",record["session_id"],args,
                backend="cli",timeout_seconds=100)
        except Exception as exc:
            failure={"status":"recovery_required","plan_id":pid,"copy_id":plan["copy_id"],
                "reason":str(exc)[:500],"error_type":type(exc).__name__,
                "attempted_eda_action":"apply_drawing_batch"}
            self.write(receipt,failure)
            raise DrawingError("Fixed drawing apply did not return a complete result; inspect the saved receipt before continuing.") from exc
        value=result.get("value")
        if not isinstance(value,dict):value={"ok":False,"status":"recovery_required",
            "reason":"No complete result; do not retry automatically.",
            "transport_status":result.get("status"),"business_status":result.get("business_status"),
            "transport_reason":result.get("reason"),"evidence":result.get("evidence")}
        if value.get("ok") is True:
            post=value.get("source")
            if (not isinstance(post,str) or digest(post.encode())!=value.get("source_sha256")
                    or plan.get("operation_profile")=="placement_candidate"
                    and (value.get("saved_to_native_project") is not True
                         or not re.fullmatch(r"[0-9a-f]{64}",value.get("semantic_source_sha256") or ""))):
                value={"ok":False,"status":"recovery_required","reason":"Post-write snapshot did not validate."}
            else:
                after_record={"source":post,"sha256":value["source_sha256"]}
                if plan.get("operation_profile")=="placement_candidate":
                    try:
                        counts=self._validate_saved_placement_readback(plan,value.get("placement_readback"))
                    except DrawingError as exc:
                        value={"ok":False,"status":"recovery_required","reason":str(exc),
                               "committed":True,"saved_to_native_project":True}
                    else:
                        after_record["placement_readback"]=value["placement_readback"]
                        after_record["placement_readback_counts"]=counts
                if value.get("ok") is True:
                    self.write(self.base/"plans"/f"{pid}.after.json",after_record)
                value={k:v for k,v in value.items() if k!="source"}
        if plan.get("operation_profile")=="placement_candidate" and value.get("ok") is True:
            try:
                reopen=self._verify_placement_candidate_in_fresh_session(
                    record,plan,value["placement_readback"],value["source_sha256"],
                    value["semantic_source_sha256"])
            except DrawingError as exc:
                value={"ok":False,"status":"recovery_required","reason":str(exc),
                       "committed":True,"saved_to_native_project":True,
                       "independent_reopen_verified":False}
            else:
                value["independent_reopen_verified"]=True
                value["independent_reopen_receipt_path"]=reopen["receipt_path"]
                value["independent_reopen_receipt_sha256"]=reopen["receipt_sha256"]
                value["verification_session_id"]=reopen["verification_session_id"]
        final={**value,"plan_id":pid,"copy_id":plan["copy_id"],"baseline_backup":f"local/drawing/plans/{pid}.json"}
        self.write(receipt,final)
        return final

    def rebuild_copper(self,copy_id,pcb_uuid):
        cid=identity(copy_id);record=self._copy_record(cid)
        if record.get("workspace_kind")!="gui_test_copy" or record.get("status")!="active":
            raise DrawingError("Copper rebuild requires an active registered GUI test copy.")
        self._require_registered_test_pcb(record,pcb_uuid)
        project_uuid=record.get("project_uuid")
        if not isinstance(project_uuid,str) or not project_uuid:
            raise DrawingError("Registered working-copy project UUID is absent.")
        target={"pcb_uuid":pcb_uuid,"expected_project_uuid":project_uuid}
        environment=self.invoke(record,"inspect_environment",{})
        required={"pcb_PrimitivePour.getAll","pcb_PrimitivePoured.getAll",
                  "pcb_Document.beginCommandGroup","pcb_Document.commitCommandGroup",
                  "pcb_Document.rollbackCommandGroup"}
        absent=sorted(name for name in required if environment.get("capabilities",{}).get(name) is not True)
        if absent:raise DrawingError("This EDA runtime lacks native copper readback/command-group APIs: "+", ".join(absent))
        self.invoke(record,"focus_working_copy",target)
        initial=self.invoke(record,"inspect_copper",target)
        source_sha=initial.get("source_sha256")
        non_pour_sha=initial.get("non_pour_source_sha256")
        if not re.fullmatch(r"[0-9a-f]{64}",source_sha or "") or not re.fullmatch(r"[0-9a-f]{64}",non_pour_sha or ""):
            raise DrawingError("The registered copy source digest could not be verified.")
        if initial.get("editor_version")!="4.1.100":
            raise DrawingError("Per-pour copper rebuild has only been qualified on the current Pro 4.1.100 runtime.")
        if initial.get("batch_rebuild_supported") is True:
            raise DrawingError("This runtime exposes the qualified batch API; the Pro 4.1.100 per-pour path is not selected.")
        if initial.get("all_pours_instance_rebuild_supported") is not True or initial.get("all_pours_fill_readback_supported") is not True:
            raise DrawingError("One or more pour instances lack rebuild or fill-readback APIs.")
        layers=initial.get("enabled_copper_layers")
        copper_layers=sum(1 for layer in layers if isinstance(layer,dict)) if isinstance(layers,list) else 0
        if copper_layers!=4:
            raise DrawingError("Native copper rebuild for this stage requires a four-copper-layer copy.")
        plane_layers=initial.get("enabled_internal_plane_layers")
        if not isinstance(plane_layers,list):
            raise DrawingError("Enabled internal-plane inventory is unavailable.")
        if plane_layers:
            raise DrawingError("Per-pour rebuild cannot rebuild enabled inner-plane fills on Pro 4.1.100.")
        pours=initial.get("pours")
        if not isinstance(pours,list) or not pours:
            raise DrawingError("Target copy has no native copper-pour outlines to rebuild.")
        if len(pours)>64 or len({pour.get("primitive_id") for pour in pours})!=len(pours):
            raise DrawingError("Copper-pour inventory has duplicate identities or exceeds the stage limit.")
        for pour in pours:
            if (not isinstance(pour.get("primitive_id"),str) or not pour["primitive_id"] or
                    type(pour.get("layer")) is not int or not isinstance(pour.get("net"),str) or
                    pour.get("current_fill_count")!=pour.get("currently_filled_count") or
                    type(pour.get("current_fill_count")) is not int or pour["current_fill_count"]<=0):
                raise DrawingError("Native pour inventory has an unknown/empty current fill; refusing a blind rebuild.")
        run_id=uuid.uuid4().hex
        run_path=self.safe(self.base/"plans"/f"copper-run-{run_id}.json")
        run={"status":"started","run_id":run_id,"copy_id":cid,"pcb_uuid":pcb_uuid,
            "project_uuid":project_uuid,"runtime":initial["editor_version"],"baseline_source_sha256":source_sha,
            "non_pour_source_sha256":non_pour_sha,"initial_pour_outline_count":len(pours),
            "initial_poured_region_count":initial.get("poured_region_count"),"expected_pours":pours,
            "attempts":[],"drc":None,"ratlines":None}
        self.write(run_path,run)
        for index,expected_pour in enumerate(pours):
            current=self.invoke(record,"inspect_copper",{**target,"pour_id":expected_pour["primitive_id"]})
            current_source=current.get("source_sha256")
            if (current.get("ok") is not True or current.get("non_pour_source_sha256")!=non_pour_sha or
                    not isinstance(current_source,str) or not re.fullmatch(r"[0-9a-f]{64}",current_source) or
                    current.get("pour_outline_count")!=len(pours) or current.get("inspected_pour_count")!=1):
                run.update({"status":"recovery_required","stop_reason":"PCB source or copper inventory changed during sequential per-pour rebuild.","completed_pours":index})
                self.rewrite(run_path,run)
                return run
            current_matches=[item for item in current.get("pours",[]) if item.get("primitive_id")==expected_pour["primitive_id"]]
            if (len(current_matches)!=1 or current_matches[0].get("layer")!=expected_pour.get("layer") or
                    current_matches[0].get("net")!=expected_pour.get("net") or
                    current_matches[0].get("current_fill_count")!=current_matches[0].get("currently_filled_count")):
                run.update({"status":"recovery_required","stop_reason":"Expected pour identity or fill-state changed before its attempt.","completed_pours":index})
                self.rewrite(run_path,run)
                return run
            attempt_id=uuid.uuid4().hex
            attempt_path=self.safe(self.base/"plans"/f"copper-{attempt_id}.attempt.json")
            result_path=self.safe(self.base/"plans"/f"copper-{attempt_id}.result.json")
            self.write(attempt_path,{"attempt_id":attempt_id,"run_id":run_id,"copy_id":cid,"pcb_uuid":pcb_uuid,
                "pour_id":expected_pour["primitive_id"],"layer":expected_pour["layer"],"net":expected_pour["net"],
                "source_sha256_before":current_source,"non_pour_source_sha256":non_pour_sha,"status":"started"})
            try:
                response=self.client.invoke_script("rebuild_one_copper_pour",record["session_id"],
                    {**target,"expected_source_sha256":current_source,"expected_non_pour_sha256":non_pour_sha,
                     "pour_id":expected_pour["primitive_id"],"expected_layer":expected_pour["layer"],
                     "expected_net":expected_pour["net"],"attempt_id":attempt_id},backend="cli")
            except Exception as exc:
                failure={"status":"recovery_required","attempt_id":attempt_id,"run_id":run_id,"copy_id":cid,
                    "pcb_uuid":pcb_uuid,"pour_id":expected_pour["primitive_id"],
                    "reason":f"Native per-pour action outcome is unknown ({type(exc).__name__})."}
                self.write(result_path,failure)
                run.update({"status":"recovery_required","stop_reason":failure["reason"],"completed_pours":index,
                    "unknown_attempt_id":attempt_id})
                self.rewrite(run_path,run)
                return run
            value=response.get("value") if isinstance(response,dict) else None
            if (not isinstance(value,dict) or value.get("ok") is not True or value.get("status")!="completed" or
                    value.get("project_uuid")!=project_uuid or value.get("pcb_uuid")!=pcb_uuid or
                    value.get("pour_id")!=expected_pour["primitive_id"] or value.get("expected_layer")!=expected_pour["layer"] or
                    value.get("expected_net")!=expected_pour["net"] or value.get("attempt_id")!=attempt_id or
                    value.get("source_sha256_before")!=current_source or
                    value.get("expected_non_pour_sha256")!=non_pour_sha or value.get("source_identity_stable") is not True or
                    value.get("copper_rebuilt") is not True or not isinstance(value.get("fill_after"),dict) or
                    value["fill_after"].get("filled_count")!=value["fill_after"].get("fill_count") or
                    value["fill_after"].get("fill_count",0)<=0):
                rolled_back=isinstance(value,dict) and value.get("status")=="rejected" and value.get("rollback_verified") is True
                failure={"status":"attempt_rolled_back" if rolled_back else "recovery_required",
                    "attempt_id":attempt_id,"run_id":run_id,"copy_id":cid,
                    "pcb_uuid":pcb_uuid,"pour_id":expected_pour["primitive_id"],
                    "reason":"Native per-pour result or fill readback did not satisfy the verified contract.",
                    "action_result":value if isinstance(value,dict) else None}
                self.write(result_path,failure)
                run.update({"status":"copper_rebuild_stopped_after_verified_rollback" if rolled_back else "recovery_required",
                    "stop_reason":failure["reason"],"completed_pours":index,
                    "failed_pour_id":expected_pour["primitive_id"],"attempt_id":attempt_id})
                self.rewrite(run_path,run)
                return run
            completed={"status":"pour_rebuilt","attempt_id":attempt_id,"run_id":run_id,"copy_id":cid,
                "pcb_uuid":pcb_uuid,"pour_id":expected_pour["primitive_id"],"layer":expected_pour["layer"],
                "net":expected_pour["net"],"source_sha256_before":current_source,
                "source_sha256_after":value.get("source_sha256_after"),"fill_before":value.get("fill_before"),
                "fill_after":value["fill_after"],"command_group_id":value.get("command_group_id"),
                "source_identity_stable":True,"ratline_checked":False,"drc_run":False}
            self.write(result_path,completed)
            run["attempts"].append({"attempt_id":attempt_id,"pour_id":expected_pour["primitive_id"],
                "layer":expected_pour["layer"],"net":expected_pour["net"],"result_status":"pour_rebuilt",
                "source_sha256_before":current_source,"source_sha256_after":value.get("source_sha256_after")})
            self.rewrite(run_path,run)
        final_copper=self.invoke(record,"inspect_copper",target)
        if (final_copper.get("ok") is not True or final_copper.get("non_pour_source_sha256")!=non_pour_sha or
                len(final_copper.get("pours",[]))!=len(pours) or any(
                    item.get("current_fill_count",0)<=0 or item.get("current_fill_count")!=item.get("currently_filled_count")
                    for item in final_copper.get("pours",[]))):
            run.update({"status":"recovery_required","stop_reason":"Final native copper fill inventory is incomplete or changed."})
            self.rewrite(run_path,run)
            return run
        final_by_id={item.get("primitive_id"):item for item in final_copper["pours"]}
        if any(expected.get("primitive_id") not in final_by_id or
               final_by_id[expected["primitive_id"]].get("layer")!=expected.get("layer") or
               final_by_id[expected["primitive_id"]].get("net")!=expected.get("net")
               for expected in pours):
            run.update({"status":"recovery_required","stop_reason":"Final copper-pour IDs, nets or layers differ from the registered baseline."})
            self.rewrite(run_path,run)
            return run
        drc=self.invoke(record,"inspect_drc",{**target,"expected_document_uuid":pcb_uuid,"run":True})
        ratlines=self.invoke(record,"inspect_ratlines",{**target,"expected_document_uuid":pcb_uuid})
        run["final_source_sha256"]=final_copper.get("source_sha256")
        run["final_pour_outline_count"]=len(final_copper["pours"])
        run["final_filled_region_count"]=sum(item["currently_filled_count"] for item in final_copper["pours"])
        run["drc"]={key:drc.get(key) for key in ("status","fresh_result","native_check_passed","state","total_count","failed_items","checked_at")}
        run["ratlines"]={key:ratlines.get(key) for key in ("status","unrouted_total","routing_complete")}
        clean_drc=drc.get("fresh_result") is True and drc.get("native_check_passed") is True and drc.get("failed_items")==0
        zero_ratlines=ratlines.get("unrouted_total")==0 and ratlines.get("routing_complete") is True
        run["status"]="copper_rebuilt_checks_passed" if clean_drc and zero_ratlines else "copper_rebuilt_checks_failed"
        run["drc_violations_zero"]=clean_drc
        run["unrouted_connections_zero"]=zero_ratlines
        run["run_id"]=run_id
        run["copy_id"]=cid
        run["artifact_path"]=run_path.relative_to(self.root).as_posix()
        self.rewrite(run_path,run)
        return run

    def export(self,plan_id):
        pid=identity(plan_id)
        plan=self.load(self.base/"plans"/f"{pid}.json")
        result=self.load(self.base/"plans"/f"{pid}.result.json")
        if result.get("ok") is not True or not re.fullmatch(r"[0-9a-f]{64}",result.get("source_sha256","")):
            raise DrawingError("Only a verified applied plan can be exported.")
        record=self._copy_record(plan['copy_id'])
        path=self.safe(self.base/"exports"/f"{pid}-{uuid.uuid4().hex}.epro2")
        path.parent.mkdir(parents=True,exist_ok=True)
        observed=self.invoke(record,"export_drawing_copy",{**plan["target"],"expected_source_sha256":result["source_sha256"],"artifact_path":str(path)})
        if not path.is_file() or not 0<path.stat().st_size<=80*1024*1024:raise DrawingError("Export not present on disk within size limit.")
        if digest(path.read_bytes())!=observed.get("archive_sha256") or path.stat().st_size!=observed.get("bytes"):
            raise DrawingError("Disk export differs from native export digest.")
        with zipfile.ZipFile(path) as archive:
            entries=archive.infolist()
            if len(entries)>10000 or sum(i.file_size for i in entries)>200*1024*1024 or any(i.flag_bits&1 for i in entries):
                raise DrawingError("Export is encrypted or exceeds archive inspection limits.")
            if archive.testzip() is not None:raise DrawingError("Export failed ZIP CRC check.")
            if not any(i.filename.endswith('.epru') for i in entries):raise DrawingError("Export has no native project stream.")
        evidence={"status":"exported","plan_id":pid,"path":path.relative_to(self.root).as_posix(),
                  "sha256":observed["archive_sha256"],"bytes":observed["bytes"],"zip_crc_verified":True,
                  "native_reopen_verified":False,"drc_required":True}
        self.write(path.with_suffix('.evidence.json'),evidence)
        return evidence

    def preview_routing(self,copy_id,pcb_uuid,routing_nets,layers):
        cid=identity(copy_id)
        if not isinstance(pcb_uuid,str) or not 1<=len(pcb_uuid)<=256:raise DrawingError("Explicit PCB UUID required.")
        if not isinstance(routing_nets,list) or not 1<=len(routing_nets)<=64 or any(not isinstance(n,str) or not n for n in routing_nets):
            raise DrawingError("Select 1..64 literal existing network names.")
        if len(set(routing_nets))!=len(routing_nets):raise DrawingError("Routing network list contains duplicates.")
        if not isinstance(layers,list) or not 1<=len(layers)<=8 or any(type(v) is not int for v in layers):
            raise DrawingError("Select 1..8 signal layer IDs.")
        if len(set(layers))!=len(layers):raise DrawingError("Routing layer list contains duplicates.")
        record=self._copy_record(cid)
        self._require_registered_test_pcb(record,pcb_uuid)
        project={"project_uuid":record.get("project_uuid")}
        if not project["project_uuid"]:project=self.load(self.base/"copies"/f"{cid}.identity.json")
        env=self.invoke(record,"inspect_environment",{})
        capabilities=env.get("capabilities",{})
        required={"pcb_Document.startAutoRouting","pcb_Document.getAutoJobStatus","pcb_Document.cancelAutoJob",
                  "pcb_Document.getAutoJobLog","pcb_Document.getRatlines"}
        absent=sorted(method for method in required if capabilities.get(method) is not True)
        if absent:raise DrawingError("This EDA version lacks native router job APIs: "+", ".join(absent))
        target={"pcb_uuid":pcb_uuid,"expected_project_uuid":project["project_uuid"]}
        self.invoke(record,"focus_working_copy",target)
        snap=self.invoke(record,"drawing_state",target)
        names=set(snap.get("nets",[]));layer_map={l["id"]:l for l in snap.get("layers",[])}
        if any(n not in names for n in routing_nets):raise DrawingError("Routing preview references an absent net.")
        for layer in layers:
            item=layer_map.get(layer,{})
            if item.get("type")!="SIGNAL" or item.get("layerStatus") not in (1,2) or item.get("locked") is not False:
                raise DrawingError("Routing preview includes a disabled, locked or non-SIGNAL layer.")
        pid=uuid.uuid4().hex
        plan={"plan_id":pid,"copy_id":cid,"target":target,"routing_nets":routing_nets,"layers":layers,
              "baseline_source_sha256":snap["source_sha256"],"baseline_source":snap["source"],"rules_snapshot":snap["layers"],
              "strategy":{"engine":"JLCEDA native startAutoRouting","corner":"45deg","existing":"keep","optimization":"completion"},
              "status":"previewed"}
        self.write(self.base/"routes"/f"{pid}.json",plan)
        raw=json.dumps(plan,ensure_ascii=False,sort_keys=True,allow_nan=False).encode()
        self.write(self.base/"routes"/f"{pid}.sha256.json",{"sha256":digest(raw)})
        return {"status":"previewed","route_plan_id":pid,"copy_id":cid,"pcb_uuid":pcb_uuid,
                "routing_nets":routing_nets,"layers":layers,"baseline_sha256":snap["source_sha256"],
                "strategy":plan["strategy"],"writes_started":False,
                "not_checked":["obstacle avoidance in the native engine","routing constraints beyond saved EDA rules","DRC","schematic equivalence","impedance/SI/PI"]}

    def auto_layout_board(self,copy_id,pcb_uuid):
        cid=identity(copy_id);record=self._copy_record(cid)
        if record.get("workspace_kind")!="gui_test_copy" or record.get("status")!="active":
            raise DrawingError("Native auto-layout requires an active registered GUI test copy.")
        if not isinstance(pcb_uuid,str):raise DrawingError("Auto-layout requires an exact target PCB UUID.")
        self._require_registered_test_pcb(record,pcb_uuid)
        if pcb_uuid==record.get("pcb_uuid"):
            raise DrawingError("Auto-layout target must be a registered derived Board PCB document.")
        registry_path=self.safe(self.base/"board-creations"/f"{cid}.cleanup-documents.json")
        if not registry_path.is_file():raise DrawingError("Auto-layout target is not in the derived test-document registry.")
        registry=self.load(registry_path);documents=registry.get("documents")
        if (registry.get("copy_id")!=cid or registry.get("project_uuid")!=record.get("project_uuid") or
                not isinstance(documents,list)):
            raise DrawingError("Auto-layout cleanup registry is malformed or belongs to another project.")
        matches=[item for item in documents if isinstance(item,dict) and item.get("pcb_uuid")==pcb_uuid]
        if len(matches)!=1:
            raise DrawingError("Auto-layout target identity is absent or ambiguous in the cleanup registry.")
        layouts=self.safe(self.base/"layouts");layouts.mkdir(parents=True,exist_ok=True)
        for prior in layouts.glob("*.attempt.json"):
            attempt=self.load(prior)
            if (attempt.get("copy_id")==cid and attempt.get("pcb_uuid")==pcb_uuid and
                    attempt.get("native_engine")=="JLCEDA pcb_Document.startAutoLayout"):
                raise DrawingError("This target already has a native async auto-layout job; poll its exact attempt record.")
        target={"pcb_uuid":pcb_uuid,"expected_project_uuid":record["project_uuid"]}
        self.invoke(record,"open_project_pcb",target)
        environment=self.invoke(record,"inspect_environment",{"expected_document_uuid":pcb_uuid})
        required={"pcb_Document.startAutoLayout","pcb_Document.getAutoJobStatus","pcb_Document.getAutoJobLog"}
        absent=sorted(name for name in required if environment.get("capabilities",{}).get(name) is not True)
        if absent:raise DrawingError("This EDA runtime lacks verified native auto-layout job APIs: "+", ".join(absent))
        before=self.invoke(record,"drawing_state",target)
        source_sha=before.get("semantic_source_sha256")
        if not re.fullmatch(r"[0-9a-f]{64}",source_sha or ""):
            raise DrawingError("Native auto-layout source digest could not be verified.")
        attempt_id=uuid.uuid4().hex
        attempt_path=self.safe(layouts/f"{attempt_id}.attempt.json")
        result_path=self.safe(layouts/f"{attempt_id}.result.json")
        job_path=self.safe(layouts/f"{attempt_id}.job.json")
        attempt={"attempt_id":attempt_id,"copy_id":cid,"pcb_uuid":pcb_uuid,
                 "project_uuid":record["project_uuid"],"baseline_semantic_source_sha256":source_sha,
                 "component_count":len(before.get("components",[])),"native_engine":"JLCEDA pcb_Document.startAutoLayout",
                 "components": [{"id":item.get("id"),"designator":item.get("designator"),
                     "x":item.get("x"),"y":item.get("y"),"rotation":item.get("rotation"),"layer":item.get("layer"),
                     "device":item.get("device"),"footprint":item.get("footprint"),
                     "pads":[{"id":pad.get("id"),"number":pad.get("number"),"net":pad.get("net"),"layer":pad.get("layer")}
                         for pad in item.get("pads",[])]} for item in before.get("components",[])],
                 "nets":sorted(before.get("nets",[])),"layers":before.get("layers"),
                 "visual_geometry":before.get("visual_geometry"),"outline_ids":before.get("outline_primitive_ids")}
        self.write(attempt_path,attempt)
        try:
            response=self.client.invoke_script("start_native_auto_layout",record["session_id"],
                {**target,"expected_source_sha256":source_sha,"attempt_id":attempt_id},
                backend="cli",timeout_seconds=120)
            observed=response.get("value")
            if (not isinstance(observed,dict) or observed.get("ok") is not True or
                    not isinstance(observed.get("job_id"),str) or not observed.get("job_id")):
                result={"status":"recovery_required","attempt_id":attempt_id,"copy_id":cid,
                        "pcb_uuid":pcb_uuid,"reason":"Native auto-layout start did not return a verified job ID.",
                        "transport_status":response.get("status"),"action_response":observed}
                self.write(result_path,result);self.write(job_path,result)
                return result
            result={**observed,"status":"started","attempt_id":attempt_id,"copy_id":cid,
                    "baseline_component_count":len(before.get("components",[])),
                    "attempt_evidence":attempt_path.relative_to(self.root).as_posix()}
            self.write(job_path,result)
            return result
        except Exception as exc:
            if not result_path.exists():
                self.write(result_path,{"status":"recovery_required","attempt_id":attempt_id,
                    "copy_id":cid,"pcb_uuid":pcb_uuid,"project_uuid":record["project_uuid"],
                    "reason":str(exc)[:500]})
            raise DrawingError("Native auto-layout outcome is uncertain; inspect its result before retrying.") from exc

    def auto_layout_status(self,copy_id,attempt_id):
        cid=identity(copy_id);aid=identity(attempt_id);record=self._copy_record(cid)
        job_path=self.safe(self.base/"layouts"/f"{aid}.job.json")
        attempt_path=self.safe(self.base/"layouts"/f"{aid}.attempt.json")
        attempt=self.load(attempt_path);job=self.load(job_path)
        if (attempt.get("copy_id")!=cid or attempt.get("attempt_id")!=aid or
                attempt.get("native_engine")!="JLCEDA pcb_Document.startAutoLayout" or
                job.get("copy_id")!=cid or job.get("attempt_id")!=aid):
            raise DrawingError("Native auto-layout attempt identity does not match the registered copy.")
        if not isinstance(job.get("job_id"),str) or not job["job_id"]:
            raise DrawingError("The native auto-layout attempt has no verified job ID; no retry is allowed.")
        self.bound(record)
        target={"pcb_uuid":attempt["pcb_uuid"],"expected_project_uuid":attempt["project_uuid"]}
        response=self.client.invoke_script("native_auto_layout_status",record["session_id"],
            {**target,"expected_source_sha256":attempt["baseline_semantic_source_sha256"],
             "job_id":job["job_id"]},backend="cli")
        observed=response.get("value")
        if not isinstance(observed,dict) or observed.get("ok") is not True:
            raise DrawingError("Native auto-layout status could not be verified: "+str(observed.get("reason") if isinstance(observed,dict) else response.get("status")))
        status=observed.get("job_state")
        if status not in {"queued","running","completed","canceled","failed"}:
            raise DrawingError("Native auto-layout returned an unsupported job state.")
        result={**job,**observed,"status":"running" if status in {"queued","running"} else status,
                "terminal":status in {"completed","canceled","failed"}}
        if result["terminal"]:
            expected={item["id"]:item for item in attempt.get("components",[]) if isinstance(item,dict) and isinstance(item.get("id"),str)}
            actual={item.get("id"):item for item in observed.get("component_poses",[]) if isinstance(item,dict) and isinstance(item.get("id"),str)}
            identity_match=set(expected)==set(actual)
            pad_net_match=identity_match and all(
                item.get("designator")==actual[key].get("designator") and
                item.get("device")==actual[key].get("device") and
                item.get("footprint")==actual[key].get("footprint") and
                item.get("pads")==actual[key].get("pads") for key,item in expected.items())
            before_geometry=attempt.get("visual_geometry") or {}
            after_geometry=observed.get("visual_geometry") or {}
            geometry_stable=(all(before_geometry.get(key)==after_geometry.get(key)
                for key in ("track_count","via_count","pour_outline_count")) and
                attempt.get("outline_ids")==observed.get("outline_primitive_ids"))
            before_layers={layer.get("id"):layer for layer in attempt.get("layers",[]) if isinstance(layer,dict)}
            after_layers={layer.get("id"):layer for layer in observed.get("layers",[]) if isinstance(layer,dict)}
            layer_stable=before_layers==after_layers
            moved=sum(1 for key,item in expected.items() if identity_match and any(
                item.get(field)!=actual[key].get(field) for field in ("x","y","rotation","layer")))
            job_completed=status=="completed"
            nonpartial=observed.get("partial") is not True
            no_job_error=observed.get("error") is None
            result.update({"readback_component_count":len(actual),"expected_component_count":len(expected),
                "component_identity_stable":identity_match,"pad_device_footprint_stable":pad_net_match,
                "layer_inventory_stable":layer_stable,"preexisting_geometry_stable":geometry_stable,
                "moved_components":moved,"reported_total_components":observed.get("total_components"),
                "reported_total_components_zero":observed.get("total_components")==0,
                "reported_success_components":observed.get("success_components"),
                "reported_failed_components":observed.get("failed_components"),
                "job_completed":job_completed,"partial_result_rejected":not nonpartial,
                "job_error_absent":no_job_error,
                "readback_verified":job_completed and nonpartial and no_job_error and identity_match and
                    pad_net_match and layer_stable and geometry_stable and len(actual)==len(expected),
                "layout_quality_status":"not_assessed"})
            self.write(self.base/"layouts"/f"{aid}.result.json",result)
        self.rewrite(job_path,result)
        return result

    def set_four_copper_layers(self,copy_id,pcb_uuid):
        cid=identity(copy_id);record=self._copy_record(cid)
        if record.get("workspace_kind")=="gui_test_copy" and record.get("status")=="active":
            self._require_registered_test_pcb(record,pcb_uuid)
        elif (record.get("workspace_kind")=="native_copy" and
                record.get("layout_mode")=="schematic-derived" and
                record.get("g0_source_import_validation")=="pass" and
                record.get("schematic_linked_devices") is True and
                record.get("layout_pcb_uuid")==pcb_uuid):
            project_tree=self._inspect_native_copy_project_tree(record)
            matching_boards=[board for board in project_tree["boards"]
                if board.get("name")==record.get("layout_board_name") and
                isinstance(board.get("pcb"),dict) and board["pcb"].get("uuid")==pcb_uuid and
                isinstance(board.get("schematic"),dict) and
                board["schematic"].get("uuid")==record.get("layout_schematic_uuid")]
            if len(matching_boards)!=1:
                raise DrawingError("Copper-layer conversion target is not the exact inherited schematic-derived Board.")
        else:
            raise DrawingError("Copper-layer conversion requires an active test Board clone or an exact registered schematic-derived native copy.")
        self.bound(record)
        target={"pcb_uuid":pcb_uuid,"expected_project_uuid":record["project_uuid"]}
        self.invoke(record,"open_project_pcb",target)
        environment=self.invoke(record,"inspect_environment",{})
        required={"pcb_Layer.getAllLayers","pcb_Layer.getTheNumberOfCopperLayers",
                  "pcb_Layer.setTheNumberOfCopperLayers","pcb_Document.beginCommandGroup",
                  "pcb_Document.commitCommandGroup","pcb_Document.rollbackCommandGroup"}
        absent=sorted(name for name in required if environment.get("capabilities",{}).get(name) is not True)
        if absent:raise DrawingError("This EDA runtime lacks the verified copper-layer write/rollback API: "+", ".join(absent))
        before=self.invoke(record,"drawing_state",target)
        if not isinstance(before.get("semantic_source_sha256"),str) or not re.fullmatch(r"[0-9a-f]{64}",before["semantic_source_sha256"]):
            raise DrawingError("Target PCB semantic source digest is missing.")
        before_layers=before.get("layers")
        if not isinstance(before_layers,list) or sum(1 for layer in before_layers if isinstance(layer,dict) and
                layer.get("type")=="SIGNAL" and layer.get("layerStatus")!=0)!=2:
            raise DrawingError("Four-layer promotion is limited to targets whose native PCB currently has exactly two enabled copper layers.")
        copper_before=self.invoke(record,"inspect_copper",target)
        count=copper_before.get("copper_layer_count")
        if type(count) is not int or count not in {2,4}:
            raise DrawingError("Four-layer promotion only supports verified two- or four-copper-layer test Boards.")
        copper_signature_before=copper_readback_signature(copper_before)
        if count==4:
            return {"status":"already_four_layers","copy_id":cid,"pcb_uuid":pcb_uuid,
                    "copper_layer_count":4,"source_semantic_sha256":before["semantic_source_sha256"],
                    "copper_readback":copper_signature_before,"write_performed":False}
        layouts=self.safe(self.base/"layouts");layouts.mkdir(parents=True,exist_ok=True)
        for previous in layouts.glob("*.attempt.json"):
            attempt_data=self.load(previous)
            if attempt_data.get("copy_id")==cid and attempt_data.get("pcb_uuid")==pcb_uuid:
                result_path=previous.with_name(previous.name.replace(".attempt.json",".result.json"))
                if not result_path.is_file():raise DrawingError("A prior layer-conversion attempt has unknown outcome; inspect it before retrying.")
                prior=self.load(result_path)
                if attempt_data.get("native_engine")=="JLCEDA pcb_Layer.setTheNumberOfCopperLayers" and prior.get("reason")=="Action is not in the fixed read-only allowlist.":
                    continue
                if attempt_data.get("native_engine")=="JLCEDA pcb_Document.autoLayout" and prior.get("status") in {"partial","rejected"}:
                    continue
                raise DrawingError("This test PCB already has a recorded layer-conversion attempt; use its attempt-specific evidence.")
        attempt_id=uuid.uuid4().hex
        attempt_path=self.safe(layouts/f"{attempt_id}.attempt.json")
        result_path=self.safe(layouts/f"{attempt_id}.result.json")
        attempt={"status":"started","attempt_id":attempt_id,"copy_id":cid,"project_uuid":record["project_uuid"],
                 "pcb_uuid":pcb_uuid,"baseline_semantic_source_sha256":before["semantic_source_sha256"],
                 "baseline_copper_layer_count":count,"native_engine":"JLCEDA pcb_Layer.setTheNumberOfCopperLayers"}
        self.write(attempt_path,attempt)
        try:
            response=self.client.invoke_script("set_test_board_copper_layers",record["session_id"],
                {**target,"expected_source_sha256":before["semantic_source_sha256"],"attempt_id":attempt_id},backend="cli")
            observed=response.get("value")
            if not isinstance(observed,dict):
                observed={"ok":False,"status":"recovery_required","reason":"EDA returned no structured layer-conversion result."}
            result={**observed,"attempt_id":attempt_id,"copy_id":cid,
                    "attempt_evidence":attempt_path.relative_to(self.root).as_posix(),
                    "result_evidence":result_path.relative_to(self.root).as_posix(),
                    "baseline_copper_readback":copper_signature_before}
            self.write(result_path,result)
            if result.get("status")=="recovery_required" or result.get("write_committed") is True:
                raise DrawingError("Copper-layer conversion has an unresolved committed outcome; inspect its saved result.")
            return result
        except DrawingError:
            raise
        except Exception as exc:
            if not result_path.exists():
                self.write(result_path,{"status":"recovery_required","attempt_id":attempt_id,
                    "copy_id":cid,"pcb_uuid":pcb_uuid,"project_uuid":record["project_uuid"],
                    "reason":str(exc)[:500]})
            raise DrawingError("Copper-layer conversion outcome is uncertain; inspect its result before retrying.") from exc

    def copy_source_board_outline(self,copy_id,pcb_uuid):
        cid=identity(copy_id);record=self._copy_record(cid)
        if record.get("workspace_kind")!="gui_test_copy" or record.get("status")!="active":
            raise DrawingError("Profile copy requires an active registered GUI test Board clone.")
        self._require_registered_test_pcb(record,pcb_uuid)
        registry_path=self.safe(self.base/"board-creations"/f"{cid}.cleanup-documents.json")
        registry=self.load(registry_path)
        matches=[item for item in registry.get("documents",[]) if isinstance(item,dict) and item.get("pcb_uuid")==pcb_uuid]
        if len(matches)!=1:raise DrawingError("Outline target is not a unique derived test PCB.")
        target={"pcb_uuid":pcb_uuid,"expected_project_uuid":record["project_uuid"]}
        self.invoke(record,"open_project_pcb",target)
        target_state=self.invoke(record,"drawing_state",target)
        if target_state.get("visual_geometry",{}).get("track_count")!=0 or \
                target_state.get("visual_geometry",{}).get("via_count")!=0 or \
                target_state.get("visual_geometry",{}).get("pour_outline_count")!=0 or \
                target_state.get("outline_primitive_ids")!=[]:
            raise DrawingError("Outline copy requires a component-only target without tracks, vias, pours, or existing outlines.")
        source_pcb=record.get("pcb_uuid")
        source_target={"pcb_uuid":source_pcb,"expected_project_uuid":record["project_uuid"]}
        self.invoke(record,"open_project_pcb",source_target)
        source_state=self.invoke(record,"drawing_state",source_target)
        outlines=source_state.get("board_outline_geometry")
        if not isinstance(outlines,list) or len(outlines)!=1:
            raise DrawingError("Registered test-copy source must have exactly one verifiable board outline.")
        source_outline=outlines[0]
        if not isinstance(source_outline.get("polygon_source"),list) or not isinstance(source_outline.get("line_width"),(int,float)):
            raise DrawingError("Native source outline geometry is incomplete.")
        target_baseline={**target_state,"target_board_name":matches[0]["board_name"],
                         "target_schematic_uuid":matches[0]["schematic_uuid"]}
        layouts=self.safe(self.base/"layouts");layouts.mkdir(parents=True,exist_ok=True)
        for prior in layouts.glob("*.attempt.json"):
            prior_data=self.load(prior)
            if (prior_data.get("operation")=="copy_test_source_outline" and prior_data.get("copy_id")==cid and
                    prior_data.get("pcb_uuid")==pcb_uuid):
                prior_result=prior.with_name(prior.name.replace(".attempt.json",".result.json"))
                if not prior_result.is_file():raise DrawingError("A prior board-outline copy attempt is unresolved.")
                raise DrawingError("This derived test PCB already has a source-outline copy attempt.")
        attempt_id=uuid.uuid4().hex;attempt_path=self.safe(layouts/f"{attempt_id}.attempt.json")
        result_path=self.safe(layouts/f"{attempt_id}.result.json")
        self.write(attempt_path,{"operation":"copy_test_source_outline","attempt_id":attempt_id,
            "copy_id":cid,"project_uuid":record["project_uuid"],"source_pcb_uuid":source_pcb,
            "target_pcb_uuid":pcb_uuid,"target_source_sha256":target_state.get("semantic_source_sha256"),
            "source_outline_primitive_id":source_outline.get("primitive_id")})
        try:
            transport=self.client.invoke_script("copy_test_board_outline",record["session_id"],{
                "expected_project_uuid":record["project_uuid"],"source_pcb_uuid":source_pcb,
                "source_schematic_uuid":record["schematic_uuid"],"pcb_uuid":pcb_uuid,
                "target_schematic_uuid":matches[0]["schematic_uuid"],
                "expected_target_source_sha256":target_state["semantic_source_sha256"],
                "attempt_id":attempt_id},backend="cli")
            result=transport.get("value")
            if not isinstance(result,dict):result={"ok":False,"status":"recovery_required","reason":"EDA returned no structured outline-copy result."}
            result={**result,"attempt_id":attempt_id,"copy_id":cid,
                    "attempt_evidence":attempt_path.relative_to(self.root).as_posix()}
            self.write(result_path,result)
            return result
        except Exception as exc:
            if not result_path.exists():self.write(result_path,{"status":"recovery_required","attempt_id":attempt_id,
                "copy_id":cid,"pcb_uuid":pcb_uuid,"reason":str(exc)[:500]})
            raise DrawingError("Board-outline copy outcome is uncertain; inspect the attempt before retrying.") from exc

    def _routing_plan(self,plan_id):
        pid=identity(plan_id);path=self.base/"routes"/f"{pid}.json";plan=self.load(path)
        checksum=self.load(self.base/"routes"/f"{pid}.sha256.json")
        raw=json.dumps(plan,ensure_ascii=False,sort_keys=True,allow_nan=False).encode()
        if checksum.get("sha256")!=digest(raw):raise DrawingError("Saved routing preview changed; prepare it again.")
        record=self._copy_record(plan['copy_id'])
        return pid,plan,record

    def start_routing(self,plan_id):
        pid,plan,record=self._routing_plan(plan_id);job_file=self.base/"routes"/f"{pid}.job.json"
        if job_file.exists():return self.load(job_file)
        attempt=self.safe(self.base/"routes"/f"{pid}.attempt.json")
        if attempt.exists():return {"status":"recovery_required","route_plan_id":pid,"reason":"Previous start outcome is unknown. Do not retry this route plan."}
        self.bound(record)
        current=self.invoke(record,"drawing_state",plan["target"])
        if current.get("source_sha256")!=plan["baseline_source_sha256"]:
            raise DrawingError("PCB changed since routing preview; prepare a new route plan.")
        self.write(attempt,{"route_plan_id":pid,"copy_id":plan["copy_id"]})
        args={**plan["target"],"expected_source_sha256":plan["baseline_source_sha256"],
              "routing_nets":plan["routing_nets"],"layers":plan["layers"]}
        try:result=self.client.invoke_script("start_auto_route",record["session_id"],args,backend="cli")
        except Exception:
            return {"status":"recovery_required","route_plan_id":pid,"reason":"No complete start response. Inspect the copy and session before proceeding."}
        value=result.get("value")
        if not isinstance(value,dict) or value.get("ok") is not True or not isinstance(value.get("job_id"),str):
            state={"status":"recovery_required","route_plan_id":pid,"reason":"Router start result is ambiguous. Do not retry automatically."}
        else:
            state={"status":"started","route_plan_id":pid,"copy_id":plan["copy_id"],"job_id":value["job_id"],
                   "pcb_uuid":plan["target"]["pcb_uuid"],"project_uuid":plan["target"]["expected_project_uuid"],
                   "baseline_source_sha256":plan["baseline_source_sha256"],"state":"queued"}
        self.write(job_file,state)
        return state

    def route_status(self,plan_id):
        pid,plan,record=self._routing_plan(plan_id);path=self.base/"routes"/f"{pid}.job.json";job=self.load(path)
        if not isinstance(job.get("job_id"),str):return {"status":"recovery_required","route_plan_id":pid,"reason":"No verified native job ID."}
        result=self.invoke(record,"auto_route_status",{**plan["target"],"expected_source_sha256":plan["baseline_source_sha256"],"job_id":job["job_id"]})
        state=result.get("state")
        if state not in {"queued","running","completed","canceled","failed"}:
            raise DrawingError("Native routing job state is unsupported.")
        updated={**job,"state":state,"progress_percent":result.get("progress_percent"),
                 "partial":result.get("partial"),"error":result.get("error"),
                 "source_sha256":result.get("source_sha256"),"source_changed":result.get("source_changed"),
                 "unrouted_ratlines":result.get("unrouted_ratlines"),"router_progress":result.get("router_progress"),
                 "requires_drc":True}
        tmp=self.safe(self.base/"routes"/f"{pid}.job.next.json");tmp.write_text(json.dumps(updated,ensure_ascii=False,indent=2),encoding="utf-8")
        tmp.replace(path)
        return {**updated,"completion_is_design_pass":False,"native_drc_completed":False}

    def cancel_routing(self,plan_id):
        pid,plan,record=self._routing_plan(plan_id);job=self.load(self.base/"routes"/f"{pid}.job.json")
        if job.get("state") not in {"queued","running"} or not isinstance(job.get("job_id"),str):
            raise DrawingError("Only a recorded queued/running job can be canceled.")
        value=self.invoke(record,"cancel_auto_route",{**plan["target"],"job_id":job["job_id"]})
        if value.get("cancel_requested") is not True:raise DrawingError("Native engine did not accept the cancellation request.")
        result={"status":"cancel_requested","route_plan_id":pid,"job_id":job["job_id"],"terminal_state_verified":False}
        self.write(self.base/"routes"/f"{pid}.cancel.json",result)
        return result

    def export_route(self,plan_id):
        pid,plan,record=self._routing_plan(plan_id);job=self.load(self.base/"routes"/f"{pid}.job.json")
        if job.get("state")!="completed" or job.get("partial") is True or not re.fullmatch(r"[0-9a-f]{64}",job.get("source_sha256","")):
            raise DrawingError("Only a completed router job with verified post-route source can be exported.")
        # Route-generated geometry is a native EDA result. Reuse the archive check with the router's source digest.
        path=self.safe(self.base/"exports"/f"route-{pid}-{uuid.uuid4().hex}.epro2");path.parent.mkdir(parents=True,exist_ok=True)
        args={**plan["target"],"expected_source_sha256":job["source_sha256"],"artifact_path":str(path)}
        observed=self.invoke(record,"export_drawing_copy",args)
        if (not path.is_file() or not 0<path.stat().st_size<=80*1024*1024 or
                path.stat().st_size!=observed.get("bytes") or digest(path.read_bytes())!=observed.get("archive_sha256")):
            raise DrawingError("Router archive export failed its disk hash check.")
        with zipfile.ZipFile(path) as archive:
            entries=archive.infolist()
            if len(entries)>10000 or sum(i.file_size for i in entries)>200*1024*1024 or any(i.flag_bits&1 for i in entries) or archive.testzip():
                raise DrawingError("Router archive is encrypted or failed bounded ZIP validation.")
            if not any(i.filename.endswith(".epru") for i in entries):raise DrawingError("Router archive lacks its native project stream.")
        receipt={"status":"exported","route_plan_id":pid,"path":path.relative_to(self.root).as_posix(),
                 "sha256":observed["archive_sha256"],"bytes":observed["bytes"],"native_reopen_verified":False,
                 "unrouted_ratlines":job.get("unrouted_ratlines"),"drc_required":True}
        self.write(path.with_suffix(".evidence.json"),receipt)
        return receipt

    def export_manufacturing(self,copy_id,pcb_uuid):
        cid=identity(copy_id);record=self._copy_record(cid)
        project_uuid=record.get("project_uuid")
        self._require_registered_test_pcb(record,pcb_uuid)
        if not isinstance(pcb_uuid,str) or not pcb_uuid or pcb_uuid==record.get("source_pcb_uuid"):
            raise DrawingError("Manufacturing export requires a registered non-source PCB copy.")
        if not project_uuid:
            identity_path=self.safe(self.base/"copies"/f"{cid}.identity.json")
            if not identity_path.is_file():raise DrawingError("Working-copy project identity is not recorded.")
            project_uuid=self.load(identity_path).get("project_uuid")
        if not isinstance(project_uuid,str) or not project_uuid:
            raise DrawingError("Working-copy project identity is invalid.")
        target={"pcb_uuid":pcb_uuid,"expected_project_uuid":project_uuid}
        self.invoke(record,"open_project_pcb",target)
        before=self.invoke(record,"drawing_state",target)
        source_sha=before.get("semantic_source_sha256")
        if not re.fullmatch(r"[0-9a-f]{64}",source_sha or ""):
            raise DrawingError("The target PCB source digest could not be verified.")
        non_pour_source_sha=before.get("non_pour_semantic_source_sha256")
        if not re.fullmatch(r"[0-9a-f]{64}",non_pour_source_sha or ""):
            raise DrawingError("The target PCB structural source digest could not be verified.")
        raw_source_sha=before.get("source_sha256")
        drc=self.invoke(record,"inspect_drc",{**target,"expected_document_uuid":pcb_uuid,"run":True})
        ratlines=self.invoke(record,"inspect_ratlines",{**target,"expected_document_uuid":pcb_uuid})
        after=self.invoke(record,"drawing_state",target)
        if (after.get("semantic_source_sha256")!=source_sha or
                after.get("non_pour_semantic_source_sha256")!=non_pour_source_sha):
            raise DrawingError("The PCB changed while DRC and unrouted connections were checked.")
        layers=after.get("layers")
        copper_count=sum(1 for layer in layers if isinstance(layer,dict) and layer.get("type") in {"TOP","BOTTOM","SIGNAL","PLANE"}
                         and layer.get("layerStatus")!=0) if isinstance(layers,list) else 0
        export_root=self.safe(self.base/"exports")
        export_root.mkdir(parents=True,exist_ok=True)
        preflight={
            "copy_id":cid,"pcb_uuid":pcb_uuid,"project_uuid":project_uuid,"source_sha256":source_sha,
            "non_pour_source_sha256":non_pour_source_sha,
            "source_hash_basis":"canonical JSON record values with object-key order normalized",
            "raw_source_sha256_before_drc":raw_source_sha,"raw_source_sha256_after_drc":after.get("source_sha256"),
            "drc":{key:drc.get(key) for key in ("fresh_result","native_check_passed","state","total_count","failed_items","checked_at")},
            "unrouted_ratlines":ratlines.get("unrouted_total"),"enabled_copper_layers":copper_count,
        }
        drc_passed=drc.get("fresh_result") is True and drc.get("native_check_passed") is True
        routes_complete=ratlines.get("unrouted_total")==0 and ratlines.get("routing_complete") is True
        if not drc_passed or not routes_complete:
            blocked={"status":"blocked","copy_id":cid,"preflight":preflight,
                     "manufacturing_files_exported":False,"reason":"A fresh zero-violation DRC and zero ratlines are required."}
            return blocked
        if copper_count!=4:
            raise DrawingError("The manufacturing export gate requires a four-copper-layer PCB.")
        copper_before=self.invoke(record,"inspect_copper",target)
        copper_signature_before=copper_readback_signature(copper_before)
        if copper_signature_before["non_pour_source_sha256"]!=non_pour_source_sha:
            raise DrawingError("Copper-pour readback does not match the PCB source baseline.")
        preflight["copper_readback_before_export"]=copper_signature_before
        prefix=f"pcb-{cid}-{source_sha[:16]}-"
        for previous in export_root.glob(prefix+"*"):
            previous=self.safe(previous)
            previous_manifest=previous/"manifest.json"
            if previous_manifest.is_file():
                manifest=self.load(previous_manifest)
                if manifest.get("source_sha256")!=source_sha:continue
                try:validate_manufacturing_exports(previous,copper_count)
                except ManufacturingError as exc:raise DrawingError("Existing manufacturing export no longer validates.") from exc
                for item in manifest.get("files",[]):
                    path=self.safe(previous/item["name"])
                    if not path.is_file() or path.stat().st_size!=item.get("bytes") or digest(path.read_bytes())!=item.get("sha256"):
                        raise DrawingError("Existing manufacturing file differs from its recorded digest.")
                try:
                    recorded_copper_before=manifest.get("copper_readback_before_export")
                    recorded_copper_after=manifest.get("copper_readback_after_export")
                    reusable=(manifest.get("non_pour_source_sha256_before_export")==non_pour_source_sha and
                              manifest.get("non_pour_source_sha256_after_export")==non_pour_source_sha and
                              manifest.get("semantic_source_sha256_before_export")==source_sha and
                              re.fullmatch(r"[0-9a-f]{64}",manifest.get("semantic_source_sha256_after_export", "")) and
                              recorded_copper_before==copper_signature_before and
                              recorded_copper_after==copper_signature_before)
                except (TypeError,ValueError):
                    reusable=False
                if reusable:return manifest
                continue
            if (previous/"attempt.json").is_file():
                result_path=previous/"result.json"
                if not result_path.is_file():
                    raise DrawingError("A prior manufacturing export has an unknown outcome; inspect its attempt directory.")
                prior=self.load(result_path)
                present=prior.get("files_present")
                expected_files={"gerber":"Gerber.zip","bom":"BOM.xlsx","pick_and_place":"PickAndPlace.tsv"}
                expected_names=set(expected_files.values())
                actual={path.name for path in previous.iterdir()}
                if (prior.get("status")=="recovery_required" and isinstance(present,list) and
                        set(present)=={"attempt.json","preflight.json","result.json"} and
                        actual=={"attempt.json","preflight.json","result.json"}):
                    continue
                if (prior.get("status")=="recovery_required" and isinstance(present,list) and
                        set(present)=={"attempt.json","preflight.json"}|expected_names and
                        actual=={"attempt.json","preflight.json","result.json"}|expected_names and
                        prior.get("copy_id")==cid and prior.get("pcb_uuid")==pcb_uuid and prior.get("source_sha256")==source_sha):
                    try:
                        old_preflight=self.load(previous/"preflight.json")
                        old_attempt=self.load(previous/"attempt.json")
                        old_drc=old_preflight.get("drc",{})
                        if (old_preflight.get("copy_id")!=cid or old_preflight.get("pcb_uuid")!=pcb_uuid or
                                old_preflight.get("project_uuid")!=project_uuid or old_preflight.get("source_sha256")!=source_sha or
                                old_preflight.get("non_pour_source_sha256")!=non_pour_source_sha or
                                old_preflight.get("enabled_copper_layers")!=4 or old_preflight.get("unrouted_ratlines")!=0 or
                                old_drc.get("fresh_result") is not True or old_drc.get("native_check_passed") is not True or
                                old_drc.get("failed_items")!=0 or
                                old_attempt.get("copy_id")!=cid or old_attempt.get("pcb_uuid")!=pcb_uuid or
                                old_attempt.get("source_sha256")!=source_sha or
                                old_preflight.get("copper_readback_before_export")!=copper_signature_before):
                            raise DrawingError("Saved failed-attempt evidence does not match the current target baseline.")
                        recovered_files=[]
                        for kind,name in expected_files.items():
                            path=self.safe(previous/name)
                            if path.is_symlink() or not path.is_file() or path.stat().st_size<=0:
                                raise DrawingError("Saved manufacturing output is absent or not a regular file.")
                            data=path.read_bytes()
                            recovered_files.append({"kind":kind,"name":name,"bytes":len(data),"sha256":digest(data)})
                        validation=validate_manufacturing_exports(previous,copper_count)
                        recovered_state=self.invoke(record,"drawing_state",target)
                        if (recovered_state.get("semantic_source_sha256")!=source_sha or
                                recovered_state.get("non_pour_semantic_source_sha256")!=non_pour_source_sha):
                            raise DrawingError("PCB changed since the saved manufacturing attempt.")
                        recovered_copper=copper_readback_signature(self.invoke(record,"inspect_copper",target))
                        if recovered_copper!=copper_signature_before:
                            raise DrawingError("Native copper-pour readback differs from the saved attempt.")
                        manifest={"status":"manufacturing_files_exported","copy_id":cid,"pcb_uuid":pcb_uuid,
                            "project_uuid":project_uuid,"source_sha256":source_sha,"preflight":old_preflight,
                            "files":recovered_files,"source_hash_basis":"canonical JSON record values with object-key order normalized",
                            "semantic_source_sha256_before_export":source_sha,
                            "semantic_source_sha256_after_export":recovered_state.get("semantic_source_sha256"),
                            "non_pour_source_sha256_before_export":non_pour_source_sha,
                            "non_pour_source_sha256_after_export":non_pour_source_sha,
                            "derived_pour_cache_changed":False,
                            "copper_readback_before_export":copper_signature_before,
                            "copper_readback_after_export":recovered_copper,
                            "raw_source_sha256_before_drc":old_preflight.get("raw_source_sha256_before_drc"),
                            "raw_source_sha256_after_export":recovered_state.get("source_sha256"),
                            "raw_source_serialization_changed":old_preflight.get("raw_source_sha256_before_drc")!=recovered_state.get("source_sha256"),
                            "file_validation":validation,"gerber_profile":"JLCEDA one-click defaults",
                            "manufacturing_acceptance":False,"native_reopen_verified":False,
                            "independent_cam_review_required":True,"functional_board_tested":False,
                            "recovered_from_existing_artifacts":True,
                            "recovery_note":"The original EDA export completed and saved these files, but its receipt was not persisted because local structural validation rejected the unit-suffixed coordinates. File hashes and structure were revalidated during recovery."}
                        self.write(previous_manifest,manifest)
                        return manifest
                    except (ManufacturingError,DrawingError,KeyError,TypeError,ValueError) as exc:
                        raise DrawingError("A prior manufacturing attempt wrote output but recovery verification failed; inspect its evidence directory.") from exc
                raise DrawingError("A prior manufacturing attempt may have written output; inspect its recorded files before continuing.")
        directory=self.safe(export_root/f"{prefix}{uuid.uuid4().hex[:16]}")
        directory.mkdir()
        self.write(directory/"preflight.json",preflight)
        manifest_path=directory/"manifest.json"
        attempt_path=directory/"attempt.json"
        self.write(attempt_path,{"status":"started","copy_id":cid,"pcb_uuid":pcb_uuid,"source_sha256":source_sha})
        args={**target,"expected_source_sha256":source_sha,"artifact_directory":str(directory)}
        try:
            self.bound(record)
            response=self.client.invoke_script("export_manufacturing",record["session_id"],args,backend="cli")
            observed=response.get("value")
            if not isinstance(observed,dict) or observed.get("ok") is not True:
                reason=observed.get("reason") if isinstance(observed,dict) else response.get("status")
                raise DrawingError("EDA manufacturing export did not complete: "+str(reason))
            if observed.get("source_sha256")!=source_sha or observed.get("pcb_uuid")!=pcb_uuid or observed.get("project_uuid")!=project_uuid:
                raise DrawingError("EDA manufacturing export identity or source digest changed.")
            exported_source_after=observed.get("source_sha256_after")
            if (observed.get("source_sha256_before")!=source_sha or
                    not re.fullmatch(r"[0-9a-f]{64}",exported_source_after or "") or
                    observed.get("non_pour_source_sha256_before")!=non_pour_source_sha or
                    observed.get("non_pour_source_sha256_after")!=non_pour_source_sha or
                    observed.get("design_records_stable") is not True or
                    observed.get("copper_fill_snapshot_before")!=copper_signature_before["pours"] or
                    observed.get("copper_fill_snapshot_after")!=copper_signature_before["pours"]):
                raise DrawingError("EDA did not verify unchanged PCB design records and copper-pour readback.")
            expected={"gerber":"Gerber.zip","bom":"BOM.xlsx","pick_and_place":"PickAndPlace.tsv"}
            rows=observed.get("files")
            if not isinstance(rows,list) or len(rows)!=len(expected):raise DrawingError("EDA returned an incomplete manufacturing file list.")
            observed_by_kind={row.get("kind"):row for row in rows if isinstance(row,dict)}
            if set(observed_by_kind)!=set(expected):raise DrawingError("EDA returned an unexpected manufacturing file set.")
            files=[]
            for kind,name in expected.items():
                row=observed_by_kind[kind];path=self.safe(directory/name)
                if row.get("name")!=name or not re.fullmatch(r"[0-9a-f]{64}",row.get("sha256","")):
                    raise DrawingError("EDA manufacturing file metadata is malformed.")
                if path.is_symlink() or not path.is_file() or path.stat().st_size!=row.get("bytes") or digest(path.read_bytes())!=row["sha256"]:
                    raise DrawingError("EDA manufacturing file failed disk size/SHA-256 verification.")
                files.append({"kind":kind,"name":name,"bytes":row["bytes"],"sha256":row["sha256"]})
            try:validation=validate_manufacturing_exports(directory,copper_count)
            except ManufacturingError as exc:raise DrawingError("Manufacturing outputs failed structural validation: "+str(exc)) from exc
            final=self.invoke(record,"drawing_state",target)
            if final.get("non_pour_semantic_source_sha256")!=non_pour_source_sha:
                raise DrawingError("PCB design data changed during manufacturing export; discard these files.")
            copper_after=self.invoke(record,"inspect_copper",target)
            copper_signature_after=copper_readback_signature(copper_after)
            if (copper_signature_after["non_pour_source_sha256"]!=non_pour_source_sha or
                    copper_signature_after!=copper_signature_before or
                    final.get("semantic_source_sha256")!=exported_source_after):
                raise DrawingError("Final source or native copper-pour readback differs from the export receipt.")
            manifest={"status":"manufacturing_files_exported","copy_id":cid,"pcb_uuid":pcb_uuid,
                "project_uuid":project_uuid,"source_sha256":source_sha,"preflight":preflight,"files":files,
                "source_hash_basis":"canonical JSON record values with object-key order normalized",
                "semantic_source_sha256_before_export":source_sha,
                "semantic_source_sha256_after_export":final.get("semantic_source_sha256"),
                "non_pour_source_sha256_before_export":non_pour_source_sha,
                "non_pour_source_sha256_after_export":copper_signature_after["non_pour_source_sha256"],
                "derived_pour_cache_changed":source_sha!=final.get("semantic_source_sha256"),
                "copper_readback_before_export":copper_signature_before,
                "copper_readback_after_export":copper_signature_after,
                "raw_source_sha256_before_drc":raw_source_sha,"raw_source_sha256_after_export":final.get("source_sha256"),
                "raw_source_serialization_changed":raw_source_sha!=final.get("source_sha256"),
                "file_validation":validation,"gerber_profile":observed.get("gerber_profile"),
                "manufacturing_acceptance":False,"native_reopen_verified":False,
                "independent_cam_review_required":True,"functional_board_tested":False}
            self.write(manifest_path,manifest)
            return manifest
        except Exception as exc:
            result_path=directory/"result.json"
            if not result_path.exists():
                self.write(result_path,{"status":"recovery_required","copy_id":cid,"pcb_uuid":pcb_uuid,
                    "source_sha256":source_sha,"error_type":type(exc).__name__,"reason":str(exc)[:500],
                    "files_present":[path.name for path in directory.iterdir() if path.is_file()]})
            if isinstance(exc,DrawingError):raise
            raise DrawingError("Manufacturing export outcome is uncertain; inspect its result.json before retrying.") from exc
