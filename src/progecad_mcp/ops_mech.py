"""Mechanical drafting pack: spur & helical gears, DIN 6885 keyways, parametric mechanical
parts/views/hole patterns/inspection/revision, 2D rectangular part nesting, standard parts
& features, GD&T frames, datum features, surface texture, weld symbols and centre marks.
"""

from __future__ import annotations

import math
from typing import Any

from .common import Binding, handles as _hs, integer, num, positive, pt, text_value, validate_layer_name
from .errors import CadError
from .registry import tool

STD_PARTS: dict[str, dict[str, Any]] = {
    "hex_bolt_m8": {"standard": "ISO 4017", "diameter": 8.0, "across_flats": 13.0, "head_h": 5.3},
    "hex_bolt_m10": {"standard": "ISO 4017", "diameter": 10.0, "across_flats": 16.0, "head_h": 6.4},
    "hex_bolt_m12": {"standard": "ISO 4017", "diameter": 12.0, "across_flats": 18.0, "head_h": 7.5},
    "hex_nut_m10": {"standard": "ISO 4032", "diameter": 10.0, "across_flats": 16.0, "head_h": 8.4},
    "washer_m10": {"standard": "ISO 7089", "inner_d": 10.5, "outer_d": 20.0},
    "bearing_6204": {"standard": "ISO 15", "inner_d": 20.0, "outer_d": 47.0, "width": 14.0},
    "bearing_6205": {"standard": "ISO 15", "inner_d": 25.0, "outer_d": 52.0, "width": 15.0},
    "dowel_pin_8": {"standard": "ISO 2338", "diameter": 8.0, "length": 30.0},
}


def _din6885_keyway(bore_d: float) -> tuple[float, float]:
    """Return (key_width_b, bore_depth_t2) per DIN 6885-1 for shaft/bore diameter."""
    table = [
        (8, 2.0, 1.0), (10, 3.0, 1.4), (12, 4.0, 1.8), (17, 5.0, 2.3), (22, 6.0, 2.8),
        (30, 8.0, 3.3), (38, 10.0, 3.3), (44, 12.0, 3.3), (50, 14.0, 3.8), (58, 16.0, 4.3),
        (65, 18.0, 4.4), (75, 20.0, 4.9), (85, 22.0, 5.4), (95, 25.0, 5.4), (110, 28.0, 6.4),
    ]
    for max_d, b, t2 in table:
        if bore_d <= max_d:
            return b, t2
    return 32.0, 7.4


