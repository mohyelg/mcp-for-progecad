"""Extended pure 2D geometry engine (no COM).

Supports:
* Shape-based pairwise intersections (line, arc, circle, polyline) used as the
  automatic fallback for ``intersect_mode="geometry"`` and by trim/extend/snaps.
* Arc, circle, and polyline trim / extend / vertex-fillet / vertex-chamfer plans.
* Point-in-polygon, snap point resolution (endpoint, midpoint, center, nearest,
  intersection), and tangent point computation.
* Planar-face (closed region) detection over line/polyline networks for
  ``boundary_trace``, ``boundary_from_entities`` and ``arch_rooms_detect``.
* Curve approximations (Catmull-Rom spline, ellipse, arc bulge segments) used
  by automatic fallback routes when native COM calls are unavailable.
"""

from __future__ import annotations

import math
from typing import Any

from .errors import CadError

EPS = 1e-7
TAU = 2.0 * math.pi


def norm_angle(a: float) -> float:
    return a % TAU


def angle_on_arc(ang: float, start: float, end: float, tol: float = 1e-6) -> bool:
    """True when ``ang`` (radians) lies on the CCW arc from ``start`` to ``end``."""
    sweep = (end - start) % TAU
    if sweep < 1e-9:
        sweep = TAU
    rel = (ang - start) % TAU
    return rel <= sweep + tol or rel >= TAU - tol


def arc_param(ang: float, start: float, end: float) -> float:
    """Normalized parameter in [0, 1] along CCW arc start..end."""
    sweep = (end - start) % TAU
    if sweep < 1e-9:
        sweep = TAU
    rel = (ang - start) % TAU
    return rel / sweep


def dedup_points(pts: list[tuple[float, float]], tol: float = 1e-5) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for x, y in pts:
        if not any(math.hypot(x - ox, y - oy) <= tol for ox, oy in out):
            out.append((x, y))
    return out


# ------------------------------------------------------------------ pairwise intersections
def _line_line(s1, e1, s2, e2, ext1=False, ext2=False) -> list[tuple[float, float]]:
    dx1, dy1 = e1[0] - s1[0], e1[1] - s1[1]
    dx2, dy2 = e2[0] - s2[0], e2[1] - s2[1]
    den = dx1 * dy2 - dy1 * dx2
    if abs(den) < 1e-11:
        return []
    t = ((s2[0] - s1[0]) * dy2 - (s2[1] - s1[1]) * dx2) / den
    u = ((s2[0] - s1[0]) * dy1 - (s2[1] - s1[1]) * dx1) / den
    if (not ext1 and not (-EPS <= t <= 1.0 + EPS)) or (not ext2 and not (-EPS <= u <= 1.0 + EPS)):
        return []
    return [(s1[0] + dx1 * t, s1[1] + dy1 * t)]


def _line_circle(s, e, c, r, ext=False) -> list[tuple[float, float]]:
    dx, dy = e[0] - s[0], e[1] - s[1]
    a = dx * dx + dy * dy
    if a < 1e-12:
        return []
    fx, fy = s[0] - c[0], s[1] - c[1]
    b = 2.0 * (fx * dx + fy * dy)
    cc = fx * fx + fy * fy - r * r
    disc = b * b - 4.0 * a * cc
    if disc < -1e-9:
        return []
    disc = max(0.0, disc)
    sq = math.sqrt(disc)
    out = []
    for sign in (-1.0, 1.0):
        t = (-b + sign * sq) / (2.0 * a)
        if ext or (-EPS <= t <= 1.0 + EPS):
            out.append((s[0] + dx * t, s[1] + dy * t))
    return dedup_points(out)


def _circle_circle(c1, r1, c2, r2) -> list[tuple[float, float]]:
    dx, dy = c2[0] - c1[0], c2[1] - c1[1]
    d = math.hypot(dx, dy)
    if d < 1e-9 or d > r1 + r2 + EPS or d < abs(r1 - r2) - EPS:
        return []
    a = (r1 * r1 - r2 * r2 + d * d) / (2.0 * d)
    h2 = max(0.0, r1 * r1 - a * a)
    h = math.sqrt(h2)
    xm = c1[0] + a * dx / d
    ym = c1[1] + a * dy / d
    rx, ry = -dy * (h / d), dx * (h / d)
    return dedup_points([(xm + rx, ym + ry), (xm - rx, ym - ry)])


