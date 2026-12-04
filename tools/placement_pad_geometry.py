"""Compare source-bound geometry to the native Pro physical Pad readback."""

from __future__ import annotations

import math
from typing import Mapping


def _positive_mil(value: object) -> bool:
    return type(value) in {int, float} and 0 < value <= 1_000_000


def placement_pad_geometry_matches(
    expected: Mapping, actual: Mapping, tolerance_mil: float = 0.15,
) -> bool:
    if not isinstance(expected, Mapping) or not isinstance(actual, Mapping):
        return False
    if set(expected) != {"shape", "size_mil", "hole_diameter_mil", "metallization"}:
        return False
    shape = expected["shape"]
    size = expected["size_mil"]
    plated = expected["metallization"]
    native_plated = actual.get("metallization")
    if (shape not in ("RECT", "ROUND", "OVAL") or not isinstance(size, list) or len(size) != 2
            or not all(_positive_mil(value) for value in size)
            or type(plated) is not bool or type(native_plated) is not bool):
        return False
    native_shape = actual.get("pad_shape")
    if (not isinstance(native_shape, (list, tuple)) or len(native_shape) not in (3, 4)
            or not all(_positive_mil(value) for value in native_shape[1:3])):
        return False
    native_kind, width, height = native_shape[:3]
    if len(native_shape) == 4 and (
            native_kind != "RECT" or type(native_shape[3]) not in {int, float} or native_shape[3] != 0):
        return False
    if native_kind == "ELLIPSE" and math.isclose(width, height, rel_tol=0, abs_tol=1e-6):
        native_kind = "ROUND"
    if native_kind != shape or any(abs(found - wanted) > tolerance_mil
                                   for found, wanted in zip(sorted((width, height)), sorted(size))):
        return False

    hole_diameter = expected["hole_diameter_mil"]
    native_hole = actual.get("hole")
    if hole_diameter is None:
        # Pro metallization describes the drill wall and has no effect on an undrilled Pad.
        return "hole" in actual and native_hole is None
    if (native_plated is not plated or not _positive_mil(hole_diameter)
            or not isinstance(native_hole, (list, tuple)) or not native_hole):
        return False
    if not ((len(native_hole) == 2 and native_hole[0] in ("ROUND", "CIRCLE"))
            or (len(native_hole) == 3 and native_hole[0] == "OVAL")):
        return False
    dimensions = native_hole[1:]
    return (all(_positive_mil(value) for value in dimensions)
            and abs(max(dimensions) - hole_diameter) <= tolerance_mil)
