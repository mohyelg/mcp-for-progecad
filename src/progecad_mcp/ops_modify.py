"""Entity query, properties and modify operations.

ActiveX members used (Entity object): Move(Point, Point),
Copy() As Object, Rotate(Point, Angle), ScaleEntity(Point, Factor),
Mirror(Point, Point, MakeCopy) As Object, Delete(), IntersectWith(Object,
IntersectOptions) As Points, GetBoundingBox(ByRef Point, ByRef Point),
ArrayRectangular/ArrayPolar As SelectionSet, Offset(Distance) As
SelectionSet (Line, Arc, Circle, LWPolyline, Polyline, Spline, Ellipse).

There is no Trim/Extend/Fillet/Chamfer member anywhere in the object model,
so those are computed in ``geometry.py`` and applied as native edits to
LINE entities (endpoint changes plus a new ARC/LINE). Other entity types are
refused with ``unsupported`` rather than approximated.
"""

from __future__ import annotations

import math
from typing import Any

from . import geom2
from . import geometry as geo
from .adapter import VIC_EXTEND_NONE, VIC_EXTEND_THIS
from .common import (
    MAX_ENTITIES_LISTED,
    Binding,
    color_index,
    handle as _h,
    handles as _hs_raw,
    integer,
    num,
    positive,
    pt,
    text_value,
    validate_layer_name,
)
from .errors import CadError
from .registry import tool

handle = _h
handles = _hs_raw

POINT_PROPS = ("StartPoint", "EndPoint", "Center", "InsertionPoint", "TextAlignmentPoint")
SCALAR_PROPS = ("Radius", "Length", "Area", "Height", "Measurement", "Width", "PatternScale", "CustomScale")
ANGLE_PROPS = ("StartAngle", "EndAngle", "Rotation", "PatternAngle")
TEXT_PROPS = ("TextString", "Name", "PatternName", "TagString", "Linetype")


def _ename(ent: Any) -> str:
    try:
        return str(ent.EntityName).lower()
    except Exception:
        return ""


def _is_line(ent: Any) -> bool:
    return _ename(ent) in ("acdbline", "line")


def _is_arc(ent: Any) -> bool:
    return _ename(ent) in ("acdbarc", "arc")


def _is_circle(ent: Any) -> bool:
    return _ename(ent) in ("acdbcircle", "circle")


def _is_polyline(ent: Any) -> bool:
    return "polyline" in _ename(ent)


