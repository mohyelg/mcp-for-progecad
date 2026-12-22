"""Pure 2D geometry for TRIM / EXTEND / FILLET / CHAMFER on LINE entities.

progeCAD's ActiveX API has no Trim/Extend/Fillet/Chamfer methods (none
on Entity, Line, Arc, LWPolyline). Typing the commands
would depend on localized prompts and interactive picks, so the server
computes the result here and edits native entities (endpoint changes, new
Arc/Line). Only LINE targets are supported; anything else is refused.
"""

from __future__ import annotations

import math

from .errors import CadError

EPS = 1e-9

Vec = tuple[float, float]


def sub(a, b) -> Vec:
    return a[0] - b[0], a[1] - b[1]


def add(a, b) -> Vec:
    return a[0] + b[0], a[1] + b[1]


def mul(a, k) -> Vec:
    return a[0] * k, a[1] * k


def dot(a, b) -> float:
    return a[0] * b[0] + a[1] * b[1]


def cross(a, b) -> float:
    return a[0] * b[1] - a[1] * b[0]


def length(a) -> float:
    return math.hypot(a[0], a[1])


def unit(a) -> Vec:
    n = length(a)
    if n < EPS:
        raise CadError("invalid_argument", "zero-length line")
    return a[0] / n, a[1] / n


def param_on(s, e, p) -> float:
    d = sub(e, s)
    return dot(sub(p, s), d) / dot(d, d)


def at(s, e, t) -> list[float]:
    return [s[0] + (e[0] - s[0]) * t, s[1] + (e[1] - s[1]) * t, 0.0]


def line_line(s1, e1, s2, e2) -> tuple[float, float] | None:
    """Intersection of two infinite lines, or None when parallel."""
    d1, d2 = sub(e1, s1), sub(e2, s2)
    den = cross(d1, d2)
    if abs(den) < EPS * max(1.0, length(d1) * length(d2)):
        return None
    t = cross(sub(s2, s1), d2) / den
    return s1[0] + d1[0] * t, s1[1] + d1[1] * t


def trim_plan(s, e, cut_params: list[float], pick) -> dict:
    """Which part of segment s-e to remove given cut parameters and a pick point.

    Returns {"action": "start"|"end"|"split", ...} with new points.
    """
    cuts = sorted(t for t in cut_params if EPS < t < 1 - EPS)
    if not cuts:
        raise CadError("invalid_argument", "the cutting edges do not cross the line between its endpoints")
    tp = min(max(param_on(s, e, pick), 0.0), 1.0)
    lo = max([t for t in cuts if t <= tp], default=0.0)
    hi = min([t for t in cuts if t > tp], default=1.0)
    if lo == 0.0 and hi == 1.0:
        raise CadError("invalid_argument", "pick point is not between cutting edges")
    if lo == 0.0:
        return {"action": "start", "start": at(s, e, hi)}
    if hi == 1.0:
        return {"action": "end", "end": at(s, e, lo)}
    return {"action": "split", "end": at(s, e, lo), "second_start": at(s, e, hi)}


def extend_plan(s, e, hits: list, which: str) -> list[float]:
    """New endpoint for EXTEND: nearest hit beyond the chosen end."""
    if which == "end":
        cands = [param_on(s, e, h) for h in hits]
        cands = [t for t in cands if t > 1 + EPS]
        if not cands:
            raise CadError("invalid_argument", "no boundary beyond the end of the line")
        return at(s, e, min(cands))
    cands = [param_on(s, e, h) for h in hits]
    cands = [t for t in cands if t < -EPS]
    if not cands:
        raise CadError("invalid_argument", "no boundary beyond the start of the line")
    return at(s, e, max(cands))


def _kept_sides(l1, l2, x, pick1=None, pick2=None):
    """For each line, the direction from the corner X toward the part to keep."""
    out = []
    for (s, e), pick in ((l1, pick1), (l2, pick2)):
        if pick is not None:
            ref = pick
        else:
            ref = s if length(sub(s, x)) > length(sub(e, x)) else e
        d = sub(ref, x)
        if length(d) < EPS:
            raise CadError("invalid_argument", "cannot tell which side of the corner to keep")
        # snap to the line direction
        u = unit(sub(e, s))
        out.append(u if dot(u, d) > 0 else mul(u, -1))
    return out


def _near_end(s, e, x) -> str:
    return "start" if length(sub(s, x)) <= length(sub(e, x)) else "end"


def fillet_plan(l1, l2, radius: float, pick1=None, pick2=None) -> dict:
    x = line_line(l1[0], l1[1], l2[0], l2[1])
    if x is None:
        raise CadError("invalid_argument", "lines are parallel; fillet needs intersecting lines")
    u1, u2 = _kept_sides(l1, l2, x, pick1, pick2)
    ends = (_near_end(*l1, x), _near_end(*l2, x))
    if radius == 0:
        return {"corner": [x[0], x[1], 0.0], "line1": {ends[0]: [x[0], x[1], 0.0]}, "line2": {ends[1]: [x[0], x[1], 0.0]}, "arc": None}
    theta = math.acos(max(-1.0, min(1.0, dot(u1, u2))))
    if theta < 1e-6 or abs(theta - math.pi) < 1e-6:
        raise CadError("invalid_argument", "lines are collinear")
    d = radius / math.tan(theta / 2)
    for (s, e), u in ((l1, u1), (l2, u2)):
        far = max(length(sub(s, x)), length(sub(e, x)))
        if d > far + EPS:
            raise CadError("invalid_argument", f"radius {radius} too large for these lines (needs {d:.4f} along each)")
    t1, t2 = add(x, mul(u1, d)), add(x, mul(u2, d))
    bis = unit(add(u1, u2))
    c = add(x, mul(bis, radius / math.sin(theta / 2)))
    a1 = math.atan2(t1[1] - c[1], t1[0] - c[0])
    a2 = math.atan2(t2[1] - c[1], t2[0] - c[0])
    sweep = (a2 - a1) % (2 * math.pi)
    if sweep > math.pi:  # draw the short way, counter-clockwise
        a1, a2 = a2, a1
    return {
        "corner": [x[0], x[1], 0.0],
        "line1": {ends[0]: [t1[0], t1[1], 0.0]},
        "line2": {ends[1]: [t2[0], t2[1], 0.0]},
        "arc": {"center": [c[0], c[1], 0.0], "radius": radius,
                "start_angle_deg": math.degrees(a1) % 360, "end_angle_deg": math.degrees(a2) % 360},
    }


def chamfer_plan(l1, l2, d1: float, d2: float, pick1=None, pick2=None) -> dict:
    x = line_line(l1[0], l1[1], l2[0], l2[1])
    if x is None:
        raise CadError("invalid_argument", "lines are parallel; chamfer needs intersecting lines")
    u1, u2 = _kept_sides(l1, l2, x, pick1, pick2)
    ends = (_near_end(*l1, x), _near_end(*l2, x))
    p1, p2 = add(x, mul(u1, d1)), add(x, mul(u2, d2))
    return {"line1": {ends[0]: [p1[0], p1[1], 0.0]}, "line2": {ends[1]: [p2[0], p2[1], 0.0]},
            "bevel": {"start": [p1[0], p1[1], 0.0], "end": [p2[0], p2[1], 0.0]}}
