#!/usr/bin/env python3
"""Extract visual PCB targets from licensed KiCad/EAGLE examples for local trials."""
from __future__ import annotations

import json
import hashlib
import math
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from collections.abc import Mapping


ROOT=Path(__file__).resolve().parents[1]
CASES=ROOT/"research"/"cases"/"snapshots"
OUT=ROOT/"local"/"board-challenges"/"analysis"


def _tokens(text):
    pattern=re.compile(r'\s*(\(|\)|"(?:[^"\\]|\\.)*"|[^\s()]+)')
    for match in pattern.finditer(text):
        token=match.group(1)
        if token.startswith('"'):
            token=json.loads(token)
        yield token


def read_sexpr(path):
    stack=[];root=None
    with path.open("r",encoding="utf-8",errors="strict") as stream:
        text=stream.read()
    for token in _tokens(text):
        if token=="(":
            node=[]
            if stack:stack[-1].append(node)
            else:
                if root is not None:raise ValueError("multiple root expressions")
                root=node
            stack.append(node)
        elif token==")":
            if not stack:raise ValueError("unbalanced S-expression close")
            stack.pop()
        else:
            if not stack:raise ValueError("S-expression atom outside root")
            stack[-1].append(token)
    if stack or not root:raise ValueError("incomplete S-expression")
    return root


def children(node,key):
    return [item for item in node if isinstance(item,list) and item and item[0]==key]


def first(node,key):
    return next(iter(children(node,key)),None)


def _float(value):
    try:return float(value)
    except (TypeError,ValueError):return None


def _normalized_kicad_pad_rotation(board_rotation, footprint_rotation, side):
    """Convert a KiCad board-space pad angle to top-canonical local degrees."""
    if (side not in {"top", "bottom"} or board_rotation is None
            or footprint_rotation is None):
        return None
    handedness = 1 if side == "top" else -1
    return ((board_rotation - footprint_rotation) * handedness) % 360


def _custom_pad_copper_bounds(pad):
    points = [
        point
        for polygon in _custom_pad_copper_polygons(pad)
        for point in polygon
    ]
    if not points:
        raise ValueError("Custom KiCad pad has no supported copper primitives.")
    x_values = [point[0] for point in points]
    y_values = [point[1] for point in points]
    return min(x_values), min(y_values), max(x_values), max(y_values)


def _custom_pad_copper_polygons(pad):
    primitives = first(pad, "primitives")
    if primitives is None:
        raise ValueError("Custom KiCad pad has no copper primitives.")
    polygons = []
    for primitive in primitives[1:]:
        if not isinstance(primitive, list) or not primitive:
            continue
        kind = primitive[0]
        width_node = first(primitive, "width")
        stroke_width = float(width_node[1]) if width_node and len(width_node) > 1 else 0.0
        if kind == "gr_poly":
            points_node = first(primitive, "pts")
            points = [
                (float(point[1]), float(point[2]))
                for point in children(points_node or [], "xy")
                if len(point) >= 3
            ]
            if len(points) < 3:
                raise ValueError("Custom pad polygon has fewer than three vertices.")
            polygons.append(
                _expanded_rectangle(points, stroke_width / 2)
                if stroke_width > 0 else points
            )
        elif kind == "gr_rect":
            start, end = first(primitive, "start"), first(primitive, "end")
            if not start or not end or len(start) < 3 or len(end) < 3:
                raise ValueError("Custom pad rectangle has incomplete coordinates.")
            x1, y1, x2, y2 = map(float, (start[1], start[2], end[1], end[2]))
            polygons.append(_expanded_rectangle(
                [(x1, y1), (x2, y2)], stroke_width / 2
            ))
        elif kind == "gr_circle":
            center, end = first(primitive, "center"), first(primitive, "end")
            if not center or not end or len(center) < 3 or len(end) < 3:
                raise ValueError("Custom pad circle has incomplete coordinates.")
            center_x, center_y, end_x, end_y = map(
                float, (center[1], center[2], end[1], end[2])
            )
            radius = math.hypot(end_x - center_x, end_y - center_y) + stroke_width / 2
            polygons.append(_conservative_circle_polygon(center_x, center_y, radius))
        elif kind == "gr_line":
            start, end = first(primitive, "start"), first(primitive, "end")
            if not start or not end or len(start) < 3 or len(end) < 3 or stroke_width <= 0:
                raise ValueError("Custom pad line has no supported copper width.")
            points = [tuple(map(float, (item[1], item[2]))) for item in (start, end)]
            polygons.append(_expanded_rectangle(points, stroke_width / 2))
        elif kind == "gr_arc":
            start, middle, end = (
                first(primitive, field) for field in ("start", "mid", "end")
            )
            if any(not item or len(item) < 3 for item in (start, middle, end)):
                raise ValueError("Custom pad arc has incomplete coordinates.")
            arc_points = [tuple(map(float, (item[1], item[2]))) for item in (start, middle, end)]
            center_x, center_y = _circle_center(*arc_points)
            radius = math.hypot(arc_points[0][0] - center_x, arc_points[0][1] - center_y)
            radius += stroke_width / 2
            polygons.append(_conservative_circle_polygon(center_x, center_y, radius))
        else:
            raise ValueError(f"Unsupported custom KiCad pad primitive {kind!r}.")
    if not polygons:
        raise ValueError("Custom KiCad pad has no supported copper polygons.")
    return polygons


def _expanded_rectangle(points, padding):
    min_x = min(point[0] for point in points) - padding
    min_y = min(point[1] for point in points) - padding
    max_x = max(point[0] for point in points) + padding
    max_y = max(point[1] for point in points) + padding
    return [(min_x, min_y), (max_x, min_y), (max_x, max_y), (min_x, max_y)]


def _conservative_circle_polygon(center_x, center_y, radius):
    side_count = 24
    expanded_radius = radius / math.cos(math.pi / side_count)
    return [
        (center_x + expanded_radius * math.cos(2 * math.pi * index / side_count),
         center_y + expanded_radius * math.sin(2 * math.pi * index / side_count))
        for index in range(side_count)
    ]


def parse_kicad(path):
    root=read_sexpr(path)
    layers=first(root,"layers") or []
    copper=[item[1] for item in layers[1:] if isinstance(item,list) and len(item)>2 and item[1].endswith(".Cu") and item[2]=="signal"]
    placements=[]
    for footprint in children(root,"footprint")+children(root,"module"):
        at=first(footprint,"at")
        if not at or len(at)<3:continue
        properties=children(footprint,"property")
        ref=next((item[2] for item in properties if len(item)>2 and item[1]=="Reference"),None)
        if ref is None:
            texts=children(footprint,"fp_text")
            ref=next((item[2] for item in texts if len(item)>2 and item[1]=="reference"),None)
        layer=first(footprint,"layer")
        placements.append({"reference":ref,"x":float(at[1]),"y":float(at[2]),"rotation":_float(at[3]) if len(at)>3 else 0,
                           "side":"bottom" if layer and (str(layer[1]).startswith("B.") or layer[1]=="bottom") else "top"})
    edges=[]
    for key in ("gr_line","gr_rect","gr_poly","gr_arc"):
        for item in children(root,key):
            layer=first(item,"layer")
            if not layer or layer[1]!="Edge.Cuts":continue
            for field in ("start","end","center","mid","xy"):
                for point in children(item,field):
                    if len(point)>=3:
                        x,y=_float(point[1]),_float(point[2])
                        if x is not None and y is not None:edges.append((x,y))
            pts=first(item,"pts")
            if pts:
                for point in children(pts,"xy"):
                    if len(point)>=3:edges.append((float(point[1]),float(point[2])))
            if key=="gr_rect":
                start,end=first(item,"start"),first(item,"end")
                if start and end:
                    x1,y1=float(start[1]),float(start[2]);x2,y2=float(end[1]),float(end[2])
                    edges.extend(((x1,y1),(x2,y2)))
    if not edges:raise ValueError(f"{path.name}: no board Edge.Cuts geometry found")
    xmin,xmax=min(x for x,y in edges),max(x for x,y in edges)
    ymin,ymax=min(y for x,y in edges),max(y for x,y in edges)
    segments=children(root,"segment")
    routes={}
    for segment in segments:
        layer=first(segment,"layer")
        name=layer[1] if layer and len(layer)>1 else "unknown"
        routes[name]=routes.get(name,0)+1
    via_count=len(children(root,"via"));zones=len(children(root,"zone"))
    return {"format":"KiCad","board_file":path.name,"board_width_mm":round(xmax-xmin,3),"board_height_mm":round(ymax-ymin,3),
        "aspect_ratio":round(max((xmax-xmin)/(ymax-ymin),(ymax-ymin)/(xmax-xmin)),3),"copper_layers":copper,
        "component_count":len(placements),"top_component_count":sum(p["side"]=="top" for p in placements),
        "bottom_component_count":sum(p["side"]=="bottom" for p in placements),"track_segment_count":len(segments),
        "track_segments_by_layer":routes,"via_count":via_count,"zone_count":zones,
        "outline_geometry_point_count":len(edges),"components":placements,"bounds_mm":[xmin,ymin,xmax,ymax]}


