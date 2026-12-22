"""Pure argument parsing per entity kind (runs before any COM call)."""

from __future__ import annotations

import re

from .common import num, positive, pt, text_value
from .errors import CadError

# --------------------------------------------------------------------------
ATTRIBUTE_MODES = {"normal": 0, "invisible": 1, "constant": 2, "verify": 4, "preset": 8}


def parse(kind: str, r: dict) -> dict:
    g = r.get
    if kind == "line":
        return {"start": pt(g("start"), "start"), "end": pt(g("end"), "end")}
    if kind == "circle":
        return {"center": pt(g("center"), "center"), "radius": positive(g("radius"), "radius")}
    if kind == "arc":
        return {"center": pt(g("center"), "center"), "radius": positive(g("radius"), "radius"),
                "start_angle_deg": num(g("start_angle_deg"), "start_angle_deg"), "end_angle_deg": num(g("end_angle_deg"), "end_angle_deg")}
    if kind == "polyline":
        pts = g("points")
        if not isinstance(pts, (list, tuple)) or len(pts) < 2:
            raise CadError("invalid_argument", "points needs at least 2 vertices")
        return {"points": [(x, y, 0.0) for x, y, _ in (pt(p, f"points[{i}]") for i, p in enumerate(pts))], "closed": bool(g("closed", False))}
    if kind == "rectangle":
        x1, y1, _ = pt(g("corner1"), "corner1")
        x2, y2, _ = pt(g("corner2"), "corner2")
        if x1 == x2 or y1 == y2:
            raise CadError("invalid_argument", "rectangle corners must differ in x and y")
        return {"points": [(x1, y1, 0.0), (x2, y1, 0.0), (x2, y2, 0.0), (x1, y2, 0.0)], "closed": True}
    if kind == "point":
        return {"location": pt(g("location"), "location")}
    if kind == "text":
        return {"text": text_value(g("text")), "insertion": pt(g("insertion"), "insertion"), "height": positive(g("height"), "height"),
                "rotation_deg": num(g("rotation_deg", 0.0) or 0.0, "rotation_deg")}
    if kind == "mtext":
        h = g("height")
        return {"text": text_value(g("text")), "insertion": pt(g("insertion"), "insertion"), "width": positive(g("width"), "width"),
                "height": positive(h, "height") if h is not None else None}
    if kind == "dim_aligned":
        return {"p1": pt(g("p1"), "p1"), "p2": pt(g("p2"), "p2"), "text_location": pt(g("text_location"), "text_location")}
    if kind == "dim_linear":
        return {"p1": pt(g("p1"), "p1"), "p2": pt(g("p2"), "p2"), "dim_line_location": pt(g("dim_line_location"), "dim_line_location"),
                "rotation_deg": num(g("rotation_deg", 0.0) or 0.0, "rotation_deg")}
    if kind == "dim_radial":
        return {"center": pt(g("center"), "center"), "chord_point": pt(g("chord_point"), "chord_point"),
                "leader_length": num(g("leader_length", 0.0) or 0.0, "leader_length")}
    if kind == "dim_diametric":
        return {"chord_point": pt(g("chord_point"), "chord_point"), "far_chord_point": pt(g("far_chord_point"), "far_chord_point"),
                "leader_length": num(g("leader_length", 0.0) or 0.0, "leader_length")}
    if kind == "dim_angular":
        return {"vertex": pt(g("vertex"), "vertex"), "first_point": pt(g("first_point"), "first_point"),
                "second_point": pt(g("second_point"), "second_point"), "text_location": pt(g("text_location"), "text_location")}
    if kind == "attribute":
        tag = g("tag")
        if not isinstance(tag, str) or not re.fullmatch(r"[A-Za-z0-9_\-]{1,255}", tag or ""):
            raise CadError("invalid_argument", "attribute tag must be letters/digits/_/- without spaces")
        mode = g("mode", "normal")
        if mode not in ATTRIBUTE_MODES:
            raise CadError("invalid_argument", f"attribute mode must be one of {sorted(ATTRIBUTE_MODES)}")
        default = g("default", "")
        prompt = g("prompt", tag)
        if not isinstance(default, str) or not isinstance(prompt, str):
            raise CadError("invalid_argument", "attribute prompt/default must be strings")
        return {"tag": tag.upper(), "prompt": prompt, "default": default, "insertion": pt(g("insertion"), "insertion"),
                "height": positive(g("height"), "height"), "mode": ATTRIBUTE_MODES[mode]}
    raise CadError("invalid_argument", f"unknown entity kind {kind!r}")


BLOCK_ITEM_KINDS = ("line", "circle", "arc", "polyline", "rectangle", "point", "text", "mtext", "attribute")