def shape_segments(sh: dict) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    """Return straight segments of a line or polyline shape."""
    kind = sh.get("kind")
    if kind == "line":
        return [(tuple(sh["start"][:2]), tuple(sh["end"][:2]))]
    if kind == "polyline":
        verts = [tuple(v[:2]) for v in sh.get("vertices", [])]
        if len(verts) < 2:
            return []
        segs = [(verts[i], verts[i + 1]) for i in range(len(verts) - 1)]
        if sh.get("closed") and len(verts) >= 3:
            segs.append((verts[-1], verts[0]))
        return segs
    return []


def intersect_shapes(a: dict, b: dict, extend_a: bool = False, extend_b: bool = False) -> list[tuple[float, float]]:
    """Compute 2D intersections between two adapter shapes (line/arc/circle/polyline)."""
    ka, kb = a.get("kind"), b.get("kind")
    if not ka or not kb:
        return []
    if ka == "polyline":
        segs = shape_segments(a)
        pts: list[tuple[float, float]] = []
        for idx, (s, e) in enumerate(segs):
            ext = extend_a and (idx == 0 or idx == len(segs) - 1)
            pts.extend(intersect_shapes({"kind": "line", "start": s, "end": e}, b, ext, extend_b))
        return dedup_points(pts)
    if kb == "polyline":
        segs = shape_segments(b)
        pts = []
        for idx, (s, e) in enumerate(segs):
            ext = extend_b and (idx == 0 or idx == len(segs) - 1)
            pts.extend(intersect_shapes(a, {"kind": "line", "start": s, "end": e}, extend_a, ext))
        return dedup_points(pts)
    if ka == "line" and kb == "line":
        return _line_line(a["start"], a["end"], b["start"], b["end"], extend_a, extend_b)
    if ka == "line" and kb in ("circle", "arc"):
        raw = _line_circle(a["start"], a["end"], b["center"], b["radius"], extend_a)
        if kb == "arc" and not extend_b:
            raw = [p for p in raw if angle_on_arc(math.atan2(p[1] - b["center"][1], p[0] - b["center"][0]), b["start_angle"], b["end_angle"])]
        return raw
    if ka in ("circle", "arc") and kb == "line":
        return intersect_shapes(b, a, extend_b, extend_a)
    if ka in ("circle", "arc") and kb in ("circle", "arc"):
        raw = _circle_circle(a["center"], a["radius"], b["center"], b["radius"])
        if ka == "arc" and not extend_a:
            raw = [p for p in raw if angle_on_arc(math.atan2(p[1] - a["center"][1], p[0] - a["center"][0]), a["start_angle"], a["end_angle"])]
        if kb == "arc" and not extend_b:
            raw = [p for p in raw if angle_on_arc(math.atan2(p[1] - b["center"][1], p[0] - b["center"][0]), b["start_angle"], b["end_angle"])]
        return raw
    return []


# ------------------------------------------------------------------ arc / circle / polyline trim & extend
def trim_arc_plan(center, radius: float, start_rad: float, end_rad: float, cut_pts: list[tuple[float, float]], pick) -> dict:
    """Compute trim action for an ARC: modify start/end angle, or split into two arcs."""
    sweep = (end_rad - start_rad) % TAU
    if sweep < 1e-9:
        sweep = TAU
    cuts = []
    for p in cut_pts:
        ang = math.atan2(p[1] - center[1], p[0] - center[0])
        if angle_on_arc(ang, start_rad, end_rad, tol=1e-4):
            t = arc_param(ang, start_rad, end_rad)
            if 1e-5 < t < 1.0 - 1e-5:
                cuts.append(t)
    cuts = sorted(set(round(c, 9) for c in cuts))
    if not cuts:
        raise CadError("invalid_argument", "cutting edges do not cross the arc between its endpoints")
    pang = math.atan2(pick[1] - center[1], pick[0] - center[0])
    tp = arc_param(pang, start_rad, end_rad)
    if tp > 1.0:
        tp = 0.0 if abs(tp - TAU / sweep) < abs(tp - 1.0) else 1.0
    lo = max([c for c in cuts if c <= tp], default=0.0)
    hi = min([c for c in cuts if c > tp], default=1.0)
    if lo == 0.0 and hi == 1.0:
        raise CadError("invalid_argument", "pick point is not between cutting edges")
    if lo == 0.0:
        return {"action": "start", "start_angle_deg": math.degrees(norm_angle(start_rad + hi * sweep))}
    if hi == 1.0:
        return {"action": "end", "end_angle_deg": math.degrees(norm_angle(start_rad + lo * sweep))}
    return {
        "action": "split",
        "end_angle_deg": math.degrees(norm_angle(start_rad + lo * sweep)),
        "second_start_deg": math.degrees(norm_angle(start_rad + hi * sweep)),
        "second_end_deg": math.degrees(norm_angle(end_rad)),
    }