def extract_kicad_footprint_geometry(path, *, references=None, source_id=None):
    """Extract footprint-local pads and courtyard polygons.

    The footprint-instance angle is used only to remove KiCad's board-space pad
    rotation. Its position and the angle itself are not returned. Without an
    explicit front/back layer, orientation-dependent geometry remains unknown.
    """
    root=read_sexpr(Path(path))
    source_path=Path(path)
    source_bytes=source_path.read_bytes()
    source_sha256=hashlib.sha256(source_bytes).hexdigest()
    allowed=set(references) if references is not None else None
    output=[]
    for footprint in children(root,"footprint")+children(root,"module"):
        lib_id=footprint[1] if len(footprint)>1 and isinstance(footprint[1],str) else None
        properties=children(footprint,"property")
        reference=next((item[2] for item in properties
                        if len(item)>2 and item[1]=="Reference" and isinstance(item[2],str)),None)
        if reference is None:
            reference_text=next((item for item in children(footprint,"fp_text")
                if len(item)>2 and item[1]=="reference"),None)
            reference=reference_text[2] if reference_text and len(reference_text)>2 else None
        if not isinstance(reference,str) or not reference or allowed is not None and reference not in allowed:
            continue
        footprint_at = first(footprint, "at")
        footprint_rotation = (
            _float(footprint_at[3])
            if footprint_at is not None and len(footprint_at) > 3
            else 0.0 if footprint_at is not None else None
        )
        footprint_layer = first(footprint, "layer")
        layer_name = (
            footprint_layer[1]
            if footprint_layer is not None and len(footprint_layer) > 1
            else None
        )
        if layer_name in {"F.Cu", "front"}:
            footprint_side = "top"
        elif layer_name in {"B.Cu", "bottom"}:
            footprint_side = "bottom"
        else:
            footprint_side = None
        schematic_path = first(footprint, "path")
        schematic_component_id = None
        schematic_sheet_instance_id = None
        if schematic_path and len(schematic_path) > 1 and isinstance(schematic_path[1], str):
            path_parts = [part for part in schematic_path[1].split("/") if part]
            if path_parts:
                schematic_component_id = path_parts[-1]
            if len(path_parts) > 1:
                schematic_sheet_instance_id = path_parts[-2]
        instance_node = first(footprint, "uuid") or first(footprint, "tstamp")
        footprint_instance_id = (
            str(instance_node[1])
            if instance_node and len(instance_node) > 1 and isinstance(instance_node[1], str)
            else None
        )
        courtyard_shapes=[]
        courtyard_geometry_error = None
        for kind in ("fp_rect","fp_circle","fp_poly"):
            for primitive in children(footprint,kind):
                layer=first(primitive,"layer")
                if not layer or len(layer)<2 or layer[1] not in {"F.CrtYd","B.CrtYd"}:
                    continue
                if kind=="fp_rect":
                    start,end=first(primitive,"start"),first(primitive,"end")
                    if not start or not end or len(start)<3 or len(end)<3:
                        continue
                    x1,y1,x2,y2=map(float,(start[1],start[2],end[1],end[2]))
                    polygon=[[x1,y1],[x2,y1],[x2,y2],[x1,y2]]
                elif kind=="fp_circle":
                    center,end=first(primitive,"center"),first(primitive,"end")
                    if not center or not end or len(center)<3 or len(end)<3:
                        continue
                    cx,cy,ex,ey=map(float,(center[1],center[2],end[1],end[2]))
                    radius=math.hypot(ex-cx,ey-cy)
                    if radius<=0:
                        continue
                    side_count=24
                    conservative_radius=radius/math.cos(math.pi/side_count)
                    polygon=[[cx+conservative_radius*math.cos(2*math.pi*i/side_count),
                              cy+conservative_radius*math.sin(2*math.pi*i/side_count)]
                             for i in range(side_count)]
                else:
                    points=first(primitive,"pts")
                    polygon=[]
                    if points:
                        polygon=[[float(item[1]),float(item[2])] for item in children(points,"xy")
                                 if len(item)>2]
                if len(polygon)>=3:
                    courtyard_shapes.append({"kind":kind,"layer":layer[1],"polygon_local_mm":polygon})
        line_arc_shapes, courtyard_geometry_error = _extract_kicad_courtyard_line_arc_shapes(footprint)
        courtyard_shapes.extend(line_arc_shapes)
        courtyard = None
        courtyard_is_conservative = False
        if courtyard_geometry_error is None and len(courtyard_shapes) == 1:
            courtyard = courtyard_shapes[0]
            courtyard_is_conservative = courtyard["kind"] in {"fp_circle", "fp_line_arc"}
        elif courtyard_geometry_error is None and len(courtyard_shapes) > 1:
            courtyard_is_conservative = any(
                shape["kind"] in {"fp_circle", "fp_line_arc"} for shape in courtyard_shapes
            )
            courtyard = {
                "kind": "convex_hull",
                "layers": sorted({shape["layer"] for shape in courtyard_shapes}),
                "source_shapes": [shape["kind"] for shape in courtyard_shapes],
                "polygon_local_mm": _convex_hull([
                    point
                    for shape in courtyard_shapes
                    for point in shape["polygon_local_mm"]
                ]),
            }
        pads=[]
        missing_pad_identity=False
        for pad in children(footprint,"pad"):
            if len(pad)<4:
                continue
            at,size=first(pad,"at"),first(pad,"size")
            if not at or len(at)<3 or not size or len(size)<3:
                continue
            number=str(pad[1]);pad_type=str(pad[2]);shape=str(pad[3])
            local_x,local_y=float(at[1]),float(at[2])
            board_pad_rotation=_float(at[3]) if len(at)>3 else 0.0
            rotation = _normalized_kicad_pad_rotation(
                board_pad_rotation, footprint_rotation, footprint_side
            )
            width,height=float(size[1]),float(size[2])
            geometry_is_conservative = False
            custom_copper_polygons = []
            if shape == "custom":
                min_x,min_y,max_x,max_y=_custom_pad_copper_bounds(pad)
                custom_copper_polygons = _custom_pad_copper_polygons(pad)
                width,height=2*max(abs(min_x),abs(max_x)),2*max(abs(min_y),abs(max_y))
                geometry_is_conservative = True
            drill=first(pad,"drill")
            hole_diameter=None
            if drill:
                numeric=[float(value) for value in drill[1:] if isinstance(value,(int,float,str))
                         and _float(value) is not None]
                if numeric:
                    hole_diameter=max(numeric)
            layers=first(pad,"layers")
            pad_layers=tuple(str(item) for item in layers[1:]) if layers else ()
            net=first(pad,"net")
            declared_net_code=(
                int(net[1])
                if net and len(net)>2 and isinstance(net[1], str) and net[1].isdigit()
                else None
            )
            declared_net_name=(
                str(net[-1])
                if net and len(net)>1 and isinstance(net[-1],str)
                else None
            )
            net_name=(
                None if declared_net_name and declared_net_name.startswith("unconnected-(")
                else declared_net_name
            )
            unique_node=first(pad,"uuid") or first(pad,"tstamp")
            if not unique_node or len(unique_node)<2 or not isinstance(unique_node[1],str) or not unique_node[1]:
                missing_pad_identity=True
                continue
            pad_id=str(unique_node[1])
            pads.append({"primitive_id":pad_id,"number":number,"type":pad_type,"shape":shape,
                "local_x_mm":local_x,"local_y_mm":local_y,"width_mm":width,"height_mm":height,
                "local_rotation_degrees":rotation,"plated":pad_type=="thru_hole",
                "hole_diameter_mm":hole_diameter,"layers":pad_layers,
                "geometry_is_conservative":geometry_is_conservative,
                "custom_copper_polygons_local_mm":custom_copper_polygons,
                "net_code":declared_net_code,
                "net_name":net_name,
                "declared_net_name":declared_net_name})
        board_edge_datums = _extract_kicad_board_edge_datums(
            footprint,
            reference=reference,
            source_id=source_id or source_path.as_posix(),
            source_sha256=source_sha256,
        )
        if missing_pad_identity:
            output.append({"reference":reference,"lib_id":lib_id,"geometry_status":"unknown",
                "geometry_reason":"At least one physical pad has no exact UUID or legacy timestamp identity.",
                "schematic_component_id":schematic_component_id,
                "schematic_sheet_instance_id":schematic_sheet_instance_id,
                "footprint_instance_id":footprint_instance_id,
                "side":footprint_side,
                "pads":pads,
                "source_sha256":source_sha256,"source_id":source_id or source_path.as_posix()})
            continue
        if courtyard is None or footprint_side is None or footprint_rotation is None:
            geometry_reason = (
                "Footprint side or placement angle is missing or unsupported."
                if footprint_side is None or footprint_rotation is None
                else "Courtyard line and arc primitives do not form unambiguous closed loops."
                if courtyard_geometry_error is not None
                else "No supported courtyard primitive was found."
            )
            output.append({
                "reference": reference,
                "lib_id": lib_id,
                "geometry_status": "unknown",
                "geometry_reason": geometry_reason,
                "schematic_component_id": schematic_component_id,
                "schematic_sheet_instance_id": schematic_sheet_instance_id,
                "footprint_instance_id": footprint_instance_id,
                "side": footprint_side,
                "pads": pads,
                "source_sha256": source_sha256,
                "source_id": source_id or source_path.as_posix(),
                "source_scope": "KiCad declared physical pad data; courtyard geometry is unavailable and no placed coordinates or routes were read",
            })
            continue
        geometry_payload={
            "lib_id":lib_id,
            "side":footprint_side,
            "courtyard":courtyard,
            "board_edge_datums":board_edge_datums,
            "pads":[
                {key:value for key,value in pad.items()
                 if key not in {"net_code","net_name","declared_net_name"}}
                for pad in pads
            ],
        }
        geometry_sha256=hashlib.sha256(json.dumps(
            geometry_payload,sort_keys=True,separators=(",",":"),allow_nan=False
        ).encode("utf-8")).hexdigest()
        output.append({"reference":reference,"lib_id":lib_id,"geometry_id":geometry_sha256[:24],
            "footprint_uuid":None,"footprint_instance_id":footprint_instance_id,
            "side":footprint_side,
            "geometry_status":"observed","geometry_sha256":geometry_sha256,
            "courtyard_local_mm":courtyard["polygon_local_mm"],
            "courtyard_layer":courtyard.get("layer"),
            "courtyard_source_layers":courtyard.get("layers",[courtyard.get("layer")]),
            "courtyard_source_shape_count":len(courtyard_shapes),
            "courtyard_is_conservative":courtyard_is_conservative,
            "board_edge_datums":board_edge_datums,
            "schematic_component_id":schematic_component_id,
            "schematic_sheet_instance_id":schematic_sheet_instance_id,
            "pads":pads,"source_sha256":source_sha256,"source_id":source_id or source_path.as_posix(),
            "source_scope":"KiCad footprint-local geometry and declared pad nets only; no placed coordinates or routes read"})
    if allowed is not None:
        found={item["reference"] for item in output}
        missing=sorted(allowed-found)
        if missing:
            raise ValueError(f"Footprint geometry is missing for {len(missing)} exact references.")
    return output


