"""Extract source-bound board outline and mounting-hole pose geometry."""
from __future__ import annotations

import hashlib
import math
from pathlib import Path
import re
from typing import Any

from tools.board_challenge import children, extract_kicad_board_outline, first, read_sexpr


_MOUNT_HOLE_REFERENCES = ("MH1", "MH2", "MH3", "MH4")
_SOURCE_ID = "kicad-mechanical-geometry-source"
_KEEP_OUT_LAYER_SCOPE = ("F.Cu", "B.Cu")
_KEEP_OUT_FLAGS = ("tracks", "vias", "pads", "copperpour", "footprints")
_KEEP_OUT_GEOMETRY_TOLERANCE_MM = 1e-6


def extract_rp2040_reference_mechanical_geometry(path: str | Path) -> dict[str, Any]:
    """Return only Edge.Cuts and the four named NPTH mounting-hole features.

    Ordinary footprint placement, electrical nets, copper routes, vias and all
    non-mechanical geometry are not inspected. The SHA binds the result to the
    input bytes, but this function does not authenticate their provenance.
    """
    source_path = Path(path)
    source_bytes = source_path.read_bytes()
    source_sha256 = hashlib.sha256(source_bytes).hexdigest()
    root = read_sexpr(source_path)

    footprints_by_reference: dict[str, list[list[Any]]] = {
        reference: [] for reference in _MOUNT_HOLE_REFERENCES
    }
    for footprint in children(root, "footprint") + children(root, "module"):
        reference = _footprint_reference(footprint)
        if reference in footprints_by_reference:
            footprints_by_reference[reference].append(footprint)

    if any(len(matches) != 1 for matches in footprints_by_reference.values()):
        raise ValueError("The source must contain each MH1 through MH4 mounting-hole footprint exactly once.")

    holes = [
        _extract_mount_hole(footprints_by_reference[reference][0], index, source_sha256)
        for index, reference in enumerate(_MOUNT_HOLE_REFERENCES, start=1)
    ]
    outline = extract_kicad_board_outline(
        source_path,
        source_id=_SOURCE_ID,
    )
    if outline["source_sha256"] != source_sha256:
        raise ValueError("The source changed while mechanical geometry was being extracted.")

    return {
        "schema_version": "pcb-mechanical-geometry/1.2.0",
        "status": "observed",
        "units": "mm",
        "board_outline": {
            "sampled_polygon_mm": outline["outline_local_mm"],
            "conservative": outline["conservative"],
            "source_segment_count": outline["source_segment_count"],
        },
        "mounting_holes": holes,
        "source": {
            "source_id": _SOURCE_ID,
            "sha256": source_sha256,
            "scope": "KiCad Edge.Cuts, MH1-MH4 NPTH poses, and their F.Cu/B.Cu surface copper keepout zones",
        },
        "limitations": [
            "The source hash binds bytes but does not authenticate the source identity or license.",
            "Mounting-hole geometry does not establish enclosure datums, fastener fit, or assembly clearance.",
            "The sourced circular copper keepout applies to F.Cu and B.Cu only; it does not establish an inner-layer copper keepout for a four-layer target.",
            "No connector mating envelope, electrical rule, stackup, impedance, thermal, or power-integrity evidence is included.",
            "These observations do not pass the complete mechanical or assembly hard gate.",
        ],
    }


def _footprint_reference(footprint: list[Any]) -> str | None:
    for prop in children(footprint, "property"):
        if len(prop) > 2 and prop[1] == "Reference" and isinstance(prop[2], str):
            return prop[2]
    for text in children(footprint, "fp_text"):
        if len(text) > 2 and text[1] == "reference" and isinstance(text[2], str):
            return text[2]
    return None