def trim_circle_plan(center, radius: float, cut_pts: list[tuple[float, float]], pick) -> dict:
    """Trim a CIRCLE between two cutting points, producing the remaining ARC."""
    angs = sorted(set(round(norm_angle(math.atan2(p[1] - center[1], p[0] - center[0])), 9) for p in cut_pts))
    if len(angs) < 2:
        raise CadError("invalid_argument", "trimming a circle requires at least 2 cutting intersections")
    pang = norm_angle(math.atan2(pick[1] - center[1], pick[0] - center[0]))
    # find the cyclic interval [angs[i], angs[(i+1)%n]] containing pang; remove it, keep the complement
    n = len(angs)
    rem_idx = n - 1
    for i in range(n):
        a0, a1 = angs[i], angs[(i + 1) % n]
        if a0 < a1:
            if a0 <= pang <= a1:
                rem_idx = i
                break
        else:
            if pang >= a0 or pang <= a1:
                rem_idx = i
                break
    # remove [angs[rem_idx], angs[(rem_idx+1)%n]] -> keep from next to rem_idx
    keep_start = angs[(rem_idx + 1) % n]
    keep_end = angs[rem_idx]
    return {
        "action": "circle_to_arc",
        "center": [center[0], center[1], 0.0],
        "radius": radius,
        "start_angle_deg": math.degrees(keep_start),
        "end_angle_deg": math.degrees(keep_end),
    }


def extend_arc_plan(center, radius: float, start_rad: float, end_rad: float, hits: list[tuple[float, float]], which: str) -> dict:
    """Extend an ARC's start or end angle along its circle to the nearest boundary hit."""
    sweep = (end_rad - start_rad) % TAU
    cands: list[tuple[float, float]] = []
    for p in hits:
        ang = norm_angle(math.atan2(p[1] - center[1], p[0] - center[0]))
        if angle_on_arc(ang, start_rad, end_rad, tol=1e-4):
            continue
        if which == "end":
            delta = (ang - end_rad) % TAU
            if delta > 1e-5:
                cands.append((delta, ang))
        else:
            delta = (start_rad - ang) % TAU
            if delta > 1e-5:
                cands.append((delta, ang))
    if not cands:
        raise CadError("invalid_argument", f"no boundary hit beyond the {which} of the arc")
    _, best = min(cands, key=lambda x: x[0])
    key = "end_angle_deg" if which == "end" else "start_angle_deg"
    return {key: math.degrees(best), "new_point": [center[0] + radius * math.cos(best), center[1] + radius * math.sin(best), 0.0]}


def _poly_arclen(verts: list[tuple[float, float]], closed: bool) -> tuple[list[tuple[tuple[float, float], tuple[float, float]]], list[float], float]:
    segs = [(verts[i], verts[i + 1]) for i in range(len(verts) - 1)]
    if closed and len(verts) >= 3:
        segs.append((verts[-1], verts[0]))
    cum = [0.0]
    for a, b in segs:
        cum.append(cum[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
    return segs, cum, cum[-1]


def _project_on_polyline(verts: list[tuple[float, float]], closed: bool, p: tuple[float, float]) -> tuple[float, float]:
    """Return (path_s, min_distance) of point ``p`` projected onto polyline segments."""
    segs, cum, _ = _poly_arclen(verts, closed)
    best_s, best_d = 0.0, float("inf")
    for idx, (a, b) in enumerate(segs):
        dx, dy = b[0] - a[0], b[1] - a[1]
        l2 = dx * dx + dy * dy
        if l2 < 1e-12:
            t = 0.0
        else:
            t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / l2))
        qx, qy = a[0] + dx * t, a[1] + dy * t
        d = math.hypot(p[0] - qx, p[1] - qy)
        if d < best_d:
            best_d = d
            best_s = cum[idx] + t * math.sqrt(l2)
    return best_s, best_d