def _extract_kicad_courtyard_line_arc_shapes(footprint):
    """Return conservative envelopes for closed KiCad courtyard line/arc loops."""
    segments_by_layer = {}
    for kind in ("fp_line", "fp_arc"):
        for primitive in children(footprint, kind):
            layer = first(primitive, "layer")
            if not layer or len(layer) < 2 or layer[1] not in {"F.CrtYd", "B.CrtYd"}:
                continue
            start, end = first(primitive, "start"), first(primitive, "end")
            midpoint = first(primitive, "mid") if kind == "fp_arc" else None
            if (not start or not end or len(start) < 3 or len(end) < 3
                    or kind == "fp_arc" and (not midpoint or len(midpoint) < 3)):
                return [], "incomplete courtyard line or arc"
            start_point = (float(start[1]), float(start[2]))
            end_point = (float(end[1]), float(end[2]))
            midpoint_point = (
                (float(midpoint[1]), float(midpoint[2])) if midpoint else None
            )
            segments_by_layer.setdefault(layer[1], []).append(
                (start_point, end_point, midpoint_point)
            )

    shapes = []
    for layer, segments in sorted(segments_by_layer.items()):
        try:
            _validate_closed_kicad_courtyard_loops(segments)
            envelope_points = []
            for start, end, midpoint in segments:
                if midpoint is None:
                    envelope_points.extend((start, end))
                else:
                    envelope_points.extend(
                        _conservative_courtyard_arc_points(start, midpoint, end)
                    )
            polygon = _convex_hull(envelope_points)
        except (ValueError, ZeroDivisionError):
            return [], "open or invalid courtyard line/arc loop"
        if len(polygon) < 3:
            return [], "courtyard line/arc loop has no polygonal envelope"
        shapes.append({
            "kind": "fp_line_arc",
            "layer": layer,
            "polygon_local_mm": polygon,
        })
    return shapes, None


def _validate_closed_kicad_courtyard_loops(segments, *, tolerance=1e-5):
    """Require every line/arc endpoint to belong to exactly one closed loop."""
    vertices = []
    edge_vertices = []

    def vertex_id(point):
        for index, vertex in enumerate(vertices):
            if math.hypot(vertex[0] - point[0], vertex[1] - point[1]) <= tolerance:
                return index
        vertices.append(point)
        return len(vertices) - 1

    adjacency = [[] for _ in range(len(segments) * 2)]
    for edge_index, (start, end, midpoint) in enumerate(segments):
        start_id, end_id = vertex_id(start), vertex_id(end)
        if start_id == end_id:
            raise ValueError("Courtyard line or arc has coincident endpoints.")
        edge_vertices.append((start_id, end_id, midpoint))
        adjacency[start_id].append(edge_index)
        adjacency[end_id].append(edge_index)

    adjacency = adjacency[:len(vertices)]
    if any(len(edges) != 2 for edges in adjacency):
        raise ValueError("Courtyard line/arc endpoints are open or branched.")

    remaining = set(range(len(edge_vertices)))
    while remaining:
        first_edge = min(remaining)
        start_id = edge_vertices[first_edge][0]
        current_id = start_id
        edge_index = first_edge
        while True:
            if edge_index not in remaining:
                raise ValueError("Courtyard line/arc loop revisits an edge.")
            left_id, right_id, midpoint = edge_vertices[edge_index]
            if current_id == left_id:
                next_id = right_id
            elif current_id == right_id:
                next_id = left_id
            else:
                raise ValueError("Courtyard line/arc endpoints do not connect.")
            remaining.remove(edge_index)
            if next_id == start_id:
                break
            candidates = [candidate for candidate in adjacency[next_id]
                          if candidate in remaining]
            if len(candidates) != 1:
                raise ValueError("Courtyard line/arc loop is ambiguous.")
            current_id = next_id
            edge_index = candidates[0]


def _conservative_courtyard_arc_points(start, midpoint, end, *, maximum_step_mm=0.25):
    """Sample a KiCad three-point arc with secant-expanded points outside its curve."""
    center = _circle_center(start, midpoint, end)
    radius = math.hypot(start[0] - center[0], start[1] - center[1])
    start_angle = math.atan2(start[1] - center[1], start[0] - center[0])
    middle_angle = math.atan2(midpoint[1] - center[1], midpoint[0] - center[0])
    end_angle = math.atan2(end[1] - center[1], end[0] - center[0])
    ccw_sweep = (end_angle - start_angle) % (2 * math.pi)
    ccw_middle = (middle_angle - start_angle) % (2 * math.pi)
    sweep = ccw_sweep if ccw_middle <= ccw_sweep + 1e-9 else ccw_sweep - 2 * math.pi
    steps = max(
        2,
        math.ceil(abs(sweep) / math.radians(10)),
        math.ceil(abs(sweep) * radius / maximum_step_mm),
    )
    angular_step = abs(sweep) / steps
    expanded_radius = radius / math.cos(angular_step / 2)
    return [
        [center[0] + expanded_radius * math.cos(start_angle + sweep * index / steps),
         center[1] + expanded_radius * math.sin(start_angle + sweep * index / steps)]
        for index in range(steps + 1)
    ]


def _extract_kicad_board_edge_datums(footprint, *, reference, source_id, source_sha256):
    """Retain explicit footprint-local PCB edge datums without component placement."""
    labels = []
    for item in children(footprint, "fp_text"):
        if len(item) < 3 or item[1] != "user" or item[2].strip().casefold() != "pcb edge":
            continue
        layer = first(item, "layer")
        anchor = first(item, "at")
        if (layer is None or len(layer) < 2 or layer[1] != "Cmts.User"
                or anchor is None or len(anchor) < 3):
            continue
        labels.append((item[2].strip(), (float(anchor[1]), float(anchor[2]))))
    if not labels:
        return []

    lines = []
    for item in children(footprint, "fp_line"):
        layer = first(item, "layer")
        start, end = first(item, "start"), first(item, "end")
        if (layer is None or len(layer) < 2 or layer[1] != "Cmts.User"
                or start is None or end is None or len(start) < 3 or len(end) < 3):
            continue
        first_point = (float(start[1]), float(start[2]))
        second_point = (float(end[1]), float(end[2]))
        if math.hypot(second_point[0] - first_point[0], second_point[1] - first_point[1]) <= 1e-9:
            continue
        lines.append((first_point, second_point))

    datums = []
    for label, anchor in labels:
        matching_lines = [
            (start, end)
            for start, end in lines
            if math.hypot((start[0] + end[0]) / 2 - anchor[0],
                          (start[1] + end[1]) / 2 - anchor[1]) <= 0.05
        ]
        if len(matching_lines) != 1:
            datums.append({
                "name": label,
                "status": "unknown",
                "local_segment_mm": None,
                "evidence": {
                    "status": "observed",
                    "source_id": source_id,
                    "locator": f"{reference} Cmts.User {label} text",
                    "sha256": source_sha256,
                },
            })
            continue
        start, end = matching_lines[0]
        datums.append({
            "name": label,
            "status": "observed",
            "local_segment_mm": [list(start), list(end)],
            "evidence": {
                "status": "observed",
                "source_id": source_id,
                "locator": f"{reference} Cmts.User {label} line",
                "sha256": source_sha256,
            },
        })
    return datums


def extract_kicad_board_outline(path, *, source_id=None, arc_step_mm=1.5):
    """Extract a sampled, conservative polygon from connected Edge.Cuts."""
    source_path = Path(path)
    root = read_sexpr(source_path)
    segments = []
    for kind in ("gr_line", "gr_rect", "gr_poly", "gr_arc"):
        for primitive in children(root, kind):
            layer = first(primitive, "layer")
            if not layer or len(layer) < 2 or layer[1] != "Edge.Cuts":
                continue
            if kind == "gr_rect":
                start, end = first(primitive, "start"), first(primitive, "end")
                if start and end and len(start) >= 3 and len(end) >= 3:
                    x1, y1, x2, y2 = map(float, (start[1], start[2], end[1], end[2]))
                    corners = [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]
                    segments.extend(
                        (corners[index], corners[(index + 1) % len(corners)], None)
                        for index in range(len(corners))
                    )
                continue
            points = first(primitive, "pts")
            if points:
                polygon_points = [
                    (float(point[1]), float(point[2]))
                    for point in children(points, "xy") if len(point) >= 3
                ]
                if len(polygon_points) >= 3:
                    segments.extend(
                        (polygon_points[index], polygon_points[(index + 1) % len(polygon_points)], None)
                        for index in range(len(polygon_points))
                    )
                continue
            start, end = first(primitive, "start"), first(primitive, "end")
            if not start or not end or len(start) < 3 or len(end) < 3:
                continue
            start_point = (float(start[1]), float(start[2]))
            end_point = (float(end[1]), float(end[2]))
            midpoint_node = first(primitive, "mid") if kind == "gr_arc" else None
            midpoint = (
                (float(midpoint_node[1]), float(midpoint_node[2]))
                if midpoint_node and len(midpoint_node) >= 3 else None
            )
            segments.append((start_point, end_point, midpoint))
    outline = _join_outline_segments(segments, arc_step_mm=arc_step_mm)
    if len(outline) < 4:
        raise ValueError("KiCad Edge.Cuts primitives do not form a closed board boundary.")
    source_sha256 = hashlib.sha256(source_path.read_bytes()).hexdigest()
    return {
        "outline_local_mm": outline,
        "status": "observed",
        "conservative": any(midpoint is not None for _, _, midpoint in segments),
        "source_segment_count": len(segments),
        "source_id": source_id or source_path.as_posix(),
        "source_sha256": source_sha256,
        "source_scope": "KiCad Edge.Cuts primitives only; no component coordinates or routes read",
    }