def _extract_mount_hole(footprint: list[Any], index: int, source_sha256: str) -> dict[str, Any]:
    position = first(footprint, "at")
    if not position or len(position) < 3:
        raise ValueError("A named mounting hole has no exact board-frame pose.")
    center_x, center_y = _finite_number(position[1]), _finite_number(position[2])
    rotation = _finite_number(position[3]) % 360 if len(position) >= 4 else 0.0
    if not any(math.isclose(rotation, allowed, rel_tol=0.0, abs_tol=1e-9)
               for allowed in (0, 90, 180, 270)):
        raise ValueError("A named mounting hole must use a supported cardinal rotation.")
    layer = first(footprint, "layer")
    if not layer or len(layer) != 2 or layer[1] not in {"F.Cu", "B.Cu"}:
        raise ValueError("A named mounting hole must have an exact F.Cu or B.Cu footprint layer.")

    pads = children(footprint, "pad")
    if len(pads) != 1:
        raise ValueError("Each named mounting hole must contain exactly one physical Pad.")
    pad = pads[0]
    if len(pad) < 4 or pad[1] != "" or pad[2] != "np_thru_hole" or pad[3] != "circle":
        raise ValueError("Each named mounting hole must be one circular NPTH Pad with a blank number.")

    local_position = first(pad, "at")
    size = first(pad, "size")
    drill = first(pad, "drill")
    if (not local_position or len(local_position) < 3
            or _finite_number(local_position[1]) != 0
            or _finite_number(local_position[2]) != 0):
        raise ValueError("The circular NPTH Pad must be centered on its mounting-hole footprint.")
    if not size or len(size) < 3:
        raise ValueError("A named mounting hole has no circular Pad size.")
    pad_width, pad_height = _finite_number(size[1]), _finite_number(size[2])
    if pad_width <= 0 or pad_height <= 0 or not math.isclose(pad_width, pad_height, abs_tol=1e-9):
        raise ValueError("A named mounting-hole Pad must have a positive circular size.")
    if not drill or len(drill) != 2:
        raise ValueError("A named mounting hole must have one scalar drill diameter.")
    drill_diameter = _finite_number(drill[1])
    if drill_diameter <= 0:
        raise ValueError("A named mounting hole must have a positive drill diameter.")

    layers = first(pad, "layers")
    if not layers or "*.Mask" not in layers[1:]:
        raise ValueError("A named NPTH Pad is missing its solder-mask layer declaration.")

    keepout_diameter = _extract_surface_copper_keepout_diameter(footprint, (center_x, center_y))
    value_diameter = _annotation_keepout_diameter(footprint, "Value")
    description_diameter = _annotation_keepout_diameter(footprint, "Description")
    if not math.isclose(value_diameter, description_diameter, rel_tol=0.0,
                        abs_tol=_KEEP_OUT_GEOMETRY_TOLERANCE_MM):
        raise ValueError("The mounting-hole Value and Description disagree on the copper keepout diameter.")
    if not math.isclose(value_diameter, keepout_diameter, rel_tol=0.0,
                        abs_tol=_KEEP_OUT_GEOMETRY_TOLERANCE_MM):
        raise ValueError("The mounting-hole copper keepout annotations disagree with its embedded zone geometry.")

    return {
        "mechanical_feature_id": f"mounting-hole-{index}",
        "center_mm": [center_x, center_y],
        "rotation_degrees": rotation,
        "layer": layer[1],
        "finished_hole_diameter_mm": drill_diameter,
        "mask_pad_diameter_mm": pad_width,
        "plating": "non-plated-through-hole",
        "surface_copper_keepout_diameter_mm": keepout_diameter,
        "surface_copper_keepout_layers": list(_KEEP_OUT_LAYER_SCOPE),
        "surface_copper_keepout_disallow": list(_KEEP_OUT_FLAGS),
        "surface_copper_keepout_placement_enabled": False,
        "surface_copper_keepout_evidence": {
            "status": "observed",
            "source_id": _SOURCE_ID,
            "sha256": source_sha256,
            "locator": f"MH{index} Value/Description and embedded circular zone",
        },
    }


def _annotation_keepout_diameter(footprint: list[Any], property_name: str) -> float:
    matching = [
        prop for prop in children(footprint, "property")
        if len(prop) > 2 and prop[1] == property_name
    ]
    if len(matching) != 1 or not isinstance(matching[0][2], str):
        raise ValueError(f"A named mounting hole must have exactly one {property_name} keepout annotation.")
    text = matching[0][2]
    if property_name == "Value":
        pattern = r"(?:^|\s)KO\s*([0-9]+(?:\.[0-9]+)?)\s*mm(?:$|\s)"
    else:
        pattern = r"\bKeep\s*Out\s*Dia(?:meter)?\s*=\s*([0-9]+(?:\.[0-9]+)?)\s*mm\b"
    matches = re.findall(pattern, text, flags=re.IGNORECASE)
    if len(matches) != 1:
        raise ValueError(f"A named mounting-hole {property_name} must state one numeric copper keepout diameter in mm.")
    diameter = _finite_number(matches[0])
    if diameter <= 0:
        raise ValueError("A mounting-hole copper keepout diameter must be positive.")
    return diameter