def _slice_polyline(verts: list[tuple[float, float]], closed: bool, s0: float, s1: float) -> list[tuple[float, float]]:
    """Extract sub-polyline vertices between path lengths s0 and s1 (0 <= s0 < s1 <= L)."""
    segs, cum, total = _poly_arclen(verts, closed)
    if s1 - s0 <= 1e-6 or total <= 1e-6:
        return []

    def pt_at(s: float) -> tuple[float, float]:
        s = max(0.0, min(total, s))
        for idx, (a, b) in enumerate(segs):
            if s <= cum[idx + 1] + 1e-9 or idx == len(segs) - 1:
                seg_l = cum[idx + 1] - cum[idx]
                t = 0.0 if seg_l < 1e-12 else max(0.0, min(1.0, (s - cum[idx]) / seg_l))
                return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
        return segs[-1][1]

    out = [pt_at(s0)]
    for idx in range(len(segs)):
        sv = cum[idx + 1]
        if s0 + 1e-6 < sv < s1 - 1e-6:
            out.append(segs[idx][1])
    out.append(pt_at(s1))
    return out


def trim_polyline_plan(verts: list[tuple[float, float]], closed: bool, cut_pts: list[tuple[float, float]], pick: tuple[float, float]) -> dict:
    """Trim an LWPOLYLINE in path-parameter space into 1 or 2 polylines."""
    _, _, total = _poly_arclen(verts, closed)
    if total < 1e-6:
        raise CadError("invalid_argument", "zero-length polyline")
    cuts = []
    for p in cut_pts:
        s, d = _project_on_polyline(verts, closed, p)
        if d <= 1e-3:
            if closed or (1e-5 < s < total - 1e-5):
                cuts.append(s)
    cuts = sorted(set(round(c, 6) for c in cuts))
    if (not closed and not cuts) or (closed and len(cuts) < 2):
        raise CadError("invalid_argument", "cutting edges do not cross the polyline appropriately")
    sp, _ = _project_on_polyline(verts, closed, pick)
    if closed:
        n = len(cuts)
        rem_idx = n - 1
        for i in range(n):
            c0, c1 = cuts[i], cuts[(i + 1) % n]
            if c0 < c1:
                if c0 <= sp <= c1:
                    rem_idx = i
                    break
            else:
                if sp >= c0 or sp <= c1:
                    rem_idx = i
                    break
        c_end = cuts[(rem_idx + 1) % n]
        c_start = cuts[rem_idx]
        if c_end < c_start:
            kept = _slice_polyline(verts, True, c_end, c_start)
        else:
            p1 = _slice_polyline(verts, True, c_end, total)
            p2 = _slice_polyline(verts, True, 0.0, c_start)
            kept = p1 + p2[1:] if p1 and p2 else (p1 or p2)
        return {"action": "open", "vertices": kept, "closed": False}

    lo = max([c for c in cuts if c <= sp], default=0.0)
    hi = min([c for c in cuts if c > sp], default=total)
    if lo == 0.0 and hi == total:
        raise CadError("invalid_argument", "pick point is not between cutting edges")
    if lo == 0.0:
        return {"action": "start", "vertices": _slice_polyline(verts, False, hi, total), "closed": False}
    if hi == total:
        return {"action": "end", "vertices": _slice_polyline(verts, False, 0.0, lo), "closed": False}
    return {
        "action": "split",
        "vertices": _slice_polyline(verts, False, 0.0, lo),
        "second_vertices": _slice_polyline(verts, False, hi, total),
        "closed": False,
    }