def _join_outline_segments(segments, *, tolerance=1e-5, arc_step_mm=0.5):
    remaining = list(segments)
    if not remaining:
        return []

    def same_point(left, right):
        return math.hypot(left[0] - right[0], left[1] - right[1]) <= tolerance

    start, end, midpoint = remaining.pop(0)
    chain = _sample_edge_segment(start, end, midpoint, arc_step_mm)
    first_point = chain[0]
    current_point = chain[-1]
    while remaining:
        match_index = next(
            (index for index, (left, right, _) in enumerate(remaining)
             if same_point(left, current_point) or same_point(right, current_point)),
            None,
        )
        if match_index is None:
            raise ValueError("KiCad Edge.Cuts primitives contain an open boundary.")
        left, right, midpoint = remaining.pop(match_index)
        if same_point(left, current_point):
            next_chain = _sample_edge_segment(left, right, midpoint, arc_step_mm)
        else:
            next_chain = _sample_edge_segment(right, left, midpoint, arc_step_mm)
        chain.extend(next_chain[1:])
        current_point = chain[-1]
    if not same_point(current_point, first_point):
        raise ValueError("KiCad Edge.Cuts primitives do not close.")
    chain[-1] = chain[0]
    return [[x, y] for x, y in chain]


def _sample_edge_segment(start, end, midpoint, maximum_step_mm):
    if midpoint is None:
        return [start, end]
    center = _circle_center(start, midpoint, end)
    radius = math.hypot(start[0] - center[0], start[1] - center[1])
    start_angle = math.atan2(start[1] - center[1], start[0] - center[0])
    middle_angle = math.atan2(midpoint[1] - center[1], midpoint[0] - center[0])
    end_angle = math.atan2(end[1] - center[1], end[0] - center[0])
    ccw_sweep = (end_angle - start_angle) % (2 * math.pi)
    ccw_middle = (middle_angle - start_angle) % (2 * math.pi)
    sweep = ccw_sweep if ccw_middle <= ccw_sweep + 1e-9 else ccw_sweep - 2 * math.pi
    steps = max(2, math.ceil(abs(sweep) * radius / maximum_step_mm))
    points = [
        (center[0] + radius * math.cos(start_angle + sweep * index / steps),
         center[1] + radius * math.sin(start_angle + sweep * index / steps))
        for index in range(steps + 1)
    ]
    points[0], points[-1] = start, end
    return points


def _circle_center(first_point, middle_point, last_point):
    x1, y1 = first_point
    x2, y2 = middle_point
    x3, y3 = last_point
    determinant = 2 * (x1 * (y2 - y3) + x2 * (y3 - y1) + x3 * (y1 - y2))
    if abs(determinant) <= 1e-12:
        raise ValueError("KiCad Edge.Cuts arc points are collinear.")
    first_square = x1 * x1 + y1 * y1
    middle_square = x2 * x2 + y2 * y2
    last_square = x3 * x3 + y3 * y3
    center_x = (
        first_square * (y2 - y3)
        + middle_square * (y3 - y1)
        + last_square * (y1 - y2)
    ) / determinant
    center_y = (
        first_square * (x3 - x2)
        + middle_square * (x1 - x3)
        + last_square * (x2 - x1)
    ) / determinant
    return center_x, center_y


def extract_kicad_schematic_connectivity(path, *, component_references=None, source_id=None):
    """Build connectivity for one KiCad schematic, including its child sheets."""
    source_path = Path(path)
    root = read_sexpr(source_path)
    if children(root, "sheet"):
        return extract_kicad_schematic_project_connectivity(
            source_path,
            component_references=component_references,
            source_id=source_id,
        )
    return _extract_kicad_schematic_page_connectivity(
        source_path,
        component_references=component_references,
        source_id=source_id,
    )