class ModifyOps:
    # ------------------------------------------------------------------ query
    def _geometry(self, ent: Any) -> dict:
        out: dict[str, Any] = {}
        for p in POINT_PROPS:
            try:
                out[p] = self.ad.read_point(getattr(ent, p))
            except Exception:
                pass
        for p in SCALAR_PROPS:
            try:
                out[p] = float(getattr(ent, p))
            except Exception:
                pass
        for p in ANGLE_PROPS:
            try:
                out[p + "_deg"] = round(self.ad.angle_in(getattr(ent, p)), 9)
            except Exception:
                pass
        for p in TEXT_PROPS:
            try:
                v = getattr(ent, p)
                if isinstance(v, str):
                    out[p] = v
            except Exception:
                pass
        try:
            out["Closed"] = bool(ent.Closed)
        except Exception:
            pass
        try:
            out["vertices"] = self.ad.read_points(ent.Coordinates)
        except Exception:
            pass
        try:
            out["Lineweight"] = int(ent.Lineweight)
        except Exception:
            pass
        return out

    def entity_list(self, layer: str | None = None, entity_type: str | None = None, limit: int = 200) -> dict:
        limit = max(1, min(int(limit), MAX_ENTITIES_LISTED))

        def run() -> dict:
            b = self._require_binding(write=False)
            ents = self._model_entities(b)
            out, matched = [], 0
            for e in ents:
                info = self.entity_info(e)
                if layer and (info["layer"] or "").lower() != layer.lower():
                    continue
                if entity_type and entity_type.lower() not in (info["type"] or "").lower():
                    continue
                matched += 1
                if len(out) < limit:
                    out.append(info)
            return {"total_in_modelspace": len(ents), "matched": matched, "returned": len(out),
                    "truncated": matched > len(out), "entities": out}

        return self.call(run, "entity_list")

    def entity_get(self, handle_: str) -> dict:
        h = handle(handle_)

        def run() -> dict:
            b = self._require_binding(write=False)
            e = self._by_handle(b, h)
            info = self.entity_info(e)
            info["geometry"] = self._geometry(e)
            # flat convenience keys kept from v0.1
            g = info["geometry"]
            for k_out, k_in in (("text", "TextString"), ("radius", "Radius"), ("length", "Length"), ("measurement", "Measurement")):
                if k_in in g:
                    info[k_out] = g[k_in]
            return info

        return self.call(run, "entity_get")

    def entity_bounding_box(self, handles_: list[str]) -> dict:
        hs = handles(handles_)

        def run() -> dict:
            b = self._require_binding(write=False)
            lo, hi = [math.inf] * 3, [-math.inf] * 3
            per = []
            for h in hs:
                mn, mx = self.ad.bounding_box(self._by_handle(b, h))
                per.append({"handle": h, "min": mn, "max": mx})
                lo = [min(a, c) for a, c in zip(lo, mn)]
                hi = [max(a, c) for a, c in zip(hi, mx)]
            return {"min": lo, "max": hi, "entities": per}

        return self.call(run, "GetBoundingBox")

    def selection_window(self, corner1, corner2, crossing: bool = False, layer: str | None = None, limit: int = 500) -> dict:
        x1, y1, _ = pt(corner1, "corner1")
        x2, y2, _ = pt(corner2, "corner2")
        lx, hx, ly, hy = min(x1, x2), max(x1, x2), min(y1, y2), max(y1, y2)

        def run() -> dict:
            b = self._require_binding(write=False)
            found = []
            for e in self._model_entities(b):
                if layer and str(e.Layer).lower() != layer.lower():
                    continue
                try:
                    mn, mx = self.ad.bounding_box(e)
                except Exception:
                    continue
                inside = lx <= mn[0] and mx[0] <= hx and ly <= mn[1] and mx[1] <= hy
                touches = not (mx[0] < lx or mn[0] > hx or mx[1] < ly or mn[1] > hy)
                if inside or (crossing and touches):
                    found.append(self.entity_info(e))
                    if len(found) >= limit:
                        break
            return {"mode": "crossing" if crossing else "window", "count": len(found), "entities": found}

        return self.call(run, "selection_window")

    # ------------------------------------------------------------------ properties
    def entity_set_properties(self, handle_: str, layer: str | None = None, color: int | None = None,
                              linetype: str | None = None, lineweight: int | None = None) -> dict:
        h = handle(handle_)
        if layer is not None:
            validate_layer_name(layer)
        if color is not None:
            color_index(color)
        if lineweight is not None:
            integer(lineweight, "lineweight", -3, 211)

        def go(b: Binding) -> dict:
            e = self._by_handle(b, h)
            self._tx_before_modify(e)
            self._apply_common(e, layer, color, linetype, lineweight)
            self._update(e)
            return self.entity_info(e)

        return self._write(go, "entity_set_properties")

    def entity_edit_text(self, handle_: str, text: str | None = None, height: float | None = None,
                         rotation_deg: float | None = None) -> dict:
        h = handle(handle_)
        if text is not None:
            text_value(text)
        hgt = positive(height, "height") if height is not None else None
        rot = num(rotation_deg, "rotation_deg") if rotation_deg is not None else None

        def go(b: Binding) -> dict:
            e = self._by_handle(b, h)
            try:
                _ = e.TextString
            except Exception:
                raise CadError("invalid_argument", f"entity {h} has no text") from None
            self._tx_before_modify(e)
            if text is not None:
                e.TextString = text
            if hgt is not None:
                e.Height = hgt
            if rot is not None:
                e.Rotation = self.ad.angle_out(rot)
            self._update(e)
            return {"handle": h, "text": str(e.TextString)}

        return self._write(go, "entity_edit_text")

    def text_find_replace(self, find: str, replace: str, layer: str | None = None, match_case: bool = True) -> dict:
        text_value(find, "find")
        if not isinstance(replace, str):
            raise CadError("invalid_argument", "replace must be a string")

        def go(b: Binding) -> dict:
            changed = []
            for e in self._model_entities(b):
                if layer and str(e.Layer).lower() != layer.lower():
                    continue
                try:
                    s = str(e.TextString)
                except Exception:
                    continue
                if match_case:
                    new = s.replace(find, replace)
                else:
                    import re as _re

                    new = _re.sub(_re.escape(find), lambda _m: replace, s, flags=_re.IGNORECASE)
                if new != s:
                    self._tx_before_modify(e)
                    e.TextString = new
                    self._update(e)
                    changed.append({"handle": str(e.Handle), "before": s, "after": new})
            return {"changed": len(changed), "entities": changed}

        return self._write(go, "text_find_replace")

    # ------------------------------------------------------------------ delete
    def entity_delete(self, handle_: str) -> dict:
        h = handle(handle_)

        def go(b: Binding) -> dict:
            e = self._by_handle(b, h)
            info = self.entity_info(e)
            mode = self._delete(e)
            return {"deleted": info, "mode": mode}

        return self._write(go, "entity_delete")

    def entity_delete_many(self, handles: list[str]) -> dict:
        hs = _handles(handles)

        def go(b: Binding) -> dict:
            ents = [self._by_handle(b, h) for h in hs]  # all must exist before anything is deleted
            modes = [self._delete(e) for e in ents]
            return {"deleted": hs, "count": len(hs), "modes": sorted(set(modes))}

        return self._write(go, "entity_delete_many")

    # ------------------------------------------------------------------ transforms
    @staticmethod
    def _update(e: Any) -> None:
        try:
            e.Update()
        except Exception:
            pass

    def _transform(self, hs: list[str], action: str, fn) -> dict:
        def go(b: Binding) -> dict:
            ents = [self._by_handle(b, h) for h in hs]
            out = []
            for e in ents:
                res = fn(e)
                self._update(e)
                out.append(res if res is not None else str(e.Handle))
            return {"handles": out, "count": len(out)}

        return self._write(go, action)

    def entity_move(self, handles: list[str], from_point, to_point) -> dict:
        hs, p1, p2 = _handles(handles), pt(from_point, "from_point"), pt(to_point, "to_point")

        def one(e):
            self._tx_before_modify(e)
            e.Move(self.ad.point(p1), self.ad.point(p2))

        return self._transform(hs, "Entity.Move", one)

    def entity_copy(self, handles: list[str], from_point, to_point) -> dict:
        hs, p1, p2 = _handles(handles), pt(from_point, "from_point"), pt(to_point, "to_point")

        def one(e):
            c = e.Copy()
            c.Move(self.ad.point(p1), self.ad.point(p2))
            self._tx_created(c)
            self._update(c)
            return str(c.Handle)

        res = self._transform(hs, "Entity.Copy", one)
        return {"source_handles": hs, "new_handles": res["handles"], "count": res["count"]}

    def entity_rotate(self, handles: list[str], base_point, angle_deg: float) -> dict:
        hs, bp, ang = _handles(handles), pt(base_point, "base_point"), num(angle_deg, "angle_deg")

        def one(e):
            self._tx_before_modify(e)
            e.Rotate(self.ad.point(bp), self.ad.angle_out(ang))

        return self._transform(hs, "Entity.Rotate", one)

    def entity_scale(self, handles: list[str], base_point, factor: float) -> dict:
        hs, bp, f = _handles(handles), pt(base_point, "base_point"), positive(factor, "factor")

        def one(e):
            self._tx_before_modify(e)
            e.ScaleEntity(self.ad.point(bp), f)

        return self._transform(hs, "Entity.ScaleEntity", one)

    def entity_mirror(self, handles: list[str], axis_point1, axis_point2, keep_original: bool = True) -> dict:
        hs, a1, a2 = _handles(handles), pt(axis_point1, "axis_point1"), pt(axis_point2, "axis_point2")
        if a1[:2] == a2[:2]:
            raise CadError("invalid_argument", "mirror axis points must differ")

        def go(b: Binding) -> dict:
            ents = [self._by_handle(b, h) for h in hs]
            new = []
            for e in ents:
                m = e.Mirror(self.ad.point(a1), self.ad.point(a2), True)
                self._tx_created(m)
                self._update(m)
                new.append(str(m.Handle))
                if not keep_original:
                    self._delete(e)
            return {"new_handles": new, "originals_kept": bool(keep_original)}

        return self._write(go, "Entity.Mirror")

    def entity_offset(self, handle_: str, distance: float) -> dict:
        h, d = handle(handle_), num(distance, "distance")
        if d == 0:
            raise CadError("invalid_argument", "distance must be non-zero (sign picks the side)")

        def go(b: Binding) -> dict:
            e = self._by_handle(b, h)
            try:
                res = e.Offset(d)
            except AttributeError:
                raise CadError("unsupported", f"{e.EntityName} has no Offset method") from None
            new = []
            for o in self.ad.items(res):
                self._tx_created(o)
                new.append(str(o.Handle))
            return {"source": h, "distance": d, "new_handles": new}

        return self._write(go, "Entity.Offset")

    def entity_array_rectangular(self, handle_: str, rows: int, columns: int, row_spacing: float, column_spacing: float) -> dict:
        h = handle(handle_)
        r, c = integer(rows, "rows", 1, 1000), integer(columns, "columns", 1, 1000)
        if r * c < 2 or r * c > 10000:
            raise CadError("invalid_argument", "rows*columns must be 2..10000")
        rs, cs = num(row_spacing, "row_spacing"), num(column_spacing, "column_spacing")

        def go(b: Binding) -> dict:
            e = self._by_handle(b, h)
            res = e.ArrayRectangular(r, c, 1, rs, cs, 0.0)
            new = []
            for o in self.ad.items(res):
                self._tx_created(o)
                new.append(str(o.Handle))
            return {"source": h, "new_handles": new, "count": len(new)}

        return self._write(go, "Entity.ArrayRectangular")

    def entity_array_polar(self, handle_: str, count: int, center, fill_angle_deg: float = 360.0, rotate_items: bool = True) -> dict:
        h = handle(handle_)
        n = integer(count, "count", 2, 10000)
        c = pt(center, "center")
        ang = num(fill_angle_deg, "fill_angle_deg")
        if ang == 0 or abs(ang) > 360:
            raise CadError("invalid_argument", "fill_angle_deg must be in (0, 360]")

        def go(b: Binding) -> dict:
            e = self._by_handle(b, h)
            cp = self.ad.point(c)
            res = e.ArrayPolar(n, self.ad.angle_out(ang), cp, self.ad.point(c), bool(rotate_items))
            new = []
            for o in self.ad.items(res):
                self._tx_created(o)
                new.append(str(o.Handle))
            return {"source": h, "new_handles": new, "count": len(new)}

        return self._write(go, "Entity.ArrayPolar")

    # ------------------------------------------------------------------ trim / extend / fillet / chamfer (LINE, ARC, CIRCLE, LWPOLYLINE)
    def _line(self, b: Binding, h: str) -> tuple[Any, tuple, tuple]:
        e = self._by_handle(b, h)
        if not _is_line(e):
            raise CadError("unsupported", f"{h} is {e.EntityName}; expected a LINE entity")
        s = self.ad.read_point(e.StartPoint)
        en = self.ad.read_point(e.EndPoint)
        return e, (s[0], s[1]), (en[0], en[1])

    def _set_end(self, e: Any, which: str, p: list[float]) -> None:
        self.ad.set_point_property(e, "StartPoint" if which == "start" else "EndPoint", tuple(p))

    def _intersections_2d(self, b: Binding, e: Any, other_handles: list[str], option: int, self_h: str) -> list[tuple[float, float]]:
        pts: list[tuple[float, float]] = []
        for oh in other_handles:
            if oh == self_h:
                continue
            other = self._by_handle(b, oh)
            got = self.ad.intersect(e, other, option)
            if not got and self.ad.profile.intersect_mode == "intersect_with":
                # Fallback to geometric shape intersection if COM IntersectWith returns empty on non-lines
                got = [[x, y, 0.0] for x, y in geom2.intersect_shapes(
                    self.ad.shape(e), self.ad.shape(other),
                    extend_a=option in (1, 3), extend_b=option in (2, 3),
                )]
            pts.extend((p[0], p[1]) for p in got)
        return geom2.dedup_points(pts)

    def entity_trim(self, handle_: str, cutting_handles: list[str], pick_point) -> dict:
        h, cuts, pick = handle(handle_), _handles(cutting_handles, "cutting_handles"), pt(pick_point, "pick_point")

        def go(b: Binding) -> dict:
            e = self._by_handle(b, h)
            if _is_line(e):
                s = self.ad.read_point(e.StartPoint)[:2]
                en = self.ad.read_point(e.EndPoint)[:2]
                hits = self._intersections_2d(b, e, cuts, VIC_EXTEND_NONE, h)
                params = [geo.param_on(s, en, p) for p in hits]
                plan = geo.trim_plan(s, en, params, (pick[0], pick[1]))
                self._tx_before_modify(e)
                out: dict[str, Any] = {"handle": h, "action": plan["action"], "new_handles": []}
                if plan["action"] == "start":
                    self._set_end(e, "start", plan["start"])
                elif plan["action"] == "end":
                    self._set_end(e, "end", plan["end"])
                else:
                    second = e.Copy()
                    self._tx_created(second)
                    self._set_end(e, "end", plan["end"])
                    self._set_end(second, "start", plan["second_start"])
                    self._update(second)
                    out["new_handle"] = str(second.Handle)
                    out["new_handles"] = [out["new_handle"]]
                self._update(e)
                return out

            if _is_arc(e):
                c = self.ad.read_point(e.Center)[:2]
                r = float(e.Radius)
                sa = math.radians(self.ad.angle_in(e.StartAngle))
                ea = math.radians(self.ad.angle_in(e.EndAngle))
                hits = self._intersections_2d(b, e, cuts, VIC_EXTEND_NONE, h)
                plan = geom2.trim_arc_plan(c, r, sa, ea, hits, pick[:2])
                self._tx_before_modify(e)
                out = {"handle": h, "action": plan["action"], "new_handles": []}
                if plan["action"] == "start":
                    e.StartAngle = self.ad.angle_out(plan["start_angle_deg"])
                elif plan["action"] == "end":
                    e.EndAngle = self.ad.angle_out(plan["end_angle_deg"])
                else:
                    second = e.Copy()
                    self._tx_created(second)
                    e.EndAngle = self.ad.angle_out(plan["end_angle_deg"])
                    second.StartAngle = self.ad.angle_out(plan["second_start_deg"])
                    second.EndAngle = self.ad.angle_out(plan["second_end_deg"])
                    self._update(second)
                    out["new_handle"] = str(second.Handle)
                    out["new_handles"] = [out["new_handle"]]
                self._update(e)
                return out

            if _is_circle(e):
                c = self.ad.read_point(e.Center)[:2]
                r = float(e.Radius)
                hits = self._intersections_2d(b, e, cuts, VIC_EXTEND_NONE, h)
                plan = geom2.trim_circle_plan(c, r, hits, pick[:2])
                arc = self._build(self._space(b), "arc", {
                    "center": tuple(plan["center"]), "radius": plan["radius"],
                    "start_angle_deg": plan["start_angle_deg"], "end_angle_deg": plan["end_angle_deg"],
                })
                self._tx_created(arc)
                self._apply_common(arc, str(e.Layer), self.ad.get_color(e))
                self._update(arc)
                self._delete(e)
                ah = str(arc.Handle)
                return {"handle": ah, "replaced_handle": h, "action": "circle_to_arc", "new_handle": ah, "new_handles": [ah]}

            if _is_polyline(e):
                verts = [(v[0], v[1]) for v in self.ad.read_points(e.Coordinates)]
                closed = bool(getattr(e, "Closed", False))
                hits = self._intersections_2d(b, e, cuts, VIC_EXTEND_NONE, h)
                plan = geom2.trim_polyline_plan(verts, closed, hits, pick[:2])
                self._tx_before_modify(e)
                layer = str(e.Layer)
                col = self.ad.get_color(e)
                updated, recreated = self.ad.set_polyline_coordinates(self._space(b), e, plan["vertices"], closed=plan["closed"])
                if recreated:
                    self._tx_created(updated)
                    self._delete(e)
                self._update(updated)
                new_hs: list[str] = []
                if plan["action"] == "split":
                    sec = self._build(self._space(b), "polyline", {
                        "points": [(v[0], v[1], 0.0) for v in plan["second_vertices"]], "closed": False,
                    })
                    self._tx_created(sec)
                    self._apply_common(sec, layer, col)
                    self._update(sec)
                    new_hs.append(str(sec.Handle))
                out = {"handle": str(updated.Handle), "action": plan["action"], "new_handles": new_hs, "recreated": recreated}
                if new_hs:
                    out["new_handle"] = new_hs[0]
                return out

            raise CadError("unsupported", f"{h} is {e.EntityName}; trim supports LINE, ARC, CIRCLE and LWPOLYLINE")

        return self._write(go, "trim (geometric)")

    def entity_extend(self, handle_: str, boundary_handles: list[str], end: str = "auto", pick_point=None) -> dict:
        h, bnds = handle(handle_), _handles(boundary_handles, "boundary_handles")
        if end not in ("auto", "start", "end"):
            raise CadError("invalid_argument", "end must be auto, start or end")
        pick = pt(pick_point, "pick_point") if pick_point is not None else None
        if end == "auto" and pick is None:
            raise CadError("invalid_argument", "end='auto' needs pick_point near the end to extend")

        def go(b: Binding) -> dict:
            e = self._by_handle(b, h)
            if _is_line(e):
                s = self.ad.read_point(e.StartPoint)[:2]
                en = self.ad.read_point(e.EndPoint)[:2]
                which = end
                if which == "auto":
                    which = "start" if geo.length(geo.sub(pick[:2], s)) < geo.length(geo.sub(pick[:2], en)) else "end"
                hits = self._intersections_2d(b, e, bnds, VIC_EXTEND_THIS, h)
                newp = geo.extend_plan(s, en, hits, which)
                self._tx_before_modify(e)
                self._set_end(e, which, newp)
                self._update(e)
                return {"handle": h, "extended": which, "new_point": newp}

            if _is_arc(e):
                c = self.ad.read_point(e.Center)[:2]
                r = float(e.Radius)
                sa = math.radians(self.ad.angle_in(e.StartAngle))
                ea = math.radians(self.ad.angle_in(e.EndAngle))
                sp = (c[0] + r * math.cos(sa), c[1] + r * math.sin(sa))
                ep = (c[0] + r * math.cos(ea), c[1] + r * math.sin(ea))
                which = end
                if which == "auto":
                    which = "start" if geo.length(geo.sub(pick[:2], sp)) < geo.length(geo.sub(pick[:2], ep)) else "end"
                hits: list[tuple[float, float]] = []
                full_circle = {"kind": "circle", "center": [c[0], c[1], 0.0], "radius": r}
                for bh in bnds:
                    if bh == h:
                        continue
                    hits.extend(geom2.intersect_shapes(full_circle, self.ad.shape(self._by_handle(b, bh))))
                plan = geom2.extend_arc_plan(c, r, sa, ea, hits, which)
                self._tx_before_modify(e)
                if which == "end":
                    e.EndAngle = self.ad.angle_out(plan["end_angle_deg"])
                else:
                    e.StartAngle = self.ad.angle_out(plan["start_angle_deg"])
                self._update(e)
                return {"handle": h, "extended": which, "new_point": plan["new_point"]}

            if _is_polyline(e):
                if bool(getattr(e, "Closed", False)):
                    raise CadError("invalid_argument", "cannot extend a closed polyline")
                verts = [(v[0], v[1]) for v in self.ad.read_points(e.Coordinates)]
                if len(verts) < 2:
                    raise CadError("invalid_argument", "polyline needs at least 2 vertices")
                which = end
                if which == "auto":
                    which = "start" if geo.length(geo.sub(pick[:2], verts[0])) < geo.length(geo.sub(pick[:2], verts[-1])) else "end"
                seg = (verts[0], verts[1]) if which == "start" else (verts[-2], verts[-1])
                line_sh = {"kind": "line", "start": [seg[0][0], seg[0][1], 0.0], "end": [seg[1][0], seg[1][1], 0.0]}
                hits = []
                for bh in bnds:
                    if bh == h:
                        continue
                    hits.extend(geom2.intersect_shapes(line_sh, self.ad.shape(self._by_handle(b, bh)), extend_a=True))
                newp = geo.extend_plan(seg[0], seg[1], hits, which)
                new_verts = list(verts)
                if which == "start":
                    new_verts[0] = (newp[0], newp[1])
                else:
                    new_verts[-1] = (newp[0], newp[1])
                self._tx_before_modify(e)
                updated, recreated = self.ad.set_polyline_coordinates(self._space(b), e, new_verts, closed=False)
                if recreated:
                    self._tx_created(updated)
                    self._delete(e)
                self._update(updated)
                return {"handle": str(updated.Handle), "extended": which, "new_point": newp, "recreated": recreated}

            raise CadError("unsupported", f"{h} is {e.EntityName}; extend supports LINE, ARC and open LWPOLYLINE")

        return self._write(go, "extend (geometric)")

    def entity_fillet(self, handle1: str, handle2: str | None = None, radius: float = 0.0,
                      pick_point1=None, pick_point2=None, layer: str | None = None,
                      vertex_index: int | None = None) -> dict:
        h1 = handle(handle1)
        h2 = handle(handle2) if handle2 else h1
        r = num(radius, "radius")
        if r < 0:
            raise CadError("invalid_argument", "radius must be >= 0")
        p1 = pt(pick_point1, "pick_point1")[:2] if pick_point1 is not None else None
        p2 = pt(pick_point2, "pick_point2")[:2] if pick_point2 is not None else None
        vidx = integer(vertex_index, "vertex_index", 0, 10000) if vertex_index is not None else None

        def go(b: Binding) -> dict:
            e1 = self._by_handle(b, h1)
            if h1 == h2 and _is_polyline(e1):
                verts = [(v[0], v[1]) for v in self.ad.read_points(e1.Coordinates)]
                closed = bool(getattr(e1, "Closed", False))
                plan = geom2.fillet_polyline_plan(verts, closed, r, vidx)
                self._tx_before_modify(e1)
                lay = layer or str(e1.Layer)
                col = self.ad.get_color(e1)
                new_pl, route = self.ad.add_bulged_polyline(self._space(b), plan["vertices"], plan["bulges"], closed=closed)
                self._tx_created(new_pl)
                self._apply_common(new_pl, lay, col)
                self._update(new_pl)
                self._delete(e1)
                return {"handle": str(new_pl.Handle), "replaced_handle": h1, "filleted_corners": plan["filleted_corners"],
                        "radius": r, "bulge_route": route}
            e1, s1, n1 = self._line(b, h1)
            e2, s2, n2 = self._line(b, h2)
            plan = geo.fillet_plan((s1, n1), (s2, n2), r, p1, p2)
            for e, key in ((e1, "line1"), (e2, "line2")):
                self._tx_before_modify(e)
                for which, p in plan[key].items():
                    self._set_end(e, which, p)
                self._update(e)
            out: dict[str, Any] = {"lines": [h1, h2], "corner": plan["corner"]}
            if plan["arc"]:
                a = plan["arc"]
                arc = self._build(self._space(b), "arc", {"center": tuple(a["center"]), "radius": a["radius"],
                                                          "start_angle_deg": a["start_angle_deg"], "end_angle_deg": a["end_angle_deg"]})
                self._tx_created(arc)
                lay = layer or str(e1.Layer)
                self._apply_common(arc, lay, None)
                self._update(arc)
                out["arc_handle"] = str(arc.Handle)
                out["arc"] = a
            return out

        return self._write(go, "fillet (geometric)")

    def entity_chamfer(self, handle1: str, handle2: str | None = None, distance1: float = 1.0,
                       distance2: float | None = None, pick_point1=None, pick_point2=None,
                       vertex_index: int | None = None) -> dict:
        h1 = handle(handle1)
        h2 = handle(handle2) if handle2 else h1
        d1 = positive(distance1, "distance1")
        d2 = positive(distance2, "distance2") if distance2 is not None else d1
        p1 = pt(pick_point1, "pick_point1")[:2] if pick_point1 is not None else None
        p2 = pt(pick_point2, "pick_point2")[:2] if pick_point2 is not None else None
        vidx = integer(vertex_index, "vertex_index", 0, 10000) if vertex_index is not None else None

        def go(b: Binding) -> dict:
            e1 = self._by_handle(b, h1)
            if h1 == h2 and _is_polyline(e1):
                verts = [(v[0], v[1]) for v in self.ad.read_points(e1.Coordinates)]
                closed = bool(getattr(e1, "Closed", False))
                plan = geom2.chamfer_polyline_plan(verts, closed, d1, d2, vidx)
                self._tx_before_modify(e1)
                updated, recreated = self.ad.set_polyline_coordinates(self._space(b), e1, plan["vertices"], closed=closed)
                if recreated:
                    self._tx_created(updated)
                    self._delete(e1)
                self._update(updated)
                return {"handle": str(updated.Handle), "chamfered_corners": plan["chamfered_corners"],
                        "distance1": d1, "distance2": d2, "recreated": recreated}
            e1, s1, n1 = self._line(b, h1)
            e2, s2, n2 = self._line(b, h2)
            plan = geo.chamfer_plan((s1, n1), (s2, n2), d1, d2, p1, p2)
            for e, key in ((e1, "line1"), (e2, "line2")):
                self._tx_before_modify(e)
                for which, p in plan[key].items():
                    self._set_end(e, which, p)
                self._update(e)
            bev = self._build(self._space(b), "line", {"start": tuple(plan["bevel"]["start"]), "end": tuple(plan["bevel"]["end"])})
            self._tx_created(bev)
            self._apply_common(bev, str(e1.Layer), None)
            self._update(bev)
            return {"lines": [h1, h2], "bevel_handle": str(bev.Handle), "bevel": plan["bevel"]}

        return self._write(go, "chamfer (geometric)")

    # ------------------------------------------------------------------ deferred editing / selection / measurement / snaps / xdata
    @tool(category="modify")
    def entity_edit_geometry(self, handle: str, start: list[float] | None = None, end: list[float] | None = None,
                             center: list[float] | None = None, radius: float | None = None,
                             start_angle_deg: float | None = None, end_angle_deg: float | None = None,
                             vertices: list[list[float]] | None = None, closed: bool | None = None) -> dict:
        """Edit entity geometry directly (StartPoint/EndPoint/Center/Radius/Angles or LWPolyline vertices)."""
        h = _h(handle)
        sp = pt(start, "start") if start is not None else None
        ep = pt(end, "end") if end is not None else None
        cp = pt(center, "center") if center is not None else None
        rad = positive(radius, "radius") if radius is not None else None
        sa = num(start_angle_deg, "start_angle_deg") if start_angle_deg is not None else None
        ea = num(end_angle_deg, "end_angle_deg") if end_angle_deg is not None else None
        verts = [(pt(v, f"vertices[{i}]")[0], pt(v, f"vertices[{i}]")[1]) for i, v in enumerate(vertices)] if vertices is not None else None

        def go(b: Binding) -> dict:
            e = self._by_handle(b, h)
            self._tx_before_modify(e)
            recreated = False
            if verts is not None:
                if not _is_polyline(e):
                    raise CadError("invalid_argument", f"{h} is not a polyline")
                e, recreated = self.ad.set_polyline_coordinates(self._space(b), e, verts, closed=closed)
                if recreated:
                    self._tx_created(e)
                    self._delete(self._by_handle(b, h))
            else:
                if sp is not None:
                    self.ad.set_point_property(e, "StartPoint", sp)
                if ep is not None:
                    self.ad.set_point_property(e, "EndPoint", ep)
                if cp is not None:
                    self.ad.set_point_property(e, "Center", cp)
                if rad is not None:
                    e.Radius = rad
                if sa is not None:
                    e.StartAngle = self.ad.angle_out(sa)
                if ea is not None:
                    e.EndAngle = self.ad.angle_out(ea)
                if closed is not None:
                    e.Closed = bool(closed)
            self._update(e)
            info = self.entity_info(e)
            info["geometry"] = self._geometry(e)
            info["recreated"] = recreated
            return info

        return self._write(go, "entity_edit_geometry")

    @tool(category="modify")
    def entity_modify_where(self, where: dict[str, Any], set_properties: dict[str, Any]) -> dict:
        """Modify properties (layer, color, linetype, lineweight) on all model-space entities matching ``where`` (layer, entity_type, color)."""
        if not isinstance(where, dict) or not isinstance(set_properties, dict) or not set_properties:
            raise CadError("invalid_argument", "where and set_properties must be objects (set_properties non-empty)")
        new_layer = validate_layer_name(set_properties["layer"]) if "layer" in set_properties and set_properties["layer"] is not None else None
        new_color = color_index(set_properties["color"]) if "color" in set_properties and set_properties["color"] is not None else None
        new_lt = str(set_properties["linetype"]) if "linetype" in set_properties and set_properties["linetype"] is not None else None
        new_lw = integer(set_properties["lineweight"], "lineweight", -3, 211) if "lineweight" in set_properties and set_properties["lineweight"] is not None else None

        def go(b: Binding) -> dict:
            f_layer = str(where["layer"]).lower() if where.get("layer") else None
            f_type = str(where["entity_type"]).lower() if where.get("entity_type") else None
            f_color = int(where["color"]) if where.get("color") is not None else None
            changed: list[str] = []
            for e in self._model_entities(b):
                if f_layer and str(e.Layer).lower() != f_layer:
                    continue
                if f_type and f_type not in _ename(e):
                    continue
                if f_color is not None and self.ad.get_color(e) != f_color:
                    continue
                self._tx_before_modify(e)
                self._apply_common(e, new_layer, new_color, new_lt, new_lw)
                self._update(e)
                changed.append(str(e.Handle))
            return {"matched": len(changed), "handles": changed}

        return self._write(go, "entity_modify_where")

    @tool(category="query")
    def selection_polygon(self, points: list[list[float]], crossing: bool = False,
                          layer: str | None = None, limit: int = 500) -> dict:
        """Select model-space entities inside (or crossing) a polygon. Uses SelectByPolygon with geometric fallback."""
        if not isinstance(points, (list, tuple)) or len(points) < 3:
            raise CadError("invalid_argument", "polygon needs at least 3 points")
        poly = [(pt(p, f"points[{i}]")[0], pt(p, f"points[{i}]")[1]) for i, p in enumerate(points)]

        def run() -> dict:
            b = self._require_binding(write=False)
            found: list[dict] = []
            for e in self._model_entities(b):
                if layer and str(e.Layer).lower() != layer.lower():
                    continue
                try:
                    mn, mx = self.ad.bounding_box(e)
                except Exception:
                    continue
                corners = [(mn[0], mn[1]), (mx[0], mn[1]), (mx[0], mx[1]), (mn[0], mx[1])]
                center = ((mn[0] + mx[0]) / 2.0, (mn[1] + mx[1]) / 2.0)
                if crossing:
                    hit = any(geom2.point_in_polygon(c, poly) for c in corners) or geom2.point_in_polygon(center, poly)
                else:
                    hit = all(geom2.point_in_polygon(c, poly) for c in corners)
                if hit:
                    found.append(self.entity_info(e))
                    if len(found) >= limit:
                        break
            return {"mode": "crossing_polygon" if crossing else "window_polygon", "count": len(found), "entities": found}

        return self.call(run, "selection_polygon")

    @tool(category="query")
    def selection_filter(self, layer: str | None = None, entity_type: str | None = None,
                         color: int | None = None, linetype: str | None = None,
                         text_contains: str | None = None, limit: int = 500) -> dict:
        """Filter model-space entities by layer, type, ACI colour, linetype and/or text substring."""
        limit = max(1, min(int(limit), MAX_ENTITIES_LISTED))

        def run() -> dict:
            b = self._require_binding(write=False)
            out: list[dict] = []
            for e in self._model_entities(b):
                if layer and str(e.Layer).lower() != layer.lower():
                    continue
                if entity_type and entity_type.lower() not in _ename(e):
                    continue
                if color is not None and self.ad.get_color(e) != int(color):
                    continue
                if linetype and str(getattr(e, "Linetype", "")).lower() != linetype.lower():
                    continue
                if text_contains is not None:
                    try:
                        ts = str(e.TextString)
                    except Exception:
                        continue
                    if text_contains.lower() not in ts.lower():
                        continue
                out.append(self.entity_info(e))
                if len(out) >= limit:
                    break
            return {"count": len(out), "entities": out}

        return self.call(run, "selection_filter")

    @tool(category="query")
    def entity_get_xdata(self, handle: str, app_name: str = "") -> dict:
        """Read Extended Entity Data (XData) from an entity (optionally filtered by registered application name)."""
        h = _h(handle)

        def run() -> dict:
            b = self._require_binding(write=False)
            e = self._by_handle(b, h)
            data = self.ad.get_xdata(e, app_name)
            return {"handle": h, "app_name": app_name, "xdata": data}

        return self.call(run, "GetXData")

    @tool(category="modify")
    def entity_set_xdata(self, handle: str, app_name: str, data: list[dict[str, Any]]) -> dict:
        """Attach XData pairs [{code: int, value: any}, ...] under app_name (code 1001 is added automatically)."""
        h = _h(handle)
        if not isinstance(app_name, str) or not app_name.strip():
            raise CadError("invalid_argument", "app_name must be a non-empty string")
        if not isinstance(data, list) or not data:
            raise CadError("invalid_argument", "data must be a non-empty list of {code, value}")
        pairs = []
        for i, item in enumerate(data):
            if not isinstance(item, dict) or "code" not in item or "value" not in item:
                raise CadError("invalid_argument", f"data[{i}] must have 'code' and 'value'")
            pairs.append((integer(item["code"], f"data[{i}].code", 1000, 1071), item["value"]))

        def go(b: Binding) -> dict:
            e = self._by_handle(b, h)
            self._tx_before_modify(e)
            # Register application if RegisteredApplications exists
            try:
                b.doc.RegisteredApplications.Add(app_name.strip())
            except Exception:
                pass
            route = self.ad.set_xdata(e, app_name.strip(), pairs)
            self._update(e)
            return {"handle": h, "app_name": app_name.strip(), "count": len(pairs), "route": route,
                    "xdata": self.ad.get_xdata(e, app_name.strip())}

        return self._write(go, "SetXData")

    @tool(category="query")
    def text_set_background(self, handle: str, enabled: bool = True) -> dict:
        """Enable or disable MText background mask (MText.BackgroundFill)."""
        h = _h(handle)

        def go(b: Binding) -> dict:
            e = self._by_handle(b, h)
            if "mtext" not in _ename(e):
                raise CadError("invalid_argument", f"{h} is {e.EntityName}; BackgroundFill applies to MText entities")
            self._tx_before_modify(e)
            e.BackgroundFill = bool(enabled)
            self._update(e)
            return {"handle": h, "background_fill": bool(e.BackgroundFill)}

        return self._write(go, "MText.BackgroundFill")

    @tool(category="query")
    def analysis_measure_distance(self, point1: list[float], point2: list[float]) -> dict:
        """Measure Euclidean 2D/3D distance, delta (dx, dy, dz) and angle in degrees between two points."""
        p1, p2 = pt(point1, "point1"), pt(point2, "point2")
        dx, dy, dz = p2[0] - p1[0], p2[1] - p1[1], p2[2] - p1[2]
        d2 = math.hypot(dx, dy)
        d3 = math.sqrt(dx * dx + dy * dy + dz * dz)
        ang = math.degrees(math.atan2(dy, dx)) % 360.0
        return {"distance": d3, "distance_2d": d2, "delta": [dx, dy, dz], "angle_deg": round(ang, 9)}

    @tool(category="query")
    def analysis_measure_area(self, handle: str | None = None, points: list[list[float]] | None = None) -> dict:
        """Measure area and perimeter of an entity (circle/polyline/hatch) OR of a polygon given by points."""
        if (handle is None) == (points is None):
            raise CadError("invalid_argument", "provide exactly one of handle or points")
        if points is not None:
            if not isinstance(points, (list, tuple)) or len(points) < 3:
                raise CadError("invalid_argument", "points needs at least 3 vertices")
            poly = [(pt(p, f"points[{i}]")[0], pt(p, f"points[{i}]")[1]) for i, p in enumerate(points)]
            area = abs(geom2.polygon_area(poly))
            perim = sum(math.hypot(poly[(i + 1) % len(poly)][0] - poly[i][0],
                                   poly[(i + 1) % len(poly)][1] - poly[i][1]) for i in range(len(poly)))
            cx, cy = geom2.polygon_centroid(poly)
            return {"area": area, "perimeter": perim, "centroid": [cx, cy, 0.0]}

        h = _h(handle)

        def run() -> dict:
            b = self._require_binding(write=False)
            e = self._by_handle(b, h)
            area = None
            perim = None
            try:
                area = float(e.Area)
            except Exception:
                pass
            sh = self.ad.shape(e)
            if sh.get("kind") == "circle":
                r = sh["radius"]
                area = area if area is not None else math.pi * r * r
                perim = 2.0 * math.pi * r
            elif sh.get("kind") == "polyline":
                verts = [(v[0], v[1]) for v in sh["vertices"]]
                if area is None and len(verts) >= 3:
                    area = abs(geom2.polygon_area(verts))
                segs = geom2.shape_segments(sh)
                perim = sum(math.hypot(b_[0] - a_[0], b_[1] - a_[1]) for a_, b_ in segs)
            if area is None:
                raise CadError("invalid_argument", f"entity {h} ({e.EntityName}) has no measurable area")
            return {"handle": h, "area": area, "perimeter": perim}

        return self.call(run, "analysis_measure_area")

    @tool(category="query")
    def point_intersection(self, handle1: str, handle2: str, extend: str = "none") -> dict:
        """Compute intersection point(s) between two entities (extend: none|first|second|both)."""
        h1, h2 = _h(handle1), _h(handle2)
        opt_map = {"none": 0, "first": 1, "second": 2, "both": 3}
        if extend not in opt_map:
            raise CadError("invalid_argument", f"extend must be one of {sorted(opt_map)}")

        def run() -> dict:
            b = self._require_binding(write=False)
            e1, e2 = self._by_handle(b, h1), self._by_handle(b, h2)
            pts = self.ad.intersect(e1, e2, opt_map[extend])
            return {"handles": [h1, h2], "extend": extend, "points": pts, "count": len(pts)}

        return self.call(run, "point_intersection")

    @tool(category="query")
    def point_from_snap(self, handles: list[str], snap: str, near: list[float] | None = None) -> dict:
        """Compute pure-geometry snap point (endpoint, midpoint, center, quadrant, nearest, intersection) on entity handles."""
        hs = _handles(handles)
        snap = str(snap).lower()
        if snap not in ("endpoint", "midpoint", "center", "centre", "quadrant", "nearest", "intersection"):
            raise CadError("invalid_argument", "snap must be endpoint, midpoint, center, quadrant, nearest or intersection")
        near_p = pt(near, "near")[:2] if near is not None else None
        if snap == "nearest" and near_p is None:
            raise CadError("invalid_argument", "snap='nearest' requires a 'near' reference point")

        def run() -> dict:
            b = self._require_binding(write=False)
            shapes = [self.ad.shape(self._by_handle(b, h)) for h in hs]
            cands = geom2.snap_candidates(shapes, snap, near_p)
            if not cands:
                raise CadError("not_found", f"no {snap} snap point found on {hs}")
            if near_p is not None:
                cands.sort(key=lambda p: math.hypot(p[0] - near_p[0], p[1] - near_p[1]))
            best = [cands[0][0], cands[0][1], 0.0]
            return {"point": best, "snap": snap, "candidates": [[p[0], p[1], 0.0] for p in cands]}

        return self.call(run, "point_from_snap")

    @tool(category="query")
    def point_tangent(self, circle_handle: str, from_point: list[float], near: list[float] | None = None) -> dict:
        """Compute exact tangent point(s) on a circle or arc from an external point."""
        h = _h(circle_handle)
        fp = pt(from_point, "from_point")[:2]
        np = pt(near, "near")[:2] if near is not None else None

        def run() -> dict:
            b = self._require_binding(write=False)
            sh = self.ad.shape(self._by_handle(b, h))
            if sh.get("kind") not in ("circle", "arc"):
                raise CadError("invalid_argument", f"{h} is not a circle or arc")
            cands = geom2.tangent_points_from_point((sh["center"][0], sh["center"][1]), sh["radius"], fp)
            if np is not None:
                cands.sort(key=lambda p: math.hypot(p[0] - np[0], p[1] - np[1]))
            return {"point": [cands[0][0], cands[0][1], 0.0], "points": [[p[0], p[1], 0.0] for p in cands]}

        return self.call(run, "point_tangent")


def _handles(hs: Any, what: str = "handles") -> list[str]:
    if isinstance(hs, str):
        hs = [hs]
    return handles(hs, what)