def fillet_polyline_plan(verts: list[tuple[float, float]], closed: bool, radius: float, vertex_index: int | None = None) -> dict:
    """Compute new vertices and bulges for filleting one or all interior vertices of a polyline."""
    n = len(verts)
    if n < 3:
        raise CadError("invalid_argument", "polyline fillet needs at least 3 vertices")
    indices = list(range(n)) if closed else list(range(1, n - 1))
    if vertex_index is not None:
        if vertex_index not in indices:
            raise CadError("invalid_argument", f"vertex_index {vertex_index} is not a filletable corner")
        indices = [vertex_index]

    new_verts: list[tuple[float, float]] = []
    bulges: dict[int, float] = {}
    applied = 0
    for i in range(n):
        if i not in indices or radius == 0:
            new_verts.append(verts[i])
            continue
        prev_v = verts[(i - 1) % n]
        curr_v = verts[i]
        next_v = verts[(i + 1) % n]
        v1 = (prev_v[0] - curr_v[0], prev_v[1] - curr_v[1])
        v2 = (next_v[0] - curr_v[0], next_v[1] - curr_v[1])
        l1, l2 = math.hypot(*v1), math.hypot(*v2)
        if l1 < EPS or l2 < EPS:
            new_verts.append(curr_v)
            continue
        u1, u2 = (v1[0] / l1, v1[1] / l1), (v2[0] / l2, v2[1] / l2)
        dot = max(-1.0, min(1.0, u1[0] * u2[0] + u1[1] * u2[1]))
        theta = math.acos(dot)
        if theta < 1e-4 or abs(theta - math.pi) < 1e-4:
            new_verts.append(curr_v)
            continue
        dist = radius / math.tan(theta / 2.0)
        if dist > min(l1, l2) * 0.499:
            if vertex_index is not None:
                raise CadError("invalid_argument", f"radius {radius} too large for vertex {i}")
            new_verts.append(curr_v)
            continue
        t1 = (curr_v[0] + u1[0] * dist, curr_v[1] + u1[1] * dist)
        t2 = (curr_v[0] + u2[0] * dist, curr_v[1] + u2[1] * dist)
        # signed turn from incoming (curr-prev = -u1) to outgoing (u2)
        inc = (-u1[0], -u1[1])
        cross = inc[0] * u2[1] - inc[1] * u2[0]
        sweep = math.pi - theta
        bulge = math.tan(sweep / 4.0) * (1.0 if cross > 0 else -1.0)
        bulges[len(new_verts)] = bulge
        new_verts.append(t1)
        new_verts.append(t2)
        applied += 1
    if applied == 0 and radius > 0:
        raise CadError("invalid_argument", "no polyline vertex could be filleted with that radius")
    return {"vertices": new_verts, "bulges": bulges, "closed": closed, "filleted_corners": applied}


def chamfer_polyline_plan(verts: list[tuple[float, float]], closed: bool, d1: float, d2: float, vertex_index: int | None = None) -> dict:
    """Compute new vertices for chamfering one or all interior vertices of a polyline."""
    n = len(verts)
    if n < 3:
        raise CadError("invalid_argument", "polyline chamfer needs at least 3 vertices")
    indices = list(range(n)) if closed else list(range(1, n - 1))
    if vertex_index is not None:
        if vertex_index not in indices:
            raise CadError("invalid_argument", f"vertex_index {vertex_index} is not a chamferable corner")
        indices = [vertex_index]
    new_verts: list[tuple[float, float]] = []
    applied = 0
    for i in range(n):
        if i not in indices:
            new_verts.append(verts[i])
            continue
        prev_v, curr_v, next_v = verts[(i - 1) % n], verts[i], verts[(i + 1) % n]
        v1 = (prev_v[0] - curr_v[0], prev_v[1] - curr_v[1])
        v2 = (next_v[0] - curr_v[0], next_v[1] - curr_v[1])
        l1, l2 = math.hypot(*v1), math.hypot(*v2)
        if l1 < d1 + EPS or l2 < d2 + EPS:
            if vertex_index is not None:
                raise CadError("invalid_argument", f"chamfer distances too large for vertex {i}")
            new_verts.append(curr_v)
            continue
        t1 = (curr_v[0] + v1[0] / l1 * d1, curr_v[1] + v1[1] / l1 * d1)
        t2 = (curr_v[0] + v2[0] / l2 * d2, curr_v[1] + v2[1] / l2 * d2)
        new_verts.append(t1)
        new_verts.append(t2)
        applied += 1
    if applied == 0:
        raise CadError("invalid_argument", "no polyline vertex could be chamfered with those distances")
    return {"vertices": new_verts, "closed": closed, "chamfered_corners": applied}