def _extract_kicad_schematic_page_connectivity(path, *, component_references=None, source_id=None):
    """Build a schematic pin-net model from symbol pins, wires, labels, and junctions."""
    source_path = Path(path)
    root = read_sexpr(source_path)
    source_sha256 = hashlib.sha256(source_path.read_bytes()).hexdigest()
    allowed_references = set(component_references) if component_references is not None else None
    library_symbols = {
        symbol[1]: symbol
        for symbol in children(first(root, "lib_symbols") or [], "symbol")
        if len(symbol) > 1 and isinstance(symbol[1], str)
    }
    wires = []
    for wire in children(root, "wire"):
        points = first(wire, "pts")
        coordinates = [
            _sheet_point(point)
            for point in children(points or [], "xy")
            if len(point) >= 3
        ]
        wires.extend(zip(coordinates, coordinates[1:]))

    labels = []
    for kind in ("label", "global_label", "hierarchical_label"):
        for label in children(root, kind):
            anchor = first(label, "at")
            if len(label) > 1 and anchor and len(anchor) >= 3:
                labels.append((str(label[1]), _sheet_point(anchor), kind))
    junctions = [
        _sheet_point(anchor)
        for junction in children(root, "junction")
        if (anchor := first(junction, "at")) and len(anchor) >= 3
    ]
    no_connects = {
        _sheet_point(anchor)
        for item in children(root, "no_connect")
        if (anchor := first(item, "at")) and len(anchor) >= 3
    }

    instances = []
    power_pins = []
    local_power_markers = []
    component_metadata = {}
    diagnostics = []
    for symbol in children(root, "symbol"):
        properties = {
            item[1]: item[2]
            for item in children(symbol, "property")
            if len(item) > 2 and isinstance(item[1], str) and isinstance(item[2], str)
        }
        reference = properties.get("Reference")
        library_id = first(symbol, "lib_id")
        if not reference or not library_id or len(library_id) < 2:
            continue
        library = library_symbols.get(str(library_id[1]))
        if library is None:
            diagnostics.append(f"Missing embedded symbol definition for {reference}.")
            continue
        unit_node = first(symbol, "unit")
        unit = int(unit_node[1]) if unit_node and len(unit_node) > 1 else 1
        at = first(symbol, "at")
        if not at or len(at) < 4:
            diagnostics.append(f"Symbol {reference} has no exact placement transform.")
            continue
        anchor = (float(at[1]), float(at[2]))
        rotation = float(at[3])
        mirror_node = first(symbol, "mirror")
        mirror = str(mirror_node[1]) if mirror_node and len(mirror_node) > 1 else None
        instance_pin_numbers = {
            str(pin[1]) for pin in children(symbol, "pin") if len(pin) > 1
        }
        symbol_uuid = first(symbol, "uuid")
        on_board_node = first(symbol, "on_board")
        in_bom_node = first(symbol, "in_bom")
        if not reference.startswith("#") and (
            allowed_references is None or reference in allowed_references
        ):
            component_metadata[reference] = {
                "reference": reference,
                "value": properties.get("Value"),
                "footprint": properties.get("Footprint"),
                "library_symbol_id": str(library_id[1]),
                "schematic_component_id": (
                    str(symbol_uuid[1]) if symbol_uuid and len(symbol_uuid) > 1 else None
                ),
                "on_board": (
                    str(on_board_node[1]).casefold() == "yes"
                    if on_board_node and len(on_board_node) > 1 else None
                ),
                "in_bom": (
                    str(in_bom_node[1]).casefold() == "yes"
                    if in_bom_node and len(in_bom_node) > 1 else None
                ),
            }
        library_pins = []
        for unit_symbol in children(library, "symbol"):
            unit_match = re.search(r"_(\d+)_(\d+)$", str(unit_symbol[1]))
            if not unit_match or int(unit_match[1]) not in {0, unit}:
                continue
            library_pins.extend(children(unit_symbol, "pin"))
        for pin in library_pins:
            number_node = first(pin, "number")
            name_node = first(pin, "name")
            pin_at = first(pin, "at")
            if not number_node or len(number_node) < 2 or not pin_at or len(pin_at) < 4:
                continue
            number = str(number_node[1])
            if instance_pin_numbers and number not in instance_pin_numbers:
                continue
            local_x, local_y = float(pin_at[1]), float(pin_at[2])
            if mirror not in {None, "none", "x", "y"}:
                diagnostics.append(f"Symbol {reference} uses unsupported mirror mode {mirror!r}.")
                continue
            angle = math.radians(rotation)
            screen_x = local_x * math.cos(angle) - local_y * math.sin(angle)
            screen_y = -(local_x * math.sin(angle) + local_y * math.cos(angle))
            if mirror == "x":
                screen_y = -screen_y
            elif mirror == "y":
                screen_x = -screen_x
            screen_point = _sheet_coordinate((
                anchor[0] + screen_x,
                anchor[1] + screen_y,
            ))
            value = properties.get("Value")
            is_power = reference.startswith("#") and bool(value)
            if is_power:
                if len(pin) > 1 and pin[1] == "power_out":
                    local_power_markers.append(screen_point)
                else:
                    power_pins.append((str(value), screen_point))
            elif allowed_references is None or reference in allowed_references:
                instances.append({
                    "reference": reference,
                    "value": value,
                    "footprint": properties.get("Footprint"),
                    "schematic_component_id": (
                        str(symbol_uuid[1]) if symbol_uuid and len(symbol_uuid) > 1 else None
                    ),
                    "number": number,
                    "pin_name": str(name_node[1]) if name_node and len(name_node) > 1 else "",
                    "electrical_type": str(pin[1]) if len(pin) > 1 and isinstance(pin[1], str) else "unknown",
                    "point": screen_point,
                })

    all_points = {point for segment in wires for point in segment}
    all_points.update(junctions)
    all_points.update(point for _, point, _ in labels)
    all_points.update(point for _, point in power_pins)
    all_points.update(local_power_markers)
    all_points.update(no_connects)
    all_points.update(item["point"] for item in instances)

    sheet_port_points = []
    for sheet in children(root, "sheet"):
        sheet_uuid = first(sheet, "uuid")
        sheet_uuid = str(sheet_uuid[1]) if sheet_uuid and len(sheet_uuid) > 1 else None
        for pin in children(sheet, "pin"):
            anchor = first(pin, "at")
            if len(pin) > 1 and anchor and len(anchor) >= 3:
                point = _sheet_point(anchor)
                all_points.add(point)
                sheet_port_points.append({
                    "sheet_uuid": sheet_uuid,
                    "name": str(pin[1]),
                    "point": point,
                })

    union = _CoordinateUnion(all_points)

    for segment in wires:
        points_on_segment = sorted(
            (point for point in all_points if _sheet_point_on_segment(point, segment)),
            key=lambda point: (
                (point[0] - segment[0][0]) ** 2 + (point[1] - segment[0][1]) ** 2
            ),
        )
        for left, right in zip(points_on_segment, points_on_segment[1:]):
            union.join(left, right)

    points_by_label = {}
    for name, point, _ in labels:
        points_by_label.setdefault(name, []).append(point)
    for name, point in power_pins:
        points_by_label.setdefault(name, []).append(point)
    for connected_points in points_by_label.values():
        for point in connected_points[1:]:
            union.join(connected_points[0], point)

    labels_by_root = {}
    label_facts_by_root = {}
    for name, point, _ in labels:
        labels_by_root.setdefault(union.find(point), set()).add(name)
    for name, point, kind in labels:
        label_facts_by_root.setdefault(union.find(point), set()).add((name, kind))
    for name, point in power_pins:
        labels_by_root.setdefault(union.find(point), set()).add(name)
        label_facts_by_root.setdefault(union.find(point), set()).add((name, "power_symbol"))

    endpoints_by_root = {}
    roots_by_logical_pin = {}
    for instance in instances:
        logical_pin = (instance["reference"], instance["number"])
        root_key = union.find(instance["point"])
        roots_by_logical_pin.setdefault(logical_pin, set()).add(root_key)
        endpoints_by_root.setdefault(root_key, set()).add(
            f"{instance['reference']}/{instance['number']}"
        )
    for logical_pin, root_keys in roots_by_logical_pin.items():
        if len(root_keys) > 1:
            diagnostics.append(
                f"Schematic pin number {logical_pin[0]}/{logical_pin[1]} resolves to multiple nets."
            )

    wire_roots = {union.find(point) for segment in wires for point in segment}
    active_net_roots = {
        root_key for root_key, endpoints in endpoints_by_root.items()
        if labels_by_root.get(root_key) or len(endpoints) > 1 or root_key in wire_roots
    }
    net_ids = {
        root_key: "net:" + hashlib.sha256(
            "|".join(sorted(endpoints)).encode("utf-8")
        ).hexdigest()[:24]
        for root_key, endpoints in endpoints_by_root.items()
        if root_key in active_net_roots
    }
    points_by_root = {}
    for point in all_points:
        points_by_root.setdefault(union.find(point), set()).add(point)
    endpoints_by_id = {
        root_key: [
            {
                "reference": endpoint.split("/", 1)[0],
                "number": endpoint.split("/", 1)[1],
            }
            for endpoint in sorted(endpoints_by_root.get(root_key, set()))
        ]
        for root_key in points_by_root
    }
    net_groups = []
    net_aliases = []
    for root_key, points in points_by_root.items():
        endpoints = endpoints_by_id.get(root_key, [])
        label_facts = sorted(label_facts_by_root.get(root_key, set()))
        sheet_ports = [
            {"sheet_uuid": port["sheet_uuid"], "name": port["name"]}
            for port in sheet_port_points
            if union.find(port["point"]) == root_key
        ]
        if not endpoints and not label_facts and not sheet_ports and root_key not in wire_roots:
            continue
        net_id = net_ids.get(root_key)
        identity_payload = json.dumps(
            {
                "source_sha256": source_sha256,
                "endpoints": endpoints,
                "labels": label_facts,
                "points": sorted(points),
                "sheet_ports": sheet_ports,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        local_net_id = net_id or "local:" + hashlib.sha256(identity_payload).hexdigest()[:24]
        net_groups.append({
            "local_net_id": local_net_id,
            "net_id": net_id,
            "endpoints": endpoints,
            "labels": [
                {"name": name, "kind": kind}
                for name, kind in label_facts
            ],
            "sheet_ports": sheet_ports,
        })
        label_names = sorted({name for name, _ in label_facts})
        if len(label_names) > 1:
            net_aliases.append({
                "local_net_id": local_net_id,
                "names": label_names,
                "endpoints": endpoints,
            })
    pins_by_reference = {}
    for instance in instances:
        reference = instance["reference"]
        root_key = union.find(instance["point"])
        label_names = labels_by_root.get(root_key, set())
        net_id = net_ids.get(root_key)
        no_connect = instance["point"] in no_connects
        if no_connect and net_id is not None:
            diagnostics.append(
                f"No-Connect marker conflicts with a connected pin {reference}/{instance['number']}."
            )
        if no_connect:
            status = "explicit_no_connect"
            net_id = None
        elif net_id is not None:
            status = "connected"
        else:
            status = "unresolved_unconnected"
        pins_by_reference.setdefault(reference, []).append({
            "number": instance["number"],
            "pin_name": instance.get("pin_name", ""),
            "electrical_type": instance.get("electrical_type", "unknown"),
            "net_id": net_id,
            "net_names": sorted(label_names),
            "no_connect": no_connect,
            "status": status,
        })
    components = []
    for reference, metadata in sorted(component_metadata.items()):
        pins = pins_by_reference.get(reference, [])
        components.append({
            **metadata,
            "pins": sorted(pins, key=lambda item: (item["number"], item["net_id"] or "")),
        })
    unresolved_pin_count = sum(
        pin["status"] == "unresolved_unconnected"
        for component in components
        if component.get("on_board") is not False
        for pin in component["pins"]
    )
    if unresolved_pin_count:
        diagnostics.append(
            f"{unresolved_pin_count} on-board schematic pin entries lack a Net and an explicit No-Connect marker."
        )
    return {
        "status": "observed" if not diagnostics else "incomplete",
        "source_id": source_id or source_path.as_posix(),
        "source_sha256": source_sha256,
        "placement_notes": _extract_kicad_placement_notes(
            root,
            source_id or source_path.as_posix(),
            source_sha256,
        ),
        "component_count": len(components),
        "pin_entry_count": sum(len(item["pins"]) for item in components),
        "components": components,
        "net_groups": net_groups,
        "net_aliases": net_aliases,
        "diagnostics": diagnostics,
        "source_scope": "One KiCad schematic page, including symbol pins, wires, labels, power symbols, sheet pins, and No-Connect markers",
    }


def _extract_kicad_placement_notes(root, source_id, source_sha256):
    notes = []
    for item in children(root, "text"):
        if len(item) < 2 or not isinstance(item[1], str):
            continue
        text = item[1].strip()
        if not text.casefold().startswith("make sure "):
            continue
        uuid_node = first(item, "uuid")
        notes.append({
            "note_id": str(uuid_node[1]) if uuid_node and len(uuid_node) > 1 else None,
            "text": text,
            "source_id": source_id,
            "source_sha256": source_sha256,
        })
    return notes


def extract_kicad_schematic_project_connectivity(
    path,
    *,
    component_references=None,
    source_id=None,
):
    """Flatten a KiCad schematic hierarchy without merging page-local labels."""
    root_path = Path(path).resolve()
    project_root = root_path.parent.resolve()
    pages = []
    sheet_edges = []
    diagnostics = []
    seen_paths = set()

    def visit(
        page_path,
        parent_index=None,
        sheet_uuid=None,
        sheet_name=None,
        sheet_path=(),
    ):
        resolved_path = Path(page_path).resolve()
        if not resolved_path.is_relative_to(project_root):
            diagnostics.append(
                f"Schematic sheet path escapes the project directory: {resolved_path.name}."
            )
            return None
        if resolved_path in seen_paths:
            diagnostics.append(
                f"Repeated or cyclic schematic sheet file is unsupported: {resolved_path.name}."
            )
            return None
        if not resolved_path.is_file():
            diagnostics.append(f"Schematic sheet file is missing: {resolved_path.name}.")
            return None

        seen_paths.add(resolved_path)
        page_root = read_sexpr(resolved_path)
        page_source_id = resolved_path.relative_to(project_root).as_posix()
        page_result = _extract_kicad_schematic_page_connectivity(
            resolved_path,
            component_references=component_references,
            source_id=page_source_id,
        )
        page_index = len(pages)
        pages.append({
            "source_id": page_source_id,
            "source_sha256": page_result["source_sha256"],
            "page_uuid": _schematic_uuid(page_root),
            "parent_index": parent_index,
            "sheet_uuid": sheet_uuid,
            "sheet_name": sheet_name,
            "sheet_path": list(sheet_path),
            "result": page_result,
        })
        diagnostics.extend(page_result.get("diagnostics", []))
        if parent_index is not None:
            sheet_edges.append({
                "parent_index": parent_index,
                "child_index": page_index,
                "sheet_uuid": sheet_uuid,
                "sheet_name": sheet_name,
            })

        for sheet in children(page_root, "sheet"):
            properties = {
                item[1]: item[2]
                for item in children(sheet, "property")
                if len(item) > 2 and isinstance(item[1], str) and isinstance(item[2], str)
            }
            child_name = properties.get("Sheet name") or properties.get("Sheetname")
            child_filename = properties.get("Sheet file") or properties.get("Sheetfile")
            sheet_uuid_node = first(sheet, "uuid")
            child_sheet_uuid = (
                str(sheet_uuid_node[1])
                if sheet_uuid_node and len(sheet_uuid_node) > 1 else None
            )
            if not child_name or not child_filename or not child_sheet_uuid:
                diagnostics.append(
                    f"Schematic sheet in {page_source_id} lacks an exact name, file, or UUID."
                )
                continue
            visit(
                resolved_path.parent / child_filename,
                parent_index=page_index,
                sheet_uuid=child_sheet_uuid,
                sheet_name=child_name,
                sheet_path=(*sheet_path, child_name),
            )
        return page_index

    visit(root_path)
    if not pages:
        raise ValueError("Schematic project contains no readable pages.")

    disjoint_parent = {}

    def add_node(node):
        disjoint_parent.setdefault(node, node)

    def find_node(node):
        parent = disjoint_parent[node]
        if parent != node:
            disjoint_parent[node] = find_node(parent)
        return disjoint_parent[node]

    def join_nodes(left, right):
        left_root = find_node(left)
        right_root = find_node(right)
        if left_root != right_root:
            disjoint_parent[max(left_root, right_root)] = min(left_root, right_root)

    group_by_node = {}
    for page_index, page in enumerate(pages):
        for group in page["result"].get("net_groups", []):
            node = (page_index, group["local_net_id"])
            add_node(node)
            group_by_node[node] = group

    nodes_by_global_name = {}
    for node, group in group_by_node.items():
        for label in group.get("labels", []):
            if label.get("kind") in {"global_label", "power_symbol"}:
                nodes_by_global_name.setdefault(label["name"], []).append(node)
    for nodes in nodes_by_global_name.values():
        for node in nodes[1:]:
            join_nodes(nodes[0], node)

    child_hierarchical_nodes = {}
    for node, group in group_by_node.items():
        for label in group.get("labels", []):
            if label.get("kind") == "hierarchical_label":
                child_hierarchical_nodes.setdefault(
                    (node[0], label["name"]), []
                ).append(node)

    matched_hierarchical_nodes = set()
    for edge in sheet_edges:
        parent_index = edge["parent_index"]
        child_index = edge["child_index"]
        sheet_uuid = edge["sheet_uuid"]
        parent_ports = []
        for node, group in group_by_node.items():
            if node[0] != parent_index:
                continue
            for port in group.get("sheet_ports", []):
                if port.get("sheet_uuid") == sheet_uuid:
                    parent_ports.append((node, port["name"]))
        for parent_node, port_name in parent_ports:
            child_nodes = child_hierarchical_nodes.get((child_index, port_name), [])
            if not child_nodes:
                diagnostics.append(
                    f"Sheet port {edge['sheet_name']}/{port_name} has no matching child hierarchical label."
                )
                continue
            for child_node in child_nodes:
                join_nodes(parent_node, child_node)
                matched_hierarchical_nodes.add(child_node)

    for (page_index, label_name), nodes in child_hierarchical_nodes.items():
        if any(node not in matched_hierarchical_nodes for node in nodes):
            diagnostics.append(
                f"Hierarchical label {label_name} on {pages[page_index]['source_id']} has no parent sheet pin."
            )

    endpoints_by_root = {}
    labels_by_root = {}
    nodes_by_root = {}
    for node, group in group_by_node.items():
        root_node = find_node(node)
        nodes_by_root.setdefault(root_node, []).append(node)
        for endpoint in group.get("endpoints", []):
            endpoints_by_root.setdefault(root_node, set()).add(
                f"{endpoint['reference']}/{endpoint['number']}"
            )
        for label in group.get("labels", []):
            labels_by_root.setdefault(root_node, set()).add(label["name"])
            page_path = pages[node[0]]["sheet_path"]
            if label.get("kind") == "label" and page_path:
                labels_by_root[root_node].add(
                    "/".join((*page_path, label["name"]))
                )

    net_id_by_root = {
        root_node: "net:" + hashlib.sha256(
            "|".join(sorted(endpoints)).encode("utf-8")
        ).hexdigest()[:24]
        for root_node, endpoints in endpoints_by_root.items()
        if endpoints
    }
    components_by_reference = {}
    local_group_by_net = {
        (page_index, group["net_id"]): group
        for page_index, page in enumerate(pages)
        for group in page["result"].get("net_groups", [])
        if group.get("net_id") is not None
    }
    for page_index, page in enumerate(pages):
        for component in page["result"].get("components", []):
            reference = component["reference"]
            if reference in components_by_reference:
                diagnostics.append(f"Duplicate schematic reference across pages: {reference}.")
                continue
            copied_component = {
                **component,
                "schematic_sheet_instance_id": page["sheet_uuid"],
                "pins": [],
            }
            for pin in component.get("pins", []):
                copied_pin = dict(pin)
                local_net_id = pin.get("net_id")
                if local_net_id is not None:
                    local_group = local_group_by_net.get((page_index, local_net_id))
                    if local_group is None:
                        diagnostics.append(
                            f"Schematic pin {reference}/{pin['number']} has no page-net group."
                        )
                    else:
                        node = (page_index, local_group["local_net_id"])
                        root_node = find_node(node)
                        copied_pin["net_id"] = net_id_by_root.get(root_node)
                        copied_pin["net_names"] = sorted(labels_by_root.get(root_node, set()))
                        copied_pin["status"] = (
                            "explicit_no_connect"
                            if copied_pin.get("no_connect") else "connected"
                        )
                copied_component["pins"].append(copied_pin)
            components_by_reference[reference] = copied_component

    net_groups = []
    net_aliases = []
    for root_node, nodes in nodes_by_root.items():
        endpoints = sorted(endpoints_by_root.get(root_node, set()))
        label_names = sorted(labels_by_root.get(root_node, set()))
        project_net_id = net_id_by_root.get(root_node)
        net_groups.append({
            "net_id": project_net_id,
            "endpoints": [
                {"reference": endpoint.split("/", 1)[0], "number": endpoint.split("/", 1)[1]}
                for endpoint in endpoints
            ],
            "labels": label_names,
            "source_pages": sorted({pages[node[0]]["source_id"] for node in nodes}),
        })
        if project_net_id is not None and len(label_names) > 1:
            net_aliases.append({
                "net_id": project_net_id,
                "names": label_names,
                "endpoints": endpoints,
            })

    source_pages = [
        {"source_id": page["source_id"], "sha256": page["source_sha256"]}
        for page in pages
    ]
    if len(source_pages) == 1:
        project_sha256 = source_pages[0]["sha256"]
    else:
        project_sha256 = hashlib.sha256(json.dumps(
            source_pages,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")).hexdigest()
    components = [components_by_reference[key] for key in sorted(components_by_reference)]
    placement_notes = [
        note
        for page in pages
        for note in page["result"].get("placement_notes", [])
    ]
    return {
        "status": "observed" if not diagnostics else "incomplete",
        "source_id": source_id or root_path.as_posix(),
        "source_sha256": project_sha256,
        "source_pages": source_pages,
        "component_count": len(components),
        "pin_entry_count": sum(len(item["pins"]) for item in components),
        "net_count": sum(group["net_id"] is not None for group in net_groups),
        "components": components,
        "placement_notes": placement_notes,
        "net_groups": net_groups,
        "net_aliases": net_aliases,
        "diagnostics": diagnostics,
        "source_scope": "KiCad project hierarchy with page-local labels, cross-page global power/labels, hierarchical sheet pins, and No-Connect markers",
    }


def _schematic_uuid(root):
    uuid_node = first(root, "uuid")
    return str(uuid_node[1]) if uuid_node and len(uuid_node) > 1 else None


def compare_kicad_schematic_to_board(schematic, board_footprints):
    """Compare native schematic pin nets to every declared physical pad instance."""
    result = {
        "missing_components": [],
        "extra_components": [],
        "schematic_component_identity_mismatches": [],
        "footprint_mismatches": [],
        "missing_pads": [],
        "extra_pads": [],
        "net_mismatches": [],
        "unexplained_no_connects": [],
        "unresolved_unconnected_pins": [],
        "physical_only_components": [],
        "diagnostics": list(schematic.get("diagnostics", [])),
    }
    schematic_rows = schematic.get("components")
    if not isinstance(schematic_rows, list):
        raise ValueError("Schematic connectivity input has no component array.")
    schematic_by_reference = {}
    for component in schematic_rows:
        reference = component.get("reference")
        if not isinstance(reference, str) or not reference:
            result["diagnostics"].append("Schematic component has no exact reference.")
            continue
        if reference in schematic_by_reference:
            result["diagnostics"].append(f"Duplicate schematic reference {reference}.")
            continue
        schematic_by_reference[reference] = component

    board_by_reference = {}
    for footprint in board_footprints:
        reference = footprint.get("reference")
        if not isinstance(reference, str) or not reference:
            result["diagnostics"].append("Board footprint has no exact reference.")
            continue
        if reference in board_by_reference:
            result["diagnostics"].append(f"Duplicate board reference {reference}.")
            continue
        board_by_reference[reference] = footprint

    schematic_references = set(schematic_by_reference)
    excluded_off_board_references = {
        reference
        for reference, component in schematic_by_reference.items()
        if component.get("on_board") is False
    }
    schematic_references.difference_update(excluded_off_board_references)
    board_references = set(board_by_reference)
    result["missing_components"] = sorted(schematic_references - board_references)
    result["extra_components"] = sorted(board_references - schematic_references)
    expected_nets = {}
    actual_nets = {}

    def normalize_board_net(value):
        if isinstance(value, str) and value.startswith("/"):
            return value[1:]
        return value

    for reference in sorted(schematic_references & board_references):
        component = schematic_by_reference[reference]
        footprint = board_by_reference[reference]
        schematic_identity = component.get("schematic_component_id")
        board_identity = footprint.get("schematic_component_id")
        schematic_page_identity = component.get("schematic_sheet_instance_id")
        board_page_identity = footprint.get("schematic_sheet_instance_id")
        if (
            not schematic_identity
            or schematic_identity != board_identity
            or schematic_page_identity is not None
            and board_page_identity is not None
            and schematic_page_identity != board_page_identity
        ):
            result["schematic_component_identity_mismatches"].append({
                "reference": reference,
                "schematic_component_id": schematic_identity,
                "board_schematic_component_id": board_identity,
                "schematic_sheet_instance_id": schematic_page_identity,
                "board_sheet_instance_id": board_page_identity,
            })
        schematic_footprint = component.get("footprint")
        board_footprint = footprint.get("lib_id")
        if not schematic_footprint or schematic_footprint != board_footprint:
            result["footprint_mismatches"].append({
                "reference": reference,
                "schematic_footprint": schematic_footprint,
                "board_footprint": board_footprint,
            })

        pins_by_number = {}
        for pin in component.get("pins", []):
            pins_by_number.setdefault(pin.get("number"), []).append(pin)
        pads_by_number = {}
        for pad in footprint.get("pads", []):
            pads_by_number.setdefault(pad.get("number"), []).append(pad)
        for number, pins in pins_by_number.items():
            logical_key = (reference, number)
            net_ids = {pin.get("net_id") for pin in pins}
            if len(net_ids) != 1:
                result["diagnostics"].append(
                    f"Schematic pin number {reference}/{number} maps to multiple nets."
                )
                continue
            net_id = next(iter(net_ids))
            expected_nets[logical_key] = net_id
            pads = pads_by_number.get(number, [])
            if not pads:
                result["missing_pads"].append({"reference": reference, "number": number})
                continue
            labels = {label for pin in pins for label in pin.get("net_names", [])}
            no_connect = any(pin.get("no_connect") is True for pin in pins)
            if net_id is None and not no_connect:
                result["unresolved_unconnected_pins"].append({
                    "reference": reference,
                    "number": number,
                })
            for pad in pads:
                pad_net = normalize_board_net(pad.get("net_name"))
                actual_nets.setdefault(logical_key, []).append(pad_net)
                if net_id is None:
                    if pad_net is not None:
                        mismatch = True
                    else:
                        mismatch = False
                    if no_connect and mismatch:
                        result["unexplained_no_connects"].append({
                            "reference": reference,
                            "number": number,
                            "physical_pad_id": pad.get("primitive_id"),
                            "board_net": pad_net,
                        })
                    continue
                if pad_net is None or labels and pad_net not in labels:
                    result["net_mismatches"].append({
                        "reference": reference,
                        "number": number,
                        "physical_pad_id": pad.get("primitive_id"),
                        "schematic_net_names": sorted(labels),
                        "board_net": pad_net,
                    })

        if component.get("pins"):
            for number, pads in pads_by_number.items():
                if number not in pins_by_number:
                    result["extra_pads"].extend({
                        "reference": reference,
                        "number": number,
                        "physical_pad_id": pad.get("primitive_id"),
                        "board_net": pad.get("net_name"),
                    } for pad in pads)

        if not component.get("pins"):
            pads = footprint.get("pads", [])
            is_unplated_mechanical = bool(pads) and all(
                pad.get("type") == "np_thru_hole" and pad.get("net_name") is None
                for pad in pads
            )
            if is_unplated_mechanical:
                result["physical_only_components"].append({
                    "reference": reference,
                    "classification": "observed_unplated_mechanical",
                    "pad_count": len(pads),
                })
            else:
                result["diagnostics"].append(
                    f"Padless schematic component {reference} lacks a verified physical-only classification."
                )

    unexplained_extra_components = []
    for reference in result["extra_components"]:
        footprint = board_by_reference[reference]
        pads = footprint.get("pads", [])
        if pads and all(
            pad.get("type") == "np_thru_hole" and pad.get("net_name") is None
            for pad in pads
        ):
            result["physical_only_components"].append({
                "reference": reference,
                "classification": "observed_unplated_mechanical",
                "pad_count": len(pads),
            })
        else:
            unexplained_extra_components.append(reference)
            result["diagnostics"].append(
                f"Unexplained board-only component {reference} has no schematic symbol."
            )
    result["extra_components"] = unexplained_extra_components

    connected_endpoints = [
        endpoint for endpoint, net_id in expected_nets.items() if net_id is not None
    ]
    for index, left in enumerate(connected_endpoints):
        for right in connected_endpoints[index + 1:]:
            same_schematic_net = expected_nets[left] == expected_nets[right]
            left_board_nets = set(actual_nets.get(left, []))
            right_board_nets = set(actual_nets.get(right, []))
            if not left_board_nets or not right_board_nets:
                continue
            same_board_net = bool(left_board_nets & right_board_nets)
            if same_schematic_net != same_board_net:
                result["net_mismatches"].append({
                    "endpoints": [list(left), list(right)],
                    "schematic_same_net": same_schematic_net,
                    "board_same_net": same_board_net,
                })

    result["counts"] = {
        "schematic_components": len(schematic_by_reference),
        "schematic_components_expected_on_board": len(schematic_references),
        "schematic_components_explicitly_off_board": len(excluded_off_board_references),
        "board_components": len(board_by_reference),
        "schematic_pin_numbers": len(expected_nets),
        "physical_pad_instances": sum(len(item.get("pads", [])) for item in board_footprints),
        "physical_only_components": len(result["physical_only_components"]),
    }
    failures = (
        "missing_components",
        "extra_components",
        "schematic_component_identity_mismatches",
        "footprint_mismatches",
        "missing_pads",
        "extra_pads",
        "net_mismatches",
        "unexplained_no_connects",
        "unresolved_unconnected_pins",
        "diagnostics",
    )
    result["status"] = "pass" if not any(result[key] for key in failures) else "fail"
    return result


def compare_kicad_schematic_to_native_netlist(schematic, native_netlist, *, component_references=None):
    """Compare imported native Pro SCH pin-net partitions with the KiCad schematic graph."""
    result = {
        "missing_components": [],
        "extra_components": [],
        "missing_pins": [],
        "extra_pins": [],
        "net_partition_mismatches": [],
        "named_net_mismatches": [],
        "no_connect_mismatches": [],
        "diagnostics": [],
    }
    if not isinstance(schematic, Mapping) or schematic.get("status") != "observed":
        raise ValueError("A complete observed KiCad schematic connectivity graph is required.")
    if not isinstance(native_netlist, Mapping) or not isinstance(native_netlist.get("components"), dict):
        raise ValueError("Native JLCEDA schematic netlist is malformed.")
    expected = _unique_index_for_compare(schematic.get("components", []), "reference", "KiCad schematic")
    selected = set(component_references) if component_references is not None else set(expected)
    if selected != set(expected):
        raise ValueError("Selected reference inventory must equal the supplied schematic graph inventory.")

    native_by_reference = {}
    for key, component in native_netlist["components"].items():
        if not isinstance(component, dict) or not isinstance(component.get("props"), dict):
            result["diagnostics"].append("Native component record is malformed.")
            continue
        reference = component["props"].get("Designator") or key
        if reference not in selected:
            continue
        if reference in native_by_reference:
            result["diagnostics"].append(f"Duplicate native designator {reference}.")
            continue
        native_by_reference[reference] = component

    result["missing_components"] = sorted(set(expected) - set(native_by_reference))
    result["extra_components"] = sorted(set(native_by_reference) - set(expected))
    kicad_pin_nets = {}
    native_pin_nets = {}
    kicad_labels = {}
    for reference in sorted(set(expected) & set(native_by_reference)):
        schematic_pins = {}
        for pin in expected[reference].get("pins", []):
            number = pin.get("number")
            if not isinstance(number, str) or number in schematic_pins:
                result["diagnostics"].append(f"Duplicate or invalid KiCad schematic pin {reference}/{number}.")
                continue
            schematic_pins[number] = pin
        native_map = native_by_reference[reference].get("pinInfoMap")
        if not isinstance(native_map, dict):
            result["diagnostics"].append(f"Native schematic pinInfoMap is absent for {reference}.")
            continue
        native_pins = {}
        for key, pin in native_map.items():
            if not isinstance(pin, dict):
                result["diagnostics"].append(f"Malformed native pin {reference}/{key}.")
                continue
            number = pin.get("number") if isinstance(pin.get("number"), str) and pin.get("number") else str(key)
            if number in native_pins:
                result["diagnostics"].append(f"Duplicate native logical pin number {reference}/{number}.")
                continue
            native_pins[number] = pin
        result["missing_pins"].extend(
            {"reference": reference, "number": number}
            for number in sorted(set(schematic_pins) - set(native_pins))
        )
        result["extra_pins"].extend(
            {"reference": reference, "number": number}
            for number in sorted(set(native_pins) - set(schematic_pins))
        )
        for number in sorted(set(schematic_pins) & set(native_pins)):
            key = (reference, number)
            source_pin = schematic_pins[number]
            source_no_connect = source_pin.get("no_connect") is True
            source_net_id = source_pin.get("net_id")
            target_net = native_pins[number].get("net")
            target_no_connect = (
                not isinstance(target_net, str) or not target_net
                or target_net.startswith("unconnected-(")
            )
            if source_no_connect != target_no_connect:
                result["no_connect_mismatches"].append({
                    "reference": reference, "number": number,
                    "schematic_no_connect": source_no_connect,
                    "native_no_connect": target_no_connect,
                })
            kicad_pin_nets[key] = source_net_id if not source_no_connect else None
            native_pin_nets[key] = target_net if not target_no_connect else None
            labels = set(source_pin.get("net_names", []))
            kicad_labels[key] = labels
            if target_net and labels:
                normalized_target = _normalize_net_name(target_net)
                normalized_labels = {_normalize_net_name(name) for name in labels}
                if normalized_target not in normalized_labels:
                    result["named_net_mismatches"].append({
                        "reference": reference,
                        "number": number,
                        "schematic_net_names": sorted(labels),
                        "native_net": target_net,
                    })

    shared_pins = sorted(set(kicad_pin_nets) & set(native_pin_nets))
    for index, left in enumerate(shared_pins):
        left_source, left_native = kicad_pin_nets[left], native_pin_nets[left]
        if left_source is None or left_native is None:
            continue
        for right in shared_pins[index + 1:]:
            right_source, right_native = kicad_pin_nets[right], native_pin_nets[right]
            if right_source is None or right_native is None:
                continue
            if (left_source == right_source) != (left_native == right_native):
                result["net_partition_mismatches"].append({
                    "endpoints": [list(left), list(right)],
                    "schematic_same_net": left_source == right_source,
                    "native_same_net": left_native == right_native,
                })
    result["counts"] = {
        "schematic_components": len(expected),
        "native_components": len(native_by_reference),
        "schematic_pins": len(kicad_pin_nets),
        "native_matched_pins": len(native_pin_nets),
        "unique_schematic_nets": len({value for value in kicad_pin_nets.values() if value is not None}),
        "unique_native_nets": len({value for value in native_pin_nets.values() if value is not None}),
    }
    failures = (
        "missing_components", "extra_components", "missing_pins", "extra_pins",
        "net_partition_mismatches", "named_net_mismatches", "no_connect_mismatches", "diagnostics",
    )
    result["status"] = "pass" if not any(result[key] for key in failures) else "fail"
    return result


def _unique_index_for_compare(rows, key, label):
    if not isinstance(rows, list):
        raise ValueError(f"{label} must contain a component list.")
    result = {}
    for row in rows:
        identity = row.get(key) if isinstance(row, dict) else None
        if not isinstance(identity, str) or not identity or identity in result:
            raise ValueError(f"{label} has a missing or duplicate {key}.")
        result[identity] = row
    return result


def _normalize_net_name(value):
    while value.startswith("/"):
        value = value[1:]
    return value


def _sheet_point(node):
    return _sheet_coordinate((float(node[1]), float(node[2])))


def _sheet_coordinate(point, *, precision=4):
    return (round(float(point[0]), precision), round(float(point[1]), precision))


def _sheet_point_on_segment(point, segment, *, tolerance=1e-4):
    start, end = segment
    cross = ((point[0] - start[0]) * (end[1] - start[1])
             - (point[1] - start[1]) * (end[0] - start[0]))
    if abs(cross) > tolerance:
        return False
    return (
        min(start[0], end[0]) - tolerance <= point[0] <= max(start[0], end[0]) + tolerance
        and min(start[1], end[1]) - tolerance <= point[1] <= max(start[1], end[1]) + tolerance
    )


class _CoordinateUnion:
    def __init__(self, points):
        self.parent = {point: point for point in points}

    def find(self, point):
        parent = self.parent[point]
        if parent != point:
            self.parent[point] = self.find(parent)
        return self.parent[point]

    def join(self, left, right):
        first, second = self.find(left), self.find(right)
        if first != second:
            self.parent[max(first, second)] = min(first, second)


def _convex_hull(points):
    """Return the conservative convex envelope of local courtyard vertices."""
    unique = sorted({(float(point[0]), float(point[1])) for point in points})
    if len(unique) < 3:
        return []

    def cross(origin, left, right):
        return ((left[0] - origin[0]) * (right[1] - origin[1])
                - (left[1] - origin[1]) * (right[0] - origin[0]))

    lower = []
    for point in unique:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], point) <= 0:
            lower.pop()
        lower.append(point)

    upper = []
    for point in reversed(unique):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], point) <= 0:
            upper.pop()
        upper.append(point)

    return [list(point) for point in lower[:-1] + upper[:-1]]


