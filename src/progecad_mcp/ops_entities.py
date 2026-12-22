"""Extended entity creation: splines, ellipses, tables, leaders, hatch gradients/islands,
wipeouts, revision clouds, construction lines, 3D solids and boundary tracing.

Every unverified ActiveX call goes through ``self.ad`` with automatic fallback routes.
"""

from __future__ import annotations

import math
from typing import Any

from . import geom2
from .common import (
    Binding,
    color_index,
    handle as _h,
    handles as _hs,
    integer,
    num,
    positive,
    pt,
    text_value,
    validate_layer_name,
)
from .errors import CadError
from .registry import tool

CONSTRUCTION_LAYER = "MCP_COSTRUZIONE"
SOLID_BOOLEAN_OPS = {"union": 0, "intersect": 1, "subtract": 2}


class EntityExtOps:
    @tool(category="drawing")
    def entity_create_spline(self, points: list[list[float]], start_tangent: list[float] | None = None,
                             end_tangent: list[float] | None = None,
                             layer: str | None = None, color: int | None = None) -> dict:
        """Create a spline through fit points (AddSpline, automatic Catmull-Rom polyline fallback)."""
        if not isinstance(points, (list, tuple)) or len(points) < 2:
            raise CadError("invalid_argument", "spline needs at least 2 points")
        pts = [pt(p, f"points[{i}]") for i, p in enumerate(points)]
        st = pt(start_tangent, "start_tangent") if start_tangent is not None else None
        et = pt(end_tangent, "end_tangent") if end_tangent is not None else None
        if layer is not None:
            validate_layer_name(layer)
        if color is not None:
            color_index(color)

        def go(b: Binding) -> dict:
            ent, route = self.ad.add_spline(self._space(b), pts, st, et)
            self._tx_created(ent)
            self._apply_common(ent, layer, color)
            self._update(ent)
            info = self.entity_info(ent)
            info.update({"route": route, "point_count": len(pts)})
            return info

        return self._write(go, "AddSpline")

    @tool(category="drawing")
    def entity_create_ellipse(self, center: list[float], major_axis: list[float], radius_ratio: float,
                              layer: str | None = None, color: int | None = None) -> dict:
        """Create an ellipse from center, major_axis vector [dx, dy] and radius_ratio in (0, 1] (AddEllipse + polyline fallback)."""
        c = pt(center, "center")
        ma = pt(major_axis, "major_axis")
        if math.hypot(ma[0], ma[1]) < 1e-9:
            raise CadError("invalid_argument", "major_axis must be a non-zero vector")
        rr = positive(radius_ratio, "radius_ratio")
        if rr > 1.0:
            raise CadError("invalid_argument", "radius_ratio must be in (0, 1]")
        if layer is not None:
            validate_layer_name(layer)
        if color is not None:
            color_index(color)

        def go(b: Binding) -> dict:
            ent, route = self.ad.add_ellipse(self._space(b), c, ma, rr)
            self._tx_created(ent)
            self._apply_common(ent, layer, color)
            self._update(ent)
            info = self.entity_info(ent)
            info.update({"route": route, "radius_ratio": rr})
            return info

        return self._write(go, "AddEllipse")

    @tool(category="drawing")
    def entity_create_table(self, insertion: list[float], rows: int, cols: int,
                            row_height: float = 10.0, col_width: float = 40.0,
                            data: list[list[str]] | None = None,
                            layer: str | None = None, color: int | None = None) -> dict:
        """Create a table with optional 2D cell text data (AddTable + native lines/text fallback)."""
        ins = pt(insertion, "insertion")
        r = integer(rows, "rows", 1, 200)
        c = integer(cols, "cols", 1, 50)
        rh = positive(row_height, "row_height")
        cw = positive(col_width, "col_width")
        if layer is not None:
            validate_layer_name(layer)
        if color is not None:
            color_index(color)

        def go(b: Binding) -> dict:
            ents, route = self.ad.add_table(self._space(b), ins, r, c, rh, cw, data)
            hs = []
            for e in ents:
                self._tx_created(e)
                self._apply_common(e, layer, color)
                self._update(e)
                hs.append(str(e.Handle))
            return {"handle": hs[0], "handles": hs, "rows": r, "cols": c, "route": route}

        return self._write(go, "AddTable")

    @tool(category="drawing")
    def leader_create_mleader(self, points: list[list[float]], text: str,
                              text_height: float = 2.5, text_width: float = 60.0,
                              style: str | None = None,
                              layer: str | None = None, color: int | None = None) -> dict:
        """Create a leader/multileader callout with MTEXT annotation (AddLeader + polyline/arrow fallback)."""
        if not isinstance(points, (list, tuple)) or len(points) < 2:
            raise CadError("invalid_argument", "leader needs at least 2 points (arrow tip -> landing)")
        pts = [pt(p, f"points[{i}]") for i, p in enumerate(points)]
        text_value(text)
        th = positive(text_height, "text_height")
        tw = positive(text_width, "text_width")
        if layer is not None:
            validate_layer_name(layer)
        if color is not None:
            color_index(color)

        def go(b: Binding) -> dict:
            # Optional stored mleaderstyle lookup (PCMCP_MLSTYLE_<name>)
            eff_th, eff_arrow = th, None
            if style:
                try:
                    blk = b.doc.Blocks.Item(f"PCMCP_MLSTYLE_{style}")
                    if blk is not None:
                        for item in self.ad.items(blk):
                            if str(getattr(item, "TagString", "")).upper() == "TEXT_HEIGHT":
                                eff_th = float(item.TextString)
                            elif str(getattr(item, "TagString", "")).upper() == "ARROW_SIZE":
                                eff_arrow = float(item.TextString)
                except Exception:
                    pass
            ents, route = self.ad.add_leader(self._space(b), pts, text, eff_th, tw, eff_arrow)
            hs = []
            for e in ents:
                self._tx_created(e)
                self._apply_common(e, layer, color)
                self._update(e)
                hs.append(str(e.Handle))
            return {"handle": hs[0], "handles": hs, "text": text, "route": route}

        return self._write(go, "AddLeader")

    @tool(category="drawing")
    def hatch_set_gradient(self, handle: str, color1: int, color2: int,
                           angle_deg: float = 0.0, gradient_name: str = "LINEAR") -> dict:
        """Set a two-colour gradient on an existing Hatch (falls back to SOLID colour 1 if unsupported)."""
        h = _h(handle)
        c1, c2 = color_index(color1), color_index(color2)
        ang = num(angle_deg, "angle_deg")

        def go(b: Binding) -> dict:
            hatch = self._by_handle(b, h)
            if "hatch" not in str(hatch.EntityName).lower():
                raise CadError("invalid_argument", f"{h} is not a hatch")
            self._tx_before_modify(hatch)
            res = self.ad.set_gradient(hatch, c1, c2, ang, gradient_name)
            self._update(hatch)
            return {"handle": h, "angle_deg": ang, "gradient_name": gradient_name.upper(), **res}

        return self._write(go, "hatch_set_gradient")

    @tool(category="drawing")
    def hatch_add_boundary(self, handle: str, boundary_handles: list[str], inner: bool = True) -> dict:
        """Add an inner island (inner=true) or outer boundary loop to an existing Hatch."""
        h = _h(handle)
        bhs = _hs(boundary_handles, "boundary_handles", 50)

        def go(b: Binding) -> dict:
            hatch = self._by_handle(b, h)
            if "hatch" not in str(hatch.EntityName).lower():
                raise CadError("invalid_argument", f"{h} is not a hatch")
            objs = [self._by_handle(b, bh) for bh in bhs]
            self._tx_before_modify(hatch)
            if inner:
                res = self.ad.hatch_inner_loop(b.doc, hatch, objs)
            else:
                self.ad.hatch_boundary(b.doc, hatch, objs, None)
                res = {"route": self.ad.profile.hatch_mode, "islands_applied": False}
            self._update(hatch)
            try:
                area = float(hatch.Area)
            except Exception:
                area = None
            return {"handle": h, "boundary_handles": bhs, "inner": bool(inner), "area": area, **res}

        return self._write(go, "hatch_add_boundary")

    @tool(category="drawing")
    def entity_create_wipeout(self, points: list[list[float]], layer: str | None = None) -> dict:
        """Create a wipeout masking polygon (AddWipeout | _WIPEOUT in advanced mode | SOLID background mask)."""
        if not isinstance(points, (list, tuple)) or len(points) < 3:
            raise CadError("invalid_argument", "wipeout needs at least 3 vertices")
        pts = [pt(p, f"points[{i}]") for i, p in enumerate(points)]
        if layer is not None:
            validate_layer_name(layer)

        def go(b: Binding) -> dict:
            ents, route = self.ad.add_wipeout(b.doc, self._space(b), pts, allow_advanced=self.settings.advanced_mode)
            hs = []
            for e in ents:
                self._tx_created(e)
                if layer:
                    self._apply_common(e, layer, None)
                self._update(e)
                hs.append(str(e.Handle))
            return {"handle": hs[0], "handles": hs, "vertices": len(pts), "route": route}

        return self._write(go, "entity_create_wipeout")

    @tool(category="drawing")
    def entity_create_revcloud(self, points: list[list[float]], arc_length: float = 15.0,
                               bulge: float = 0.52, closed: bool = True,
                               layer: str | None = None, color: int | None = None) -> dict:
        """Create a revision cloud LWPolyline with outward arc bulges (SetBulge + segment approximation fallback)."""
        if not isinstance(points, (list, tuple)) or len(points) < 2:
            raise CadError("invalid_argument", "revcloud needs at least 2 points")
        raw = [pt(p, f"points[{i}]")[:2] for i, p in enumerate(points)]
        al = positive(arc_length, "arc_length")
        bg = num(bulge, "bulge")
        if layer is not None:
            validate_layer_name(layer)
        if color is not None:
            color_index(color)
        # Subdivide edges into chord lengths ~ arc_length
        verts: list[tuple[float, float]] = []
        n = len(raw)
        count = n if (closed and n >= 3) else n - 1
        for i in range(count):
            a, b_pt = raw[i], raw[(i + 1) % n]
            d = math.hypot(b_pt[0] - a[0], b_pt[1] - a[1])
            steps = max(1, int(round(d / al)))
            for k in range(steps):
                t = k / steps
                verts.append((a[0] + (b_pt[0] - a[0]) * t, a[1] + (b_pt[1] - a[1]) * t))
        if not closed:
            verts.append(raw[-1])
        bulges = {i: bg for i in range(len(verts) if closed else len(verts) - 1)}

        def go(b: Binding) -> dict:
            pl, route = self.ad.add_bulged_polyline(self._space(b), verts, bulges, closed=bool(closed))
            self._tx_created(pl)
            self._apply_common(pl, layer, color)
            self._update(pl)
            info = self.entity_info(pl)
            info.update({"arcs": len(bulges), "closed": bool(closed), "route": route})
            return info

        return self._write(go, "entity_create_revcloud")

    @tool(category="construction")
    def construction_xline(self, point1: list[float], point2: list[float], ray: bool = False,
                           layer: str = CONSTRUCTION_LAYER, color: int | None = 8) -> dict:
        """Create an infinite construction line (XLINE) or half-line (ray=true) on the construction layer."""
        p1, p2 = pt(point1, "point1"), pt(point2, "point2")
        if math.hypot(p2[0] - p1[0], p2[1] - p1[1]) < 1e-9:
            raise CadError("invalid_argument", "point1 and point2 must differ")
        layer = validate_layer_name(layer)
        if color is not None:
            color_index(color)

        def go(b: Binding) -> dict:
            ent, route = self.ad.add_xline(self._space(b), p1, p2, ray=bool(ray))
            self._tx_created(ent)
            self._apply_common(ent, layer, color)
            self._update(ent)
            info = self.entity_info(ent)
            info.update({"ray": bool(ray), "route": route})
            return info

        return self._write(go, "construction_xline")

    @tool(category="construction")
    def construction_clear(self, layer: str = CONSTRUCTION_LAYER) -> dict:
        """Delete all construction lines/rays (and entities on the construction layer)."""
        layer = validate_layer_name(layer)

        def go(b: Binding) -> dict:
            removed: list[str] = []
            for e in list(self._model_entities(b)):
                en = str(getattr(e, "EntityName", "")).lower()
                if str(e.Layer).lower() == layer.lower() or en in ("acdbxline", "acdbray", "infiniteline", "ray"):
                    h = str(e.Handle)
                    self._delete(e)
                    removed.append(h)
            return {"layer": layer, "deleted_count": len(removed), "deleted": removed}

        return self._write(go, "construction_clear")

    # ------------------------------------------------------------------ 3D solids
    @tool(category="solid3d")
    def solid_box(self, origin: list[float], length: float, width: float, height: float,
                  layer: str | None = None, color: int | None = None) -> dict:
        """Create a 3D solid box (ModelSpace.AddBox)."""
        o = pt(origin, "origin")
        l_, w_, h_ = positive(length, "length"), positive(width, "width"), positive(height, "height")
        if layer is not None:
            validate_layer_name(layer)
        if color is not None:
            color_index(color)

        def go(b: Binding) -> dict:
            ent = self.ad.fallback("point_mode", lambda: self._space(b).AddBox(self.ad.point(o), l_, w_, h_))
            self._tx_created(ent)
            self._apply_common(ent, layer, color)
            self._update(ent)
            info = self.entity_info(ent)
            info.update({"length": l_, "width": w_, "height": h_})
            return info

        return self._write(go, "AddBox")

    @tool(category="solid3d")
    def solid_cylinder(self, center: list[float], radius: float, height: float,
                       layer: str | None = None, color: int | None = None) -> dict:
        """Create a 3D solid cylinder (ModelSpace.AddCylinder)."""
        c = pt(center, "center")
        r, h_ = positive(radius, "radius"), positive(height, "height")
        if layer is not None:
            validate_layer_name(layer)
        if color is not None:
            color_index(color)

        def go(b: Binding) -> dict:
            ent = self.ad.fallback("point_mode", lambda: self._space(b).AddCylinder(self.ad.point(c), r, h_))
            self._tx_created(ent)
            self._apply_common(ent, layer, color)
            self._update(ent)
            info = self.entity_info(ent)
            info.update({"radius": r, "height": h_})
            return info

        return self._write(go, "AddCylinder")

    @tool(category="solid3d")
    def solid_extrude(self, profile_handle: str, height: float, taper_angle_deg: float = 0.0,
                      layer: str | None = None, color: int | None = None) -> dict:
        """Extrude a closed profile entity into a 3D solid (ModelSpace.AddExtrudedSolid)."""
        ph = _h(profile_handle)
        h_ = num(height, "height")
        if h_ == 0:
            raise CadError("invalid_argument", "height must be non-zero")
        taper = num(taper_angle_deg, "taper_angle_deg")

        def go(b: Binding) -> dict:
            prof = self._by_handle(b, ph)
            space = self._space(b)
            reg, tmp_reg = self.ad.to_region(space, prof)
            try:
                ent = space.AddExtrudedSolid(reg, h_, self.ad.angle_out(taper))
            finally:
                if tmp_reg is not None:
                    try:
                        tmp_reg.Delete()
                    except Exception:
                        pass
            self._tx_created(ent)
            self._apply_common(ent, layer, color)
            self._update(ent)
            info = self.entity_info(ent)
            info.update({"profile": ph, "height": h_, "taper_angle_deg": taper})
            return info

        return self._write(go, "AddExtrudedSolid")

    @tool(category="solid3d")
    def solid_revolve(self, profile_handle: str, axis_point: list[float], axis_dir: list[float],
                      angle_deg: float = 360.0, layer: str | None = None, color: int | None = None) -> dict:
        """Revolve a closed profile entity around an axis into a 3D solid (ModelSpace.AddRevolvedSolid)."""
        ph = _h(profile_handle)
        ap, adir = pt(axis_point, "axis_point"), pt(axis_dir, "axis_dir")
        ang = positive(angle_deg, "angle_deg")
        if ang > 360.0:
            raise CadError("invalid_argument", "angle_deg must be in (0, 360]")

        def go(b: Binding) -> dict:
            prof = self._by_handle(b, ph)
            space = self._space(b)
            reg, tmp_reg = self.ad.to_region(space, prof)
            try:
                ent = self.ad.fallback(
                    "point_mode",
                    lambda: space.AddRevolvedSolid(reg, self.ad.point(ap), self.ad.vector(adir), self.ad.angle_out(ang)),
                )
            finally:
                if tmp_reg is not None:
                    try:
                        tmp_reg.Delete()
                    except Exception:
                        pass
            self._tx_created(ent)
            self._apply_common(ent, layer, color)
            self._update(ent)
            info = self.entity_info(ent)
            info.update({"profile": ph, "angle_deg": ang})
            return info

        return self._write(go, "AddRevolvedSolid")

    @tool(category="solid3d")
    def solid_boolean(self, target_handle: str, tool_handle: str, operation: str = "union") -> dict:
        """Combine two 3D solids via union, intersect or subtract (Solid3D.Boolean)."""
        th, oh = _h(target_handle), _h(tool_handle)
        op = str(operation).lower()
        if op not in SOLID_BOOLEAN_OPS:
            raise CadError("invalid_argument", f"operation must be one of {sorted(SOLID_BOOLEAN_OPS)}")

        def go(b: Binding) -> dict:
            t = self._by_handle(b, th)
            o = self._by_handle(b, oh)
            self._tx_before_modify(t)
            t.Boolean(SOLID_BOOLEAN_OPS[op], o)
            self._update(t)
            return {"handle": th, "tool_handle": oh, "operation": op}

        return self._write(go, "Solid3D.Boolean")

    # ------------------------------------------------------------------ boundaries (planar-face detection + advanced fallback)
    def _collect_segments(self, b: Binding, handles_list: list[str] | None = None,
                          layer: str | None = None) -> list[tuple[tuple[float, float], tuple[float, float]]]:
        ents = [self._by_handle(b, h) for h in handles_list] if handles_list else self._model_entities(b)
        segs: list[tuple[tuple[float, float], tuple[float, float]]] = []
        for e in ents:
            if layer and str(e.Layer).lower() != layer.lower():
                continue
            segs.extend(geom2.shape_segments(self.ad.shape(e)))
        return segs

    @tool(category="drawing")
    def boundary_trace(self, seed_point: list[float], layer: str | None = None,
                       create_polyline: bool = True, out_layer: str | None = None) -> dict:
        """Trace the minimal closed boundary polygon containing seed_point (planar face detection, _BOUNDARY fallback in advanced mode)."""
        sp = pt(seed_point, "seed_point")[:2]
        if out_layer is not None:
            validate_layer_name(out_layer)

        def go(b: Binding) -> dict:
            segs = self._collect_segments(b, None, layer)
            faces = geom2.find_planar_faces(segs)
            containing = [f for f in faces if geom2.point_in_polygon(sp, f)]
            if not containing:
                if self.settings.advanced_mode:
                    before = int(self._space(b).Count)
                    self.ad.send_command(b.doc, f"_BOUNDARY {sp[0]},{sp[1]} \n")
                    after = int(self._space(b).Count)
                    if after > before:
                        ent = self._space(b).Item(after - 1)
                        self._tx_created(ent)
                        return {"handle": str(ent.Handle), "route": "command"}
                raise CadError("not_found", f"no closed boundary encloses seed_point {list(sp)}")
            # pick smallest enclosing face
            best = min(containing, key=lambda f: abs(geom2.polygon_area(f)))
            area = abs(geom2.polygon_area(best))
            cx, cy = geom2.polygon_centroid(best)
            out: dict[str, Any] = {
                "vertices": [[p[0], p[1], 0.0] for p in best],
                "area": area,
                "centroid": [cx, cy, 0.0],
                "route": "planar_faces",
            }
            if create_polyline:
                pl = self._build(self._space(b), "polyline", {"points": [(p[0], p[1], 0.0) for p in best], "closed": True})
                self._tx_created(pl)
                self._apply_common(pl, out_layer or layer, None)
                self._update(pl)
                out["handle"] = str(pl.Handle)
            return out

        return self._write(go, "boundary_trace")

    @tool(category="drawing")
    def boundary_from_entities(self, handles: list[str], create_polylines: bool = True,
                               layer: str | None = None) -> dict:
        """Detect all closed planar boundary faces formed by the given entities and optionally create closed polylines."""
        hs = _hs(handles)
        if layer is not None:
            validate_layer_name(layer)

        def go(b: Binding) -> dict:
            segs = self._collect_segments(b, hs, None)
            faces = geom2.find_planar_faces(segs)
            if not faces:
                raise CadError("not_found", "the given entities do not enclose any closed boundary")
            out_faces = []
            created_hs = []
            for f in faces:
                area = abs(geom2.polygon_area(f))
                cx, cy = geom2.polygon_centroid(f)
                rec: dict[str, Any] = {"vertices": [[p[0], p[1], 0.0] for p in f], "area": area, "centroid": [cx, cy, 0.0]}
                if create_polylines:
                    pl = self._build(self._space(b), "polyline", {"points": [(p[0], p[1], 0.0) for p in f], "closed": True})
                    self._tx_created(pl)
                    self._apply_common(pl, layer, None)
                    self._update(pl)
                    rec["handle"] = str(pl.Handle)
                    created_hs.append(rec["handle"])
                out_faces.append(rec)
            return {"count": len(out_faces), "handles": created_hs, "boundaries": out_faces}

        return self._write(go, "boundary_from_entities")