# ------------------------------------------------------------------ polygon, snaps & tangents
def point_in_polygon(pt: tuple[float, float], poly: list[tuple[float, float]]) -> bool:
    """Ray-casting point-in-polygon test (inclusive of boundary)."""
    x, y = pt
    n = len(poly)
    if n < 3:
        return False
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        # boundary check
        if abs((yj - yi) * (x - xi) - (xj - xi) * (y - yi)) <= 1e-6 * max(1.0, math.hypot(xj - xi, yj - yi)):
            if min(xi, xj) - 1e-6 <= x <= max(xi, xj) + 1e-6 and min(yi, yj) - 1e-6 <= y <= max(yi, yj) + 1e-6:
                return True
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / (yj - yi + 1e-30) + xi):
            inside = not inside
        j = i
    return inside


def polygon_area(poly: list[tuple[float, float]]) -> float:
    n = len(poly)
    if n < 3:
        return 0.0
    s = 0.0
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        s += x1 * y2 - x2 * y1
    return 0.5 * s


def polygon_centroid(poly: list[tuple[float, float]]) -> tuple[float, float]:
    n = len(poly)
    a = polygon_area(poly)
    if abs(a) < 1e-9:
        return (sum(p[0] for p in poly) / max(1, n), sum(p[1] for p in poly) / max(1, n))
    cx = cy = 0.0
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        f = x1 * y2 - x2 * y1
        cx += (x1 + x2) * f
        cy += (y1 + y2) * f
    return (cx / (6.0 * a), cy / (6.0 * a))