def parse_eagle(path):
    root=ET.parse(path).getroot();board=root.find("./drawing/board")
    if board is None:raise ValueError(f"{path.name}: board node is absent")
    edge_wires=[]
    for wire in board.findall("./plain/wire"):
        if wire.get("layer")=="20":edge_wires.append(wire)
    points=[]
    for wire in edge_wires:
        points.extend(((float(wire.get("x1")),float(wire.get("y1"))),(float(wire.get("x2")),float(wire.get("y2")))))
    if not points:raise ValueError(f"{path.name}: no EAGLE dimension-layer outline")
    xmin,xmax=min(x for x,y in points),max(x for x,y in points);ymin,ymax=min(y for x,y in points),max(y for x,y in points)
    elements=[]
    for element in board.findall("./elements/element"):
        rot=(element.get("rot") or "R0").lstrip("MR")
        elements.append({"reference":element.get("name"),"value":element.get("value"),"x":float(element.get("x")),
                         "y":float(element.get("y")),"rotation":float(rot or 0),"side":"bottom" if "M" in (element.get("rot") or "") else "top"})
    rules={item.get("name"):item.get("value") for item in board.findall("./designrules/param")}
    layer_setup=rules.get("layerSetup","")
    copper_layers=2 if layer_setup=="(1*16)" else max(2,layer_setup.count("*")+1) if layer_setup else None
    signal_counts={};vias=0;track_count=0
    for signal in board.findall("./signals/signal"):
        for wire in signal.findall("wire"):
            key=wire.get("layer","unknown");signal_counts[key]=signal_counts.get(key,0)+1;track_count+=1
        vias+=len(signal.findall("via"))
    return {"format":"EAGLE","board_file":path.name,"board_width_mm":round(xmax-xmin,3),
        "board_height_mm":round(ymax-ymin,3),"aspect_ratio":round(max((xmax-xmin)/(ymax-ymin),(ymax-ymin)/(xmax-xmin)),3),
        "copper_layer_count":copper_layers,"copper_layer_setup":layer_setup,"component_count":len(elements),
        "top_component_count":sum(p["side"]=="top" for p in elements),"bottom_component_count":sum(p["side"]=="bottom" for p in elements),
        "track_segment_count":track_count,"track_segments_by_layer":signal_counts,"via_count":vias,
        "outline_geometry_point_count":len(points),"components":elements,
        "bounds_mm":[round(xmin,3),round(ymin,3),round(xmax,3),round(ymax,3)]}