def _extract_surface_copper_keepout_diameter(
    footprint: list[Any], footprint_center: tuple[float, float],
) -> float:
    zones = children(footprint, "zone")
    if len(zones) != 1:
        raise ValueError("Each named mounting hole must contain exactly one circular copper keepout zone.")
    zone = zones[0]

    layers = first(zone, "layers")
    if (not layers or len(layers) != len(_KEEP_OUT_LAYER_SCOPE) + 1
            or set(layers[1:]) != set(_KEEP_OUT_LAYER_SCOPE)
            or any(not isinstance(layer, str) for layer in layers[1:])):
        raise ValueError("A mounting-hole copper keepout must cover exactly F.Cu and B.Cu.")

    keepouts = children(zone, "keepout")
    if len(keepouts) != 1:
        raise ValueError("A mounting-hole copper zone must have exactly one keepout flag group.")
    flag_rows = keepouts[0][1:]
    flags: dict[str, str] = {}
    for row in flag_rows:
        if (not isinstance(row, list) or len(row) != 2
                or not isinstance(row[0], str) or not isinstance(row[1], str)
                or row[0] in flags):
            raise ValueError("A mounting-hole copper keepout has malformed or duplicate flags.")
        flags[row[0]] = row[1]
    if flags != {flag: "not_allowed" for flag in _KEEP_OUT_FLAGS}:
        raise ValueError("A mounting-hole copper keepout must disallow tracks, vias, pads, copper pours and footprints.")

    placement_records = children(zone, "placement")
    if len(placement_records) != 1:
        raise ValueError("A mounting-hole copper keepout must contain exactly one placement record.")
    enabled_records = children(placement_records[0], "enabled")
    if len(enabled_records) != 1 or len(enabled_records[0]) != 2 or enabled_records[0][1] != "no":
        raise ValueError("A mounting-hole copper keepout placement must be explicitly disabled.")

    polygons = children(zone, "polygon")
    if len(polygons) != 1:
        raise ValueError("A mounting-hole copper keepout must contain exactly one circular polygon.")
    point_lists = children(polygons[0], "pts")
    if len(point_lists) != 1:
        raise ValueError("A mounting-hole copper keepout polygon has ambiguous point data.")
    point_list = point_lists[0]
    arcs = [row for row in point_list[1:] if isinstance(row, list) and row and row[0] == "arc"]
    other_points = [row for row in point_list[1:] if not (isinstance(row, list) and row and row[0] == "arc")]
    if len(arcs) != 1 or other_points:
        raise ValueError("A mounting-hole copper keepout must be represented by one exact full-circle arc.")
    arc = arcs[0]
    start = first(arc, "start")
    middle = first(arc, "mid")
    end = first(arc, "end")
    if any(not point or len(point) != 3 for point in (start, middle, end)):
        raise ValueError("A mounting-hole copper keepout circular arc lacks exact start/mid/end points.")
    start_xy = (_finite_number(start[1]), _finite_number(start[2]))
    middle_xy = (_finite_number(middle[1]), _finite_number(middle[2]))
    end_xy = (_finite_number(end[1]), _finite_number(end[2]))
    tolerance = _KEEP_OUT_GEOMETRY_TOLERANCE_MM
    if (math.dist(start_xy, end_xy) > tolerance
            or math.dist(start_xy, middle_xy) <= tolerance):
        raise ValueError("A mounting-hole keepout arc is not encoded as a full circle.")
    center = ((start_xy[0] + middle_xy[0]) / 2, (start_xy[1] + middle_xy[1]) / 2)
    radius = math.dist(start_xy, middle_xy) / 2
    if (not math.isclose(center[0], footprint_center[0], rel_tol=0.0, abs_tol=tolerance)
            or not math.isclose(center[1], footprint_center[1], rel_tol=0.0, abs_tol=tolerance)):
        raise ValueError("A mounting-hole circular copper keepout must be centered on the footprint origin.")
    diameter = 2 * radius
    if not math.isfinite(diameter) or diameter <= 0:
        raise ValueError("A mounting-hole circular copper keepout diameter is invalid.")
    return diameter


def _finite_number(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("Mechanical geometry contains a non-numeric value.") from exc
    if not math.isfinite(number):
        raise ValueError("Mechanical geometry contains a non-finite value.")
    return number