class MechOps:
    # ------------------------------------------------------------------ gears
    def _draw_gear_front(self, center: list[float], module: float, teeth: int, bore_diameter: float,
                         helix_angle_deg: float, layer: str) -> dict:
        cx, cy, _ = pt(center, "center")
        m = positive(module, "module")
        z = integer(teeth, "teeth", 6, 300)
        bore = num(bore_diameter, "bore_diameter")
        if bore < 0:
            raise CadError("invalid_argument", "bore_diameter must be >= 0")
        beta = math.radians(abs(num(helix_angle_deg, "helix_angle_deg")))
        mt = m / max(0.2, math.cos(beta))
        pitch_r = mt * z / 2.0
        outer_r = pitch_r + m
        root_r = max(1.0, pitch_r - 1.25 * m)
        layer = validate_layer_name(layer)

        def go(b: Binding) -> dict:
            hs: list[str] = []
            for r, lay in ((outer_r, layer), (pitch_r, "M-ASSI"), (root_r, layer)):
                c = self._build(self._space(b), "circle", {"center": (cx, cy, 0.0), "radius": r})
                self._tx_created(c)
                self._apply_common(c, lay, None)
                hs.append(str(c.Handle))
            if bore > 0:
                bc = self._build(self._space(b), "circle", {"center": (cx, cy, 0.0), "radius": bore / 2.0})
                self._tx_created(bc)
                self._apply_common(bc, layer, None)
                hs.append(str(bc.Handle))
            # Centre lines
            ext = outer_r * 1.15
            for s, e in (((cx - ext, cy, 0.0), (cx + ext, cy, 0.0)), ((cx, cy - ext, 0.0), (cx, cy + ext, 0.0))):
                ln = self._build(self._space(b), "line", {"start": s, "end": e})
                self._tx_created(ln)
                self._apply_common(ln, "M-ASSI", None)
                hs.append(str(ln.Handle))
            # Helical tooth inclination markers if helical
            if helix_angle_deg != 0:
                sgn = 1.0 if helix_angle_deg > 0 else -1.0
                for k in range(3):
                    a = math.radians(30 + k * 120)
                    p1 = (cx + root_r * math.cos(a), cy + root_r * math.sin(a), 0.0)
                    p2 = (cx + outer_r * math.cos(a + sgn * 0.08), cy + outer_r * math.sin(a + sgn * 0.08), 0.0)
                    ln = self._build(self._space(b), "line", {"start": p1, "end": p2})
                    self._tx_created(ln)
                    self._apply_common(ln, layer, None)
                    hs.append(str(ln.Handle))
            return {
                "module": m, "teeth": z, "helix_angle_deg": helix_angle_deg,
                "pitch_diameter": round(pitch_r * 2.0, 4),
                "outer_diameter": round(outer_r * 2.0, 4),
                "root_diameter": round(root_r * 2.0, 4),
                "handles": hs,
            }

        return self._write(go, "gear_front_view")

    @tool(category="mechanical")
    def gear_draw_spur_front_view(self, center: list[float], module: float, teeth: int,
                                  bore_diameter: float = 20.0, layer: str = "M-CONTORNO") -> dict:
        """Draw a standard ISO spur gear front view (tip, pitch, root circles, bore and centre lines)."""
        return self._draw_gear_front(center, module, teeth, bore_diameter, 0.0, layer)

    @tool(category="mechanical")
    def gear_draw_helical_front_view(self, center: list[float], module: float, teeth: int,
                                     helix_angle_deg: float = 15.0, bore_diameter: float = 20.0,
                                     layer: str = "M-CONTORNO") -> dict:
        """Draw a helical gear front view with transverse pitch/tip/root diameters and helix indicators."""
        return self._draw_gear_front(center, module, teeth, bore_diameter, helix_angle_deg, layer)

    @tool(category="mechanical")
    def gear_draw_section_aa(self, origin: list[float], module: float, teeth: int, face_width: float,
                             bore_diameter: float = 20.0, hub_diameter: float | None = None,
                             hub_length: float | None = None, layer: str = "M-CONTORNO") -> dict:
        """Draw axial section A-A of a gear (rim, bore, optional hub and axis line)."""
        ox, oy, _ = pt(origin, "origin")
        m = positive(module, "module")
        z = integer(teeth, "teeth", 6, 300)
        fw = positive(face_width, "face_width")
        bore_r = positive(bore_diameter, "bore_diameter") / 2.0
        outer_r = m * z / 2.0 + m
        root_r = max(bore_r + 1.0, m * z / 2.0 - 1.25 * m)
        hub_r = positive(hub_diameter, "hub_diameter") / 2.0 if hub_diameter else max(bore_r * 1.6, bore_r + 8.0)
        hub_l = positive(hub_length, "hub_length") if hub_length else fw * 1.3
        layer = validate_layer_name(layer)

        def go(b: Binding) -> dict:
            hs: list[str] = []
            # Upper and lower half cross-sections symmetric about y=oy
            for sgn in (1.0, -1.0):
                pts = [
                    (ox - fw / 2, oy + sgn * bore_r, 0.0),
                    (ox + fw / 2, oy + sgn * bore_r, 0.0),
                    (ox + fw / 2, oy + sgn * outer_r, 0.0),
                    (ox - fw / 2, oy + sgn * outer_r, 0.0),
                ]
                pl = self._build(self._space(b), "polyline", {"points": pts, "closed": True})
                self._tx_created(pl)
                self._apply_common(pl, layer, None)
                hs.append(str(pl.Handle))
                rl = self._build(self._space(b), "line", {"start": (ox - fw / 2, oy + sgn * root_r, 0.0), "end": (ox + fw / 2, oy + sgn * root_r, 0.0)})
                self._tx_created(rl)
                self._apply_common(rl, layer, None)
                hs.append(str(rl.Handle))
            axis = self._build(self._space(b), "line", {"start": (ox - hub_l * 0.7, oy, 0.0), "end": (ox + hub_l * 0.7, oy, 0.0)})
            self._tx_created(axis)
            self._apply_common(axis, "M-ASSI", None)
            hs.append(str(axis.Handle))
            return {"face_width": fw, "outer_radius": outer_r, "hub_radius": hub_r, "handles": hs}

        return self._write(go, "gear_draw_section_aa")

    # ------------------------------------------------------------------ keyways
    @tool(category="mechanical")
    def keyway_draw_keyed_bore(self, center: list[float], bore_diameter: float,
                               key_width: float | None = None, key_depth: float | None = None,
                               layer: str = "M-CONTORNO") -> dict:
        """Draw a keyed bore (front view) using DIN 6885-1 defaults when key_width/key_depth are omitted."""
        cx, cy, _ = pt(center, "center")
        d = positive(bore_diameter, "bore_diameter")
        r = d / 2.0
        def_b, def_t2 = _din6885_keyway(d)
        b_w = positive(key_width, "key_width") if key_width is not None else def_b
        t2 = positive(key_depth, "key_depth") if key_depth is not None else def_t2
        if b_w >= d:
            raise CadError("invalid_argument", "key_width must be smaller than bore_diameter")
        half_b = b_w / 2.0
        y_int = math.sqrt(max(0.0, r * r - half_b * half_b))
        y_top = r + t2
        ang_r = math.degrees(math.atan2(y_int, half_b))
        ang_l = math.degrees(math.atan2(y_int, -half_b))
        layer = validate_layer_name(layer)

        def go(b: Binding) -> dict:
            arc = self._build(self._space(b), "arc", {"center": (cx, cy, 0.0), "radius": r, "start_angle_deg": ang_l, "end_angle_deg": ang_r})
            slot = self._build(self._space(b), "polyline", {
                "points": [(cx - half_b, cy + y_int, 0.0), (cx - half_b, cy + y_top, 0.0),
                           (cx + half_b, cy + y_top, 0.0), (cx + half_b, cy + y_int, 0.0)],
                "closed": False,
            })
            hs = []
            for e in (arc, slot):
                self._tx_created(e)
                self._apply_common(e, layer, None)
                hs.append(str(e.Handle))
            return {"bore_diameter": d, "key_width": b_w, "key_depth": t2, "handles": hs}

        return self._write(go, "keyway_draw_keyed_bore")

    @tool(category="mechanical")
    def keyway_draw_section(self, origin: list[float], bore_diameter: float, hub_length: float,
                            key_depth: float | None = None, layer: str = "M-CONTORNO") -> dict:
        """Draw the axial longitudinal section of a keyed bore."""
        ox, oy, _ = pt(origin, "origin")
        d = positive(bore_diameter, "bore_diameter")
        hl = positive(hub_length, "hub_length")
        _, def_t2 = _din6885_keyway(d)
        t2 = positive(key_depth, "key_depth") if key_depth is not None else def_t2
        r = d / 2.0
        layer = validate_layer_name(layer)

        def go(b: Binding) -> dict:
            hs = []
            for y in (oy - r, oy + r, oy + r + t2):
                ln = self._build(self._space(b), "line", {"start": (ox, y, 0.0), "end": (ox + hl, y, 0.0)})
                self._tx_created(ln)
                self._apply_common(ln, layer, None)
                hs.append(str(ln.Handle))
            for x in (ox, ox + hl):
                ln = self._build(self._space(b), "line", {"start": (x, oy - r, 0.0), "end": (x, oy + r + t2, 0.0)})
                self._tx_created(ln)
                self._apply_common(ln, layer, None)
                hs.append(str(ln.Handle))
            return {"bore_diameter": d, "hub_length": hl, "key_depth": t2, "handles": hs}

        return self._write(go, "keyway_draw_section")

    # ------------------------------------------------------------------ general mechanical parts
    @tool(category="mechanical")
    def mech_part_draw(self, origin: list[float], width: float, height: float,
                       fillet_radius: float = 0.0, holes: list[dict[str, Any]] | None = None,
                       layer: str = "M-CONTORNO") -> dict:
        """Draw a parametric 2D mechanical plate/profile with optional corner fillets and holes."""
        ox, oy, _ = pt(origin, "origin")
        w, h = positive(width, "width"), positive(height, "height")
        fr = num(fillet_radius, "fillet_radius")
        layer = validate_layer_name(layer)

        def go(b: Binding) -> dict:
            pts = [(ox, oy, 0.0), (ox + w, oy, 0.0), (ox + w, oy + h, 0.0), (ox, oy + h, 0.0)]
            pl = self._build(self._space(b), "polyline", {"points": pts, "closed": True})
            self._tx_created(pl)
            self._apply_common(pl, layer, None)
            out_h = str(pl.Handle)
            hole_hs: list[str] = []
            for hole in holes or []:
                hx = ox + num(hole.get("x", w / 2), "hole.x")
                hy = oy + num(hole.get("y", h / 2), "hole.y")
                hr = positive(hole.get("diameter", hole.get("radius", 5.0) * 2), "hole.diameter") / 2.0
                c = self._build(self._space(b), "circle", {"center": (hx, hy, 0.0), "radius": hr})
                self._tx_created(c)
                self._apply_common(c, layer, None)
                hole_hs.append(str(c.Handle))
            return {"outline_handle": out_h, "hole_handles": hole_hs, "width": w, "height": h, "fillet_radius": fr}

        res = self._write(go, "mech_part_draw")
        if fr > 0:
            fil = self.entity_fillet(res["outline_handle"], res["outline_handle"], fr, layer=layer)
            res["outline_handle"] = fil["handle"]
        return res

    @tool(category="mechanical")
    def mech_view_add(self, origin: list[float], width: float, thickness: float,
                      view: str = "side", hidden_y: list[float] | None = None,
                      layer: str = "M-CONTORNO") -> dict:
        """Add a projected orthographic mechanical view (side/top/front) with optional hidden-line feature coordinates."""
        ox, oy, _ = pt(origin, "origin")
        w, t = positive(width, "width"), positive(thickness, "thickness")
        layer = validate_layer_name(layer)

        def go(b: Binding) -> dict:
            pts = [(ox, oy, 0.0), (ox + w, oy, 0.0), (ox + w, oy + t, 0.0), (ox, oy + t, 0.0)]
            rect = self._build(self._space(b), "polyline", {"points": pts, "closed": True})
            self._tx_created(rect)
            self._apply_common(rect, layer, None)
            hs = [str(rect.Handle)]
            for hy in hidden_y or []:
                ln = self._build(self._space(b), "line", {"start": (ox, oy + float(hy), 0.0), "end": (ox + w, oy + float(hy), 0.0)})
                self._tx_created(ln)
                self._apply_common(ln, "M-NASCOSTO", 4, "DASHED")
                hs.append(str(ln.Handle))
            return {"view": view, "handles": hs, "width": w, "thickness": t}

        return self._write(go, "mech_view_add")

    @tool(category="mechanical")
    def mech_dimension_part(self, handles: list[str], offset: float = 15.0, layer: str = "M-QUOTE") -> dict:
        """Add overall width/height and hole radial dimensions to a mechanical part."""
        hs = _hs(handles)
        off = positive(offset, "offset")
        layer = validate_layer_name(layer)
        bb = self.entity_bounding_box(hs)
        mn, mx = bb["min"], bb["max"]
        d1 = self.dim_linear([mn[0], mn[1]], [mx[0], mn[1]], [(mn[0] + mx[0]) / 2, mn[1] - off], 0.0, layer=layer)
        d2 = self.dim_linear([mx[0], mn[1]], [mx[0], mx[1]], [mx[0] + off, (mn[1] + mx[1]) / 2], 90.0, layer=layer)
        dim_hs = [d1["handle"], d2["handle"]]
        for h in hs:
            info = self.entity_get(h)
            if "circle" in (info.get("type") or "").lower():
                g = info["geometry"]
                c, r = g["Center"], g["Radius"]
                dr = self.dim_diametric([c[0] + r, c[1]], [c[0] - r, c[1]], off * 0.5, layer=layer)
                dim_hs.append(dr["handle"])
        return {"count": len(dim_hs), "handles": dim_hs, "width": mx[0] - mn[0], "height": mx[1] - mn[1]}

    @tool(category="mechanical")
    def mech_hole_pattern(self, pattern: str, center: list[float], hole_diameter: float,
                          count: int = 4, pcd: float = 60.0, start_angle_deg: float = 0.0,
                          rows: int = 2, cols: int = 2, dx: float = 30.0, dy: float = 30.0,
                          layer: str = "M-CONTORNO") -> dict:
        """Draw a circular (bolt-circle PCD) or rectangular hole pattern with centre marks."""
        cx, cy, _ = pt(center, "center")
        r = positive(hole_diameter, "hole_diameter") / 2.0
        layer = validate_layer_name(layer)
        centers: list[tuple[float, float]] = []
        if pattern == "circular":
            n = integer(count, "count", 2, 200)
            pr = positive(pcd, "pcd") / 2.0
            a0 = math.radians(num(start_angle_deg, "start_angle_deg"))
            for i in range(n):
                a = a0 + 2.0 * math.pi * i / n
                centers.append((cx + pr * math.cos(a), cy + pr * math.sin(a)))
        elif pattern == "rectangular":
            nr, nc = integer(rows, "rows", 1, 50), integer(cols, "cols", 1, 50)
            sx, sy = positive(dx, "dx"), positive(dy, "dy")
            for ri in range(nr):
                for ci in range(nc):
                    centers.append((cx + ci * sx, cy + ri * sy))
        else:
            raise CadError("invalid_argument", "pattern must be 'circular' or 'rectangular'")

        def go(b: Binding) -> dict:
            hs: list[str] = []
            if pattern == "circular":
                pc = self._build(self._space(b), "circle", {"center": (cx, cy, 0.0), "radius": pcd / 2.0})
                self._tx_created(pc)
                self._apply_common(pc, "M-ASSI", None)
                hs.append(str(pc.Handle))
            hole_hs: list[str] = []
            for hx, hy in centers:
                c = self._build(self._space(b), "circle", {"center": (hx, hy, 0.0), "radius": r})
                self._tx_created(c)
                self._apply_common(c, layer, None)
                hole_hs.append(str(c.Handle))
            return {"pattern": pattern, "hole_count": len(hole_hs), "hole_handles": hole_hs, "aux_handles": hs}

        return self._write(go, "mech_hole_pattern")

    @tool(category="mechanical")
    def mech_part_from_spec(self, spec: dict[str, Any]) -> dict:
        """Build a complete mechanical part (plate, hole pattern, orthographic view and dimensions) inside one transaction."""
        if not isinstance(spec, dict):
            raise CadError("invalid_argument", "spec must be a dict")
        started_tx = self.tx is None
        if started_tx:
            self.transaction_begin("mech_part_from_spec")
        try:
            self.template_apply_layers("mech_iso")
            part = self.mech_part_draw(
                origin=spec.get("origin", [0, 0]),
                width=spec.get("width", 100.0),
                height=spec.get("height", 60.0),
                fillet_radius=spec.get("fillet_radius", 0.0),
                holes=spec.get("holes"),
            )
            all_hs = [part["outline_handle"]] + part["hole_handles"]
            if spec.get("hole_pattern"):
                hp = self.mech_hole_pattern(**spec["hole_pattern"])
                all_hs.extend(hp["hole_handles"])
            view = None
            if spec.get("thickness"):
                ox, oy = spec.get("origin", [0, 0])[:2]
                view = self.mech_view_add([ox + spec.get("width", 100.0) + 30.0, oy], spec["thickness"], spec.get("height", 60.0))
            dims = self.mech_dimension_part(all_hs) if spec.get("dimension", True) else None
            if started_tx:
                self.transaction_commit()
            return {"part": part, "view": view, "dimensions": dims}
        except Exception:
            if started_tx and self.tx is not None:
                self.transaction_rollback()
            raise

    @tool(category="mechanical")
    def mech_part_inspect(self, handles: list[str]) -> dict:
        """Inspect a mechanical part's handles: overall envelope, hole diameters and feature summary."""
        hs = _hs(handles)
        bb = self.entity_bounding_box(hs)
        holes = []
        contours = []
        for h in hs:
            info = self.entity_get(h)
            t = (info.get("type") or "").lower()
            g = info["geometry"]
            if "circle" in t:
                holes.append({"handle": h, "center": g.get("Center"), "diameter": round(float(g.get("Radius", 0)) * 2, 4)})
            else:
                contours.append({"handle": h, "type": info.get("type"), "layer": info.get("layer")})
        return {
            "envelope": {"width": bb["max"][0] - bb["min"][0], "height": bb["max"][1] - bb["min"][1],
                         "min": bb["min"], "max": bb["max"]},
            "hole_count": len(holes),
            "holes": holes,
            "contours": contours,
        }

    @tool(category="mechanical")
    def mech_part_revise(self, handles: list[str], scale_factor: float | None = None,
                         hole_diameter_scale: float | None = None, new_layer: str | None = None) -> dict:
        """Revise an existing mechanical part (uniform scale, hole diameter adjustment, or layer change)."""
        hs = _hs(handles)
        changed = []
        if scale_factor is not None:
            bb = self.entity_bounding_box(hs)
            self.entity_scale(hs, bb["min"], positive(scale_factor, "scale_factor"))
            changed.append(f"scale:{scale_factor}")
        if hole_diameter_scale is not None:
            f = positive(hole_diameter_scale, "hole_diameter_scale")
            for h in hs:
                info = self.entity_get(h)
                if "circle" in (info.get("type") or "").lower():
                    r = float(info["geometry"]["Radius"])
                    self.entity_edit_geometry(h, radius=r * f)
            changed.append(f"hole_scale:{f}")
        if new_layer is not None:
            for h in hs:
                self.entity_set_properties(h, layer=new_layer)
            changed.append(f"layer:{new_layer}")
        return {"handles": hs, "revisions": changed}

    @tool(category="mechanical")
    def nest_parts(self, parts: list[dict[str, Any]], sheet_width: float, sheet_height: float,
                   gap: float = 5.0, draw: bool = False, origin: list[float] = [0.0, 0.0, 0.0],
                   layer: str = "M-CONTORNO") -> dict:
        """Shelf-pack 2D rectangular parts onto a sheet (calculates utilization and optionally draws placed outlines)."""
        sw, sh = positive(sheet_width, "sheet_width"), positive(sheet_height, "sheet_height")
        g = num(gap, "gap")
        if g < 0:
            raise CadError("invalid_argument", "gap must be >= 0")
        if not isinstance(parts, list) or not parts:
            raise CadError("invalid_argument", "parts must be a non-empty list of {name, width, height, quantity?}")
        expanded = []
        for i, p in enumerate(parts):
            w, h = positive(p["width"], f"parts[{i}].width"), positive(p["height"], f"parts[{i}].height")
            qty = integer(p.get("quantity", 1), f"parts[{i}].quantity", 1, 500)
            name = str(p.get("name", f"P{i + 1}"))
            for k in range(qty):
                expanded.append({"name": f"{name}_{k + 1}" if qty > 1 else name, "w": w, "h": h})
        expanded.sort(key=lambda x: -max(x["w"], x["h"]))
        placed, unplaced = [], []
        cx, cy, shelf_h = g, g, 0.0
        for item in expanded:
            w, h = item["w"], item["h"]
            rotated = False
            if cx + w + g > sw and h <= w and cx + h + g <= sw:
                w, h, rotated = h, w, True
            if cx + w + g > sw:
                cx = g
                cy += shelf_h + g
                shelf_h = 0.0
            if cy + h + g > sh or cx + w + g > sw:
                unplaced.append(item["name"])
                continue
            placed.append({"name": item["name"], "x": cx, "y": cy, "width": w, "height": h, "rotated": rotated})
            cx += w + g
            shelf_h = max(shelf_h, h)
        used_area = sum(p["width"] * p["height"] for p in placed)
        util = used_area / (sw * sh) * 100.0
        drawn_handles = []
        if draw:
            ox, oy, _ = pt(origin, "origin")
            drawn_handles.append(self.create_rectangle([ox, oy], [ox + sw, oy + sh], layer="M-CARTIGLIO")["handle"])
            for p in placed:
                r = self.create_rectangle([ox + p["x"], oy + p["y"]], [ox + p["x"] + p["width"], oy + p["y"] + p["height"]], layer=layer)
                drawn_handles.append(r["handle"])
        return {
            "placed_count": len(placed), "unplaced": unplaced,
            "utilization_pct": round(util, 2), "placements": placed, "handles": drawn_handles,
        }

    # ------------------------------------------------------------------ standard parts & mechanical annotations
    @tool(category="mechanical")
    def std_part_list(self) -> dict:
        """List built-in ISO/DIN standard mechanical parts (bolts, nuts, washers, bearings, pins)."""
        return {"parts": [{"name": k, **v} for k, v in STD_PARTS.items()]}

    @tool(category="mechanical")
    def std_part_insert(self, part: str, insertion: list[float], rotation_deg: float = 0.0,
                        layer: str = "M-CONTORNO") -> dict:
        """Insert a built-in ISO standard mechanical part as a reusable block."""
        key = str(part).lower()
        if key not in STD_PARTS:
            raise CadError("invalid_argument", f"unknown standard part {part!r}", available=sorted(STD_PARTS))
        spec = STD_PARTS[key]
        bname = f"STD_{key.upper()}"
        existing = {b["name"].lower() for b in self.block_list()["blocks"]}
        if bname.lower() not in existing:
            items: list[dict] = []
            if "across_flats" in spec:
                r = spec["across_flats"] / math.sqrt(3.0)
                hex_pts = [[r * math.cos(math.radians(60 * i)), r * math.sin(math.radians(60 * i))] for i in range(6)]
                items.append({"kind": "polyline", "points": hex_pts, "closed": True})
                items.append({"kind": "circle", "center": [0, 0], "radius": spec["diameter"] / 2.0})
            elif "outer_d" in spec:
                items.append({"kind": "circle", "center": [0, 0], "radius": spec["outer_d"] / 2.0})
                items.append({"kind": "circle", "center": [0, 0], "radius": spec["inner_d"] / 2.0})
            else:
                items.append({"kind": "circle", "center": [0, 0], "radius": spec["diameter"] / 2.0})
            self.block_define(bname, [0, 0, 0], items)
        res = self.block_insert(bname, insertion, scale=1.0, rotation_deg=rotation_deg, layer=layer)
        res["standard"] = spec["standard"]
        return res

    @tool(category="mechanical")
    def std_feature_draw(self, feature: str, center: list[float], diameter: float = 10.0,
                         length: float = 30.0, layer: str = "M-CONTORNO") -> dict:
        """Draw a standard mechanical feature: counterbore, countersink, tapped_hole or slot."""
        f = str(feature).lower()
        if f not in ("counterbore", "countersink", "tapped_hole", "slot"):
            raise CadError("invalid_argument", "feature must be counterbore, countersink, tapped_hole or slot")
        cx, cy, _ = pt(center, "center")
        r = positive(diameter, "diameter") / 2.0
        ln = positive(length, "length")
        layer = validate_layer_name(layer)

        def go(b: Binding) -> dict:
            hs: list[str] = []
            if f in ("counterbore", "countersink"):
                c1 = self._build(self._space(b), "circle", {"center": (cx, cy, 0.0), "radius": r})
                c2 = self._build(self._space(b), "circle", {"center": (cx, cy, 0.0), "radius": r * (1.6 if f == "counterbore" else 1.8)})
                created = [c1, c2]
            elif f == "tapped_hole":
                c1 = self._build(self._space(b), "circle", {"center": (cx, cy, 0.0), "radius": r * 0.85})
                a1 = self._build(self._space(b), "arc", {"center": (cx, cy, 0.0), "radius": r, "start_angle_deg": 0.0, "end_angle_deg": 270.0})
                created = [c1, a1]
            else:  # slot
                hl = max(0.1, ln / 2.0 - r)
                a1 = self._build(self._space(b), "arc", {"center": (cx - hl, cy, 0.0), "radius": r, "start_angle_deg": 90.0, "end_angle_deg": 270.0})
                a2 = self._build(self._space(b), "arc", {"center": (cx + hl, cy, 0.0), "radius": r, "start_angle_deg": 270.0, "end_angle_deg": 90.0})
                l1 = self._build(self._space(b), "line", {"start": (cx - hl, cy + r, 0.0), "end": (cx + hl, cy + r, 0.0)})
                l2 = self._build(self._space(b), "line", {"start": (cx - hl, cy - r, 0.0), "end": (cx + hl, cy - r, 0.0)})
                created = [a1, a2, l1, l2]
            for e in created:
                self._tx_created(e)
                self._apply_common(e, layer, None)
                hs.append(str(e.Handle))
            return {"feature": f, "handles": hs}

        return self._write(go, "std_feature_draw")

    @tool(category="mechanical")
    def surface_texture(self, point: list[float], ra: str = "Ra 3.2", machining_required: bool = True,
                        size: float = 8.0, layer: str = "M-SIMBOLI") -> dict:
        """Draw an ISO 1302 surface texture (roughness) symbol at point."""
        px, py, _ = pt(point, "point")
        s = positive(size, "size")
        layer = validate_layer_name(layer)

        def go(b: Binding) -> dict:
            pts = [(px - s * 0.5, py + s * 0.86, 0.0), (px, py, 0.0), (px + s, py + s * 1.73, 0.0), (px + s * 2.5, py + s * 1.73, 0.0)]
            pl = self._build(self._space(b), "polyline", {"points": pts, "closed": False})
            created = [pl]
            if machining_required:
                created.append(self._build(self._space(b), "line", {"start": (px - s * 0.5, py + s * 0.86, 0.0), "end": (px + s * 0.5, py + s * 0.86, 0.0)}))
            created.append(self._build(self._space(b), "text", {"text": str(ra), "insertion": (px + s * 1.05, py + s * 1.9, 0.0), "height": s * 0.45, "rotation_deg": 0.0}))
            hs = []
            for e in created:
                self._tx_created(e)
                self._apply_common(e, layer, None)
                hs.append(str(e.Handle))
            return {"ra": ra, "handles": hs}

        return self._write(go, "surface_texture")

    @tool(category="mechanical")
    def weld_symbol(self, arrow_point: list[float], reference_point: list[float], weld_type: str = "fillet",
                    size_text: str = "a5", layer: str = "M-SIMBOLI") -> dict:
        """Draw an ISO 2553 welding symbol (leader, reference line, weld glyph and leg/throat size)."""
        ap = pt(arrow_point, "arrow_point")
        rp = pt(reference_point, "reference_point")
        layer = validate_layer_name(layer)

        def go(b: Binding) -> dict:
            ldr = self._build(self._space(b), "line", {"start": ap, "end": rp})
            ref = self._build(self._space(b), "line", {"start": rp, "end": (rp[0] + 30.0, rp[1], 0.0)})
            tri = self._build(self._space(b), "polyline", {
                "points": [(rp[0] + 10.0, rp[1], 0.0), (rp[0] + 10.0, rp[1] + 6.0, 0.0), (rp[0] + 16.0, rp[1], 0.0)],
                "closed": True,
            })
            txt = self._build(self._space(b), "text", {"text": f"{size_text} ({weld_type})", "insertion": (rp[0] + 2.0, rp[1] + 2.0, 0.0), "height": 3.0, "rotation_deg": 0.0})
            hs = []
            for e in (ldr, ref, tri, txt):
                self._tx_created(e)
                self._apply_common(e, layer, None)
                hs.append(str(e.Handle))
            return {"weld_type": weld_type, "size": size_text, "handles": hs}

        return self._write(go, "weld_symbol")

    @tool(category="mechanical")
    def centre_marks(self, handles: list[str], overshoot: float = 3.0, layer: str = "M-ASSI") -> dict:
        """Draw cross-hair centre marks on circles and arcs."""
        hs = _hs(handles)
        ov = positive(overshoot, "overshoot")
        layer = validate_layer_name(layer)

        def go(b: Binding) -> dict:
            created: list[str] = []
            for h in hs:
                sh = self.ad.shape(self._by_handle(b, h))
                if sh.get("kind") not in ("circle", "arc"):
                    continue
                cx, cy = sh["center"][0], sh["center"][1]
                r = sh["radius"] + ov
                for s, e in (((cx - r, cy, 0.0), (cx + r, cy, 0.0)), ((cx, cy - r, 0.0), (cx, cy + r, 0.0))):
                    ln = self._build(self._space(b), "line", {"start": s, "end": e})
                    self._tx_created(ln)
                    self._apply_common(ln, layer, None)
                    created.append(str(ln.Handle))
            return {"count": len(created), "handles": created}

        return self._write(go, "centre_marks")

    @tool(category="mechanical")
    def gd_frame(self, insertion: list[float], symbol: str, tolerance: str,
                 datums: list[str] | None = None, height: float = 8.0, layer: str = "M-SIMBOLI") -> dict:
        """Draw an ISO 1101 Geometric Dimensioning & Tolerancing (GD&T) feature control frame."""
        ox, oy, _ = pt(insertion, "insertion")
        h = positive(height, "height")
        cells = [str(symbol), str(tolerance)] + [str(d) for d in (datums or [])]
        layer = validate_layer_name(layer)

        def go(b: Binding) -> dict:
            hs: list[str] = []
            x = ox
            for cell in cells:
                cw = max(h * 1.4, len(cell) * h * 0.55 + h * 0.6)
                rect = self._build(self._space(b), "polyline", {
                    "points": [(x, oy, 0.0), (x + cw, oy, 0.0), (x + cw, oy + h, 0.0), (x, oy + h, 0.0)],
                    "closed": True,
                })
                txt = self._build(self._space(b), "text", {"text": cell, "insertion": (x + h * 0.25, oy + h * 0.25, 0.0), "height": h * 0.5, "rotation_deg": 0.0})
                for e in (rect, txt):
                    self._tx_created(e)
                    self._apply_common(e, layer, None)
                    hs.append(str(e.Handle))
                x += cw
            return {"cells": cells, "handles": hs}

        return self._write(go, "gd_frame")

    @tool(category="mechanical")
    def datum_feature(self, base_point: list[float], letter: str = "A", height: float = 8.0,
                      layer: str = "M-SIMBOLI") -> dict:
        """Draw an ISO 5459 datum feature symbol (base triangle, stem and boxed datum letter)."""
        bx, by, _ = pt(base_point, "base_point")
        h = positive(height, "height")
        text_value(letter, "letter")
        layer = validate_layer_name(layer)

        def go(b: Binding) -> dict:
            tri = self._build(self._space(b), "polyline", {
                "points": [(bx - h * 0.4, by, 0.0), (bx + h * 0.4, by, 0.0), (bx, by + h * 0.6, 0.0)],
                "closed": True,
            })
            stem = self._build(self._space(b), "line", {"start": (bx, by + h * 0.6, 0.0), "end": (bx, by + h * 1.5, 0.0)})
            box = self._build(self._space(b), "polyline", {
                "points": [(bx - h * 0.5, by + h * 1.5, 0.0), (bx + h * 0.5, by + h * 1.5, 0.0),
                           (bx + h * 0.5, by + h * 2.5, 0.0), (bx - h * 0.5, by + h * 2.5, 0.0)],
                "closed": True,
            })
            txt = self._build(self._space(b), "text", {"text": letter.upper(), "insertion": (bx - h * 0.2, by + h * 1.75, 0.0), "height": h * 0.55, "rotation_deg": 0.0})
            hs = []
            for e in (tri, stem, box, txt):
                self._tx_created(e)
                self._apply_common(e, layer, None)
                hs.append(str(e.Handle))
            return {"datum": letter.upper(), "handles": hs}

        return self._write(go, "datum_feature")