def spatial_profile(metrics):
    xmin,ymin,xmax,ymax=metrics["bounds_mm"];width=xmax-xmin;height=ymax-ymin
    counts=[[0 for _ in range(6)] for _ in range(6)]
    for item in metrics["components"]:
        col=min(5,max(0,int((item["x"]-xmin)/max(width,1e-9)*6)))
        row=min(5,max(0,int((item["y"]-ymin)/max(height,1e-9)*6)))
        counts[row][col]+=1
    total=metrics["component_count"]
    occupied=[{"row":r,"column":c,"component_count":counts[r][c],"share":round(counts[r][c]/max(total,1),4)}
              for r in range(6) for c in range(6) if counts[r][c]]
    metrics["placement_grid_6x6"]=counts;metrics["occupied_cells"]=occupied
    area=max(width*height,1e-9);metrics["component_density_per_cm2"]=round(total/area*100,2)
    metrics["track_segments_per_cm2"]=round(metrics["track_segment_count"]/area*100,2)
    metrics.pop("components",None);metrics.pop("bounds_mm",None)
    return metrics


def analyze(root=ROOT):
    cases={
        "rp2040-minimal":{"format":"KiCad","path":"local/board-challenges/sources/rp2040-minimal/package/RPI-RP2040-MINIMAL_R3-S1_public/RPI-RP2040-MINIMAL_R3-S1.kicad_pcb"},
        "feather-f405":{"format":"EAGLE","path":"local/board-challenges/sources/feather-f405/Adafruit_Feather_STM32F405_Express.brd"},
        "hackrf-one":{"format":"KiCad","path":"local/board-challenges/sources/hackrf-one/hackrf-one.kicad_pcb"}}
    result={}
    for key,item in cases.items():
        path=root/item["path"]
        if not path.is_file():raise FileNotFoundError(path)
        result[key]=spatial_profile(parse_kicad(path) if item["format"]=="KiCad" else parse_eagle(path))
        result[key]["source_path"]=item["path"]
    return result


def main():
    OUT.mkdir(parents=True,exist_ok=True)
    result=analyze()
    path=OUT/"reference-effects.json"
    path.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    print(path.relative_to(ROOT).as_posix())
    print(json.dumps({k:{field:v for field,v in item.items() if field!="placement_grid_6x6"} for k,item in result.items()},ensure_ascii=False,indent=2))


if __name__=="__main__":main()