def snap_candidates(shapes: list[dict], mode: str, near: tuple[float, float] | None = None) -> list[tuple[float, float]]:
    """Compute OSNAP candidate points from shapes: endpoint, midpoint, center, nearest, intersection, quadrant."""
    mode = mode.lower()
    pts: list[tuple[float, float]] = []
    if mode == "intersection":
        for i in range(len(shapes)):
            for j in range(i + 1, len(shapes)):
                pts.extend(intersect_shapes(shapes[i], shapes[j]))
        return dedup_points(pts)
    for sh in shapes:
        k = sh.get("kind")
        if mode == "endpoint":
            if k == "line":
                pts.extend([tuple(sh["start"][:2]), tuple(sh["end"][:2])])
            elif k == "arc":
                c, r = sh["center"], sh["radius"]
                pts.append((c[0] + r * math.cos(sh["start_angle"]), c[1] + r * math.sin(sh["start_angle"])))
                pts.append((c[0] + r * math.cos(sh["end_angle"]), c[1] + r * math.sin(sh["end_angle"])))
            elif k == "polyline":
                pts.extend(tuple(v[:2]) for v in sh.get("vertices", []))
        elif mode == "midpoint":
            if k in ("line", "polyline"):
                for a, b in shape_segments(sh):
                    pts.append(((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0))
            elif k == "arc":
                c, r = sh["center"], sh["radius"]
                sweep = (sh["end_angle"] - sh["start_angle"]) % TAU
                mid = sh["start_angle"] + sweep / 2.0
                pts.append((c[0] + r * math.cos(mid), c[1] + r * math.sin(mid)))
        elif mode in ("center", "centre"):
            if k in ("circle", "arc"):
                pts.append(tuple(sh["center"][:2]))
            elif k == "polyline" and sh.get("closed"):
                pts.append(polygon_centroid([tuple(v[:2]) for v in sh["vertices"]]))
        elif mode == "quadrant":
            if k in ("circle", "arc"):
                c, r = sh["center"], sh["radius"]
                for ang in (0.0, math.pi / 2, math.pi, 3 * math.pi / 2):
                    if k == "circle" or angle_on_arc(ang, sh["start_angle"], sh["end_angle"]):
                        pts.append((c[0] + r * math.cos(ang), c[1] + r * math.sin(ang)))
        elif mode == "nearest" and near is not None:
            if k in ("line", "polyline"):
                for a, b in shape_segments(sh):
                    dx, dy = b[0] - a[0], b[1] - a[1]
                    l2 = dx * dx + dy * dy
                    t = 0.0 if l2 < 1e-12 else max(0.0, min(1.0, ((near[0] - a[0]) * dx + (near[1] - a[1]) * dy) / l2))
                    pts.append((a[0] + dx * t, a[1] + dy * t))
            elif k in ("circle", "arc"):
                c, r = sh["center"], sh["radius"]
                ang = math.atan2(near[1] - c[1], near[0] - c[0])
                if k == "circle" or angle_on_arc(ang, sh["start_angle"], sh["end_angle"]):
                    pts.append((c[0] + r * math.cos(ang), c[1] + r * math.sin(ang)))
    return dedup_points(pts)


def tangent_points_from_point(center: tuple[float, float], radius: float, external: tuple[float, float]) -> list[tuple[float, float]]:
    """Tangent points on circle(center, radius) from an external point."""
    dx, dy = external[0] - center[0], external[1] - center[1]
    d = math.hypot(dx, dy)
    if d < radius - EPS:
        raise CadError("invalid_argument", "point is inside the circle; no tangent exists")
    base = math.atan2(dy, dx)
    if d <= radius + EPS:
        return [(center[0] + radius * math.cos(base), center[1] + radius * math.sin(base))]
    alpha = math.acos(max(-1.0, min(1.0, radius / d)))
    return [
        (center[0] + radius * math.cos(base + alpha), center[1] + radius * math.sin(base + alpha)),
        (center[0] + radius * math.cos(base - alpha), center[1] + radius * math.sin(base - alpha)),
    ]


# ------------------------------------------------------------------ planar face detection
def find_planar_faces(segments: list[tuple[tuple[float, float], tuple[float, float]]], snap_tol: float = 1e-3) -> list[list[tuple[float, float]]]:
    """Split line segments at all pairwise intersections and extract minimal bounded faces (CCW)."""
    if not segments:
        return []
    # 1. split each segment at all intersections with other segments
    splits: list[list[float]] = [[0.0, 1.0] for _ in segments]
    for i in range(len(segments)):
        a1, b1 = segments[i]
        d1x, d1y = b1[0] - a1[0], b1[1] - a1[1]
        l1_sq = d1x * d1x + d1y * d1y
        if l1_sq < 1e-10:
            continue
        for j in range(i + 1, len(segments)):
            a2, b2 = segments[j]
            for ix, iy in _line_line(a1, b1, a2, b2, False, False):
                t1 = ((ix - a1[0]) * d1x + (iy - a1[1]) * d1y) / l1_sq
                d2x, d2y = b2[0] - a2[0], b2[1] - a2[1]
                l2_sq = d2x * d2x + d2y * d2y
                if l2_sq < 1e-10:
                    continue
                t2 = ((ix - a2[0]) * d2x + (iy - a2[1]) * d2y) / l2_sq
                if 1e-5 < t1 < 1.0 - 1e-5:
                    splits[i].append(t1)
                if 1e-5 < t2 < 1.0 - 1e-5:
                    splits[j].append(t2)

    # 2. snap vertices into graph nodes
    nodes: list[tuple[float, float]] = []

    def get_node(p: tuple[float, float]) -> int:
        for idx, np in enumerate(nodes):
            if math.hypot(p[0] - np[0], p[1] - np[1]) <= snap_tol:
                return idx
        nodes.append(p)
        return len(nodes) - 1

    adj: dict[int, set[int]] = {}
    for idx, (a, b) in enumerate(segments):
        ts = sorted(splits[idx])
        clean_ts = [ts[0]]
        for t in ts[1:]:
            if t - clean_ts[-1] > 1e-5:
                clean_ts.append(t)
        for k in range(len(clean_ts) - 1):
            t0, t1 = clean_ts[k], clean_ts[k + 1]
            p0 = (a[0] + (b[0] - a[0]) * t0, a[1] + (b[1] - a[1]) * t0)
            p1 = (a[0] + (b[0] - a[0]) * t1, a[1] + (b[1] - a[1]) * t1)
            u, v = get_node(p0), get_node(p1)
            if u != v:
                adj.setdefault(u, set()).add(v)
                adj.setdefault(v, set()).add(u)

    # 3. sort outgoing half-edges CCW by angle
    ordered: dict[int, list[int]] = {}
    for u, nbrs in adj.items():
        ux, uy = nodes[u]
        ordered[u] = sorted(nbrs, key=lambda v: math.atan2(nodes[v][1] - uy, nodes[v][0] - ux))

    # 4. trace minimal cycles (turning sharpest right = next CCW interior face)
    visited: set[tuple[int, int]] = set()
    faces: list[list[tuple[float, float]]] = []
    for u, nbrs in ordered.items():
        for v in nbrs:
            if (u, v) in visited:
                continue
            cycle: list[int] = []
            cur_u, cur_v = u, v
            ok = True
            for _ in range(len(nodes) * 4 + 10):
                if (cur_u, cur_v) in visited:
                    ok = (cur_u == u and cur_v == v)
                    break
                visited.add((cur_u, cur_v))
                cycle.append(cur_u)
                out_list = ordered[cur_v]
                if len(out_list) < 2:
                    ok = False
                    break
                idx = out_list.index(cur_u)
                nxt = out_list[(idx - 1) % len(out_list)]
                cur_u, cur_v = cur_v, nxt
                if cur_u == u and cur_v == v:
                    break
            else:
                ok = False
            if ok and len(cycle) >= 3 and len(set(cycle)) == len(cycle):
                poly = [nodes[i] for i in cycle]
                if polygon_area(poly) > 1e-4:
                    faces.append(poly)
    return faces


# ------------------------------------------------------------------ curve approximations (for fallback routes)
def catmull_rom_points(pts: list[tuple[float, float, float]], samples_per_seg: int = 8) -> list[tuple[float, float, float]]:
    """Smooth polyline approximation through fit points."""
    if len(pts) <= 2:
        return list(pts)
    ext = [pts[0]] + list(pts) + [pts[-1]]
    out: list[tuple[float, float, float]] = []
    for i in range(1, len(ext) - 2):
        p0, p1, p2, p3 = ext[i - 1], ext[i], ext[i + 1], ext[i + 2]
        for s in range(samples_per_seg):
            t = s / samples_per_seg
            t2, t3 = t * t, t * t * t
            x = 0.5 * ((2 * p1[0]) + (-p0[0] + p2[0]) * t + (2 * p0[0] - 5 * p1[0] + 4 * p2[0] - p3[0]) * t2
                       + (-p0[0] + 3 * p1[0] - 3 * p2[0] + p3[0]) * t3)
            y = 0.5 * ((2 * p1[1]) + (-p0[1] + p2[1]) * t + (2 * p0[1] - 5 * p1[1] + 4 * p2[1] - p3[1]) * t2
                       + (-p0[1] + 3 * p1[1] - 3 * p2[1] + p3[1]) * t3)
            out.append((x, y, 0.0))
    out.append((pts[-1][0], pts[-1][1], 0.0))
    return out


def ellipse_points(center: tuple[float, float, float], major_axis: tuple[float, float, float],
                   radius_ratio: float, segments: int = 48) -> list[tuple[float, float, float]]:
    """Closed polyline approximation of an ellipse."""
    a = math.hypot(major_axis[0], major_axis[1])
    b = a * radius_ratio
    rot = math.atan2(major_axis[1], major_axis[0])
    cr, sr = math.cos(rot), math.sin(rot)
    out = []
    for i in range(segments):
        t = TAU * i / segments
        lx, ly = a * math.cos(t), b * math.sin(t)
        out.append((center[0] + lx * cr - ly * sr, center[1] + lx * sr + ly * cr, center[2]))
    return out


def expand_bulges_to_points(verts: list[tuple[float, float]], bulges: dict[int, float], closed: bool = False,
                            arc_steps: int = 8) -> list[tuple[float, float, float]]:
    """Replace bulged polyline segments with straight arc-approximation segments."""
    n = len(verts)
    out: list[tuple[float, float, float]] = []
    count = n if closed else n - 1
    for i in range(count):
        p1 = verts[i]
        p2 = verts[(i + 1) % n]
        out.append((p1[0], p1[1], 0.0))
        b = bulges.get(i, 0.0)
        if abs(b) > 1e-6:
            dx, dy = p2[0] - p1[0], p2[1] - p1[1]
            chord = math.hypot(dx, dy)
            if chord > 1e-9:
                theta = 4.0 * math.atan(b)
                r = abs(chord / (2.0 * math.sin(theta / 2.0)))
                mx, my = (p1[0] + p2[0]) / 2.0, (p1[1] + p2[1]) / 2.0
                # perpendicular offset to center
                h = r * math.cos(theta / 2.0) * (1.0 if b > 0 else -1.0)
                nx, ny = -dy / chord, dx / chord
                cx, cy = mx + nx * h, my + ny * h
                a1 = math.atan2(p1[1] - cy, p1[0] - cx)
                for k in range(1, arc_steps):
                    ang = a1 + theta * (k / arc_steps)
                    out.append((cx + r * math.cos(ang), cy + r * math.sin(ang), 0.0))
    if not closed and n:
        out.append((verts[-1][0], verts[-1][1], 0.0))
    return out
