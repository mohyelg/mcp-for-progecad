"""Architecture drafting pack (Italian/European architectural drafting conventions).

Tools: arch_wall, arch_opening, arch_stair, arch_dimension_chains, arch_room,
arch_rooms_detect, arch_schedule, arch_catalogue_list, arch_catalogue_insert,
arch_grid, arch_symbol, arch_plan_from_spec.
"""

from __future__ import annotations

import math
from typing import Any

from . import geom2
from . import geometry as geo
from .common import Binding, color_index, integer, num, positive, pt, validate_layer_name
from .errors import CadError
from .registry import tool

ARCH_CATALOGUE: dict[str, dict[str, Any]] = {
    "door": {"category": "openings", "default_w": 90.0, "default_d": 90.0, "label": "Porta battente"},
    "window": {"category": "openings", "default_w": 120.0, "default_d": 30.0, "label": "Finestra"},
    "wc": {"category": "sanitary", "default_w": 40.0, "default_d": 60.0, "label": "WC"},
    "washbasin": {"category": "sanitary", "default_w": 60.0, "default_d": 48.0, "label": "Lavabo"},
    "bidet": {"category": "sanitary", "default_w": 38.0, "default_d": 56.0, "label": "Bidet"},
    "shower": {"category": "sanitary", "default_w": 90.0, "default_d": 90.0, "label": "Piatto doccia"},
    "bath": {"category": "sanitary", "default_w": 170.0, "default_d": 75.0, "label": "Vasca da bagno"},
    "bed": {"category": "furniture", "default_w": 160.0, "default_d": 200.0, "label": "Letto matrimoniale"},
    "table": {"category": "furniture", "default_w": 160.0, "default_d": 90.0, "label": "Tavolo"},
    "chair": {"category": "furniture", "default_w": 45.0, "default_d": 45.0, "label": "Sedia"},
    "kitchen": {"category": "furniture", "default_w": 240.0, "default_d": 60.0, "label": "Blocco cucina"},
}


def _catalogue_items(kind: str, w: float, d: float) -> list[dict]:
    if kind == "door":
        return [
            {"kind": "line", "start": [0, 0], "end": [0, w]},
            {"kind": "arc", "center": [0, 0], "radius": w, "start_angle_deg": 0, "end_angle_deg": 90},
            {"kind": "attribute", "tag": "CODICE", "prompt": "Codice porta", "default": "P1", "insertion": [w * 0.25, w * 0.25], "height": max(3.0, w * 0.12)},
            {"kind": "attribute", "tag": "LARGHEZZA", "prompt": "Larghezza", "default": f"{int(round(w))}", "insertion": [w * 0.25, w * 0.08], "height": max(2.5, w * 0.09)},
        ]
    if kind == "window":
        return [
            {"kind": "rectangle", "corner1": [0, 0], "corner2": [w, d]},
            {"kind": "line", "start": [0, d * 0.45], "end": [w, d * 0.45]},
            {"kind": "line", "start": [0, d * 0.55], "end": [w, d * 0.55]},
            {"kind": "attribute", "tag": "CODICE", "prompt": "Codice finestra", "default": "F1", "insertion": [w * 0.35, d * 0.65], "height": max(3.0, d * 0.25)},
        ]
    if kind == "wc":
        return [
            {"kind": "rectangle", "corner1": [0, 0], "corner2": [w, d * 0.28]},
            {"kind": "circle", "center": [w * 0.5, d * 0.62], "radius": min(w * 0.42, d * 0.36)},
        ]
    if kind == "washbasin":
        return [
            {"kind": "rectangle", "corner1": [0, 0], "corner2": [w, d]},
            {"kind": "circle", "center": [w * 0.5, d * 0.55], "radius": min(w, d) * 0.3},
            {"kind": "circle", "center": [w * 0.5, d * 0.5], "radius": min(w, d) * 0.05},
        ]
    if kind == "bidet":
        return [
            {"kind": "rectangle", "corner1": [0, 0], "corner2": [w, d * 0.25]},
            {"kind": "circle", "center": [w * 0.5, d * 0.6], "radius": min(w * 0.4, d * 0.34)},
        ]
    if kind == "shower":
        return [
            {"kind": "rectangle", "corner1": [0, 0], "corner2": [w, d]},
            {"kind": "line", "start": [0, 0], "end": [w, d]},
            {"kind": "line", "start": [w, 0], "end": [0, d]},
            {"kind": "circle", "center": [w * 0.5, d * 0.5], "radius": min(w, d) * 0.06},
        ]
    if kind == "bath":
        m = min(w, d) * 0.1
        return [
            {"kind": "rectangle", "corner1": [0, 0], "corner2": [w, d]},
            {"kind": "rectangle", "corner1": [m, m], "corner2": [w - m, d - m]},
            {"kind": "circle", "center": [m * 2.2, d * 0.5], "radius": m * 0.35},
        ]
    if kind == "bed":
        return [
            {"kind": "rectangle", "corner1": [0, 0], "corner2": [w, d]},
            {"kind": "rectangle", "corner1": [w * 0.06, d * 0.05], "corner2": [w * 0.47, d * 0.22]},
            {"kind": "rectangle", "corner1": [w * 0.53, d * 0.05], "corner2": [w * 0.94, d * 0.22]},
            {"kind": "line", "start": [0, d * 0.3], "end": [w, d * 0.3]},
        ]
    if kind == "kitchen":
        return [
            {"kind": "rectangle", "corner1": [0, 0], "corner2": [w, d]},
            {"kind": "rectangle", "corner1": [w * 0.08, d * 0.15], "corner2": [w * 0.32, d * 0.85]},
            {"kind": "circle", "center": [w * 0.62, d * 0.35], "radius": d * 0.14},
            {"kind": "circle", "center": [w * 0.62, d * 0.7], "radius": d * 0.12},
            {"kind": "circle", "center": [w * 0.78, d * 0.35], "radius": d * 0.12},
            {"kind": "circle", "center": [w * 0.78, d * 0.7], "radius": d * 0.14},
        ]
    # table, chair
    return [{"kind": "rectangle", "corner1": [0, 0], "corner2": [w, d]}]


class ArchOps:
    @tool(category="architecture")
    def arch_wall(self, points: list[list[float]], thickness: float = 30.0, closed: bool = False,
                  layer: str = "A-MURI", color: int | None = None) -> dict:
        """Draw walls as mitred pairs of LINEs per segment so openings can split them cleanly."""
        if not isinstance(points, (list, tuple)) or len(points) < 2:
            raise CadError("invalid_argument", "wall needs at least 2 centreline points")
        pts = [pt(p, f"points[{i}]")[:2] for i, p in enumerate(points)]
        th = positive(thickness, "thickness")
        half = th / 2.0
        layer = validate_layer_name(layer)
        if color is not None:
            color_index(color)

        segs = [(pts[i], pts[i + 1]) for i in range(len(pts) - 1)]
        if closed and len(pts) >= 3:
            segs.append((pts[-1], pts[0]))
        # Offset left (+n) and right (-n) lines for every segment, then mitre adjacent joints
        left_raw, right_raw = [], []
        for a, b_pt in segs:
            dx, dy = b_pt[0] - a[0], b_pt[1] - a[1]
            ln = math.hypot(dx, dy)
            if ln < 1e-6:
                raise CadError("invalid_argument", "zero-length wall segment")
            nx, ny = -dy / ln * half, dx / ln * half
            left_raw.append([(a[0] + nx, a[1] + ny), (b_pt[0] + nx, b_pt[1] + ny)])
            right_raw.append([(a[0] - nx, a[1] - ny), (b_pt[0] - nx, b_pt[1] - ny)])

        n = len(segs)
        joints = range(n) if closed else range(n - 1)
        for i in joints:
            j = (i + 1) % n
            for side in (left_raw, right_raw):
                ix = geo.line_line(side[i][0], side[i][1], side[j][0], side[j][1])
                if ix is not None:
                    # Guard against extreme sharp-angle mitre spikes
                    if math.hypot(ix[0] - side[i][1][0], ix[1] - side[i][1][1]) <= th * 5.0:
                        side[i][1] = ix
                        side[j][0] = ix

        def go(b: Binding) -> dict:
            pairs = []
            handles_all: list[str] = []
            for i in range(n):
                l_ent = self._build(self._space(b), "line", {
                    "start": (left_raw[i][0][0], left_raw[i][0][1], 0.0),
                    "end": (left_raw[i][1][0], left_raw[i][1][1], 0.0),
                })
                r_ent = self._build(self._space(b), "line", {
                    "start": (right_raw[i][0][0], right_raw[i][0][1], 0.0),
                    "end": (right_raw[i][1][0], right_raw[i][1][1], 0.0),
                })
                for e in (l_ent, r_ent):
                    self._tx_created(e)
                    self._apply_common(e, layer, color)
                    self._update(e)
                    handles_all.append(str(e.Handle))
                pairs.append({"left": str(l_ent.Handle), "right": str(r_ent.Handle)})
            if not closed:
                # End caps
                for p1, p2 in ((left_raw[0][0], right_raw[0][0]), (left_raw[-1][1], right_raw[-1][1])):
                    cap = self._build(self._space(b), "line", {"start": (p1[0], p1[1], 0.0), "end": (p2[0], p2[1], 0.0)})
                    self._tx_created(cap)
                    self._apply_common(cap, layer, color)
                    handles_all.append(str(cap.Handle))
            return {"segments": n, "thickness": th, "pairs": pairs, "handles": handles_all, "layer": layer}

        return self._write(go, "arch_wall")

    @tool(category="architecture")
    def arch_opening(self, wall_line1: str, wall_line2: str, offset_along: float, width: float,
                     kind: str = "door", code: str = "P1", layer: str | None = None) -> dict:
        """Cut an opening (door or window) across two parallel wall lines, add jambs and insert the opening block."""
        if kind not in ("door", "window"):
            raise CadError("invalid_argument", "kind must be 'door' or 'window'")
        off = positive(offset_along, "offset_along")
        w = positive(width, "width")
        open_layer = validate_layer_name(layer or ("A-PORTE" if kind == "door" else "A-FINESTRE"))

        def go(b: Binding) -> dict:
            e1, s1, n1 = self._line(b, wall_line1)
            e2, s2, n2 = self._line(b, wall_line2)
            dx, dy = n1[0] - s1[0], n1[1] - s1[1]
            ln = math.hypot(dx, dy)
            if off + w >= ln - 1e-3:
                raise CadError("invalid_argument", f"opening ({off}+{w}) exceeds wall length {ln:.2f}")
            ux, uy = dx / ln, dy / ln
            # Cut points along wall_line1 and projected onto wall_line2
            p1a = (s1[0] + ux * off, s1[1] + uy * off, 0.0)
            p1b = (s1[0] + ux * (off + w), s1[1] + uy * (off + w), 0.0)
            # Align wall_line2 direction with wall_line1
            d2x, d2y = n2[0] - s2[0], n2[1] - s2[1]
            if d2x * ux + d2y * uy < 0:
                s2, n2 = n2, s2
            p2a = (s2[0] + ux * off, s2[1] + uy * off, 0.0)
            p2b = (s2[0] + ux * (off + w), s2[1] + uy * (off + w), 0.0)
            wall_thick = math.hypot(p2a[0] - p1a[0], p2a[1] - p1a[1]) or 30.0
            wall_layer = str(e1.Layer)

            new_wall_hs = []
            for e, s, en, pa, pb in ((e1, s1, n1, p1a, p1b), (e2, s2, n2, p2a, p2b)):
                self._tx_before_modify(e)
                sec = e.Copy()
                self._tx_created(sec)
                self._set_end(e, "start", [s[0], s[1], 0.0])
                self._set_end(e, "end", list(pa))
                self._set_end(sec, "start", list(pb))
                self._set_end(sec, "end", [en[0], en[1], 0.0])
                self._update(e)
                self._update(sec)
                new_wall_hs.append(str(sec.Handle))

            # Jambs closing the cut ends
            jamb_hs = []
            for ja, jb in ((p1a, p2a), (p1b, p2b)):
                j = self._build(self._space(b), "line", {"start": ja, "end": jb})
                self._tx_created(j)
                self._apply_common(j, wall_layer, None)
                jamb_hs.append(str(j.Handle))

            # Define and insert opening block
            bname = f"ARCH_{kind.upper()}_{int(round(w))}_{int(round(wall_thick))}"
            try:
                existing_blk = b.doc.Blocks.Item(bname)
            except Exception:
                existing_blk = None
            if existing_blk is None:
                blk = b.doc.Blocks.Add(self.ad.point((0, 0, 0)), bname)
                self._tx_note("blocks_created", bname)
                from .parsing import parse
                for it in _catalogue_items(kind, w, wall_thick):
                    raw = {k: v for k, v in it.items() if k != "kind"}
                    self._build(blk, it["kind"], parse(it["kind"], raw))
            rot_deg = math.degrees(math.atan2(uy, ux))
            ins = self._space(b).InsertBlock(self.ad.point(p1a), bname, 1.0, 1.0, 1.0, self.ad.angle_out(rot_deg))
            self._tx_created(ins)
            self._apply_common(ins, open_layer, None)
            self._set_attrs(ins, {"CODICE": str(code)})
            self._update(ins)
            return {
                "opening_handle": str(ins.Handle),
                "block": bname,
                "kind": kind,
                "code": code,
                "width": w,
                "wall_thickness": round(wall_thick, 3),
                "jamb_handles": jamb_hs,
                "split_wall_handles": new_wall_hs,
            }

        return self._write(go, "arch_opening")

    @tool(category="architecture")
    def arch_stair(self, origin: list[float], total_rise_cm: float, width_cm: float = 120.0,
                   riser_cm: float = 17.0, tread_cm: float = 29.0, direction_deg: float = 0.0,
                   layer: str = "A-SCALE") -> dict:
        """Draw a stair flight (treads, outline, walking arrow) and verify Blondel's formula (2a+p in 62..64 cm)."""
        ox, oy, _ = pt(origin, "origin")
        tot_h = positive(total_rise_cm, "total_rise_cm")
        w = positive(width_cm, "width_cm")
        a = positive(riser_cm, "riser_cm")
        p = positive(tread_cm, "tread_cm")
        ang = math.radians(num(direction_deg, "direction_deg"))
        layer = validate_layer_name(layer)
        n_risers = max(2, int(round(tot_h / a)))
        actual_a = tot_h / n_risers
        n_treads = n_risers - 1
        blondel = 2.0 * actual_a + p
        blondel_ok = 62.0 <= blondel <= 64.0
        ca, sa = math.cos(ang), math.sin(ang)

        def xf(lx: float, ly: float) -> tuple[float, float, float]:
            return (ox + lx * ca - ly * sa, oy + lx * sa + ly * ca, 0.0)

        run_len = n_treads * p

        def go(b: Binding) -> dict:
            hs: list[str] = []
            # Outline
            corners = [xf(0, 0), xf(run_len, 0), xf(run_len, w), xf(0, w)]
            outl = self._build(self._space(b), "polyline", {"points": corners, "closed": True})
            self._tx_created(outl)
            self._apply_common(outl, layer, None)
            hs.append(str(outl.Handle))
            # Treads
            for i in range(1, n_treads):
                ln = self._build(self._space(b), "line", {"start": xf(i * p, 0), "end": xf(i * p, w)})
                self._tx_created(ln)
                self._apply_common(ln, layer, None)
                hs.append(str(ln.Handle))
            # Walking line + arrow
            wl = self._build(self._space(b), "line", {"start": xf(0, w / 2), "end": xf(run_len, w / 2)})
            self._tx_created(wl)
            self._apply_common(wl, layer, None)
            hs.append(str(wl.Handle))
            tip = xf(run_len, w / 2)
            for sgn in (-1, 1):
                arr = self._build(self._space(b), "line", {"start": tip, "end": xf(run_len - p * 0.6, w / 2 + sgn * w * 0.18)})
                self._tx_created(arr)
                self._apply_common(arr, layer, None)
                hs.append(str(arr.Handle))
            return {
                "risers": n_risers, "treads": n_treads,
                "riser_cm": round(actual_a, 3), "tread_cm": p, "run_length_cm": round(run_len, 3),
                "blondel_cm": round(blondel, 3), "blondel_ok": blondel_ok,
                "handles": hs,
            }

        return self._write(go, "arch_stair")

    @tool(category="architecture")
    def arch_dimension_chains(self, points: list[list[float]], offset: float = 40.0,
                              include_overall: bool = True, layer: str = "A-QUOTE") -> dict:
        """Create a continuous architectural dimension chain along points plus an optional overall dimension."""
        if not isinstance(points, (list, tuple)) or len(points) < 2:
            raise CadError("invalid_argument", "dimension chain needs at least 2 points")
        pts = [pt(p, f"points[{i}]") for i, p in enumerate(points)]
        off = num(offset, "offset")
        layer = validate_layer_name(layer)

        def go(b: Binding) -> dict:
            hs: list[str] = []
            for i in range(len(pts) - 1):
                p1, p2 = pts[i], pts[i + 1]
                dx, dy = p2[0] - p1[0], p2[1] - p1[1]
                ln = math.hypot(dx, dy)
                if ln < 1e-6:
                    continue
                nx, ny = -dy / ln * off, dx / ln * off
                tl = ((p1[0] + p2[0]) / 2 + nx, (p1[1] + p2[1]) / 2 + ny, 0.0)
                d = self._build(self._space(b), "dim_aligned", {"p1": p1, "p2": p2, "text_location": tl})
                self._tx_created(d)
                self._apply_common(d, layer, None)
                hs.append(str(d.Handle))
            if include_overall and len(pts) > 2:
                p1, p2 = pts[0], pts[-1]
                dx, dy = p2[0] - p1[0], p2[1] - p1[1]
                ln = math.hypot(dx, dy) or 1.0
                nx, ny = -dy / ln * (off * 1.8), dx / ln * (off * 1.8)
                tl = ((p1[0] + p2[0]) / 2 + nx, (p1[1] + p2[1]) / 2 + ny, 0.0)
                d = self._build(self._space(b), "dim_aligned", {"p1": p1, "p2": p2, "text_location": tl})
                self._tx_created(d)
                self._apply_common(d, layer, None)
                hs.append(str(d.Handle))
            return {"count": len(hs), "handles": hs, "layer": layer}

        return self._write(go, "arch_dimension_chains")

    @tool(category="architecture")
    def arch_room(self, name: str, points: list[list[float]], unit_to_m: float = 0.01,
                  hatch_pattern: str | None = None, text_height: float = 15.0,
                  layer: str = "A-TESTI") -> dict:
        """Draw a room boundary polyline, area label in m² (e.g. unit_to_m=0.01 for cm drawings) and optional floor hatch."""
        if not isinstance(points, (list, tuple)) or len(points) < 3:
            raise CadError("invalid_argument", "room polygon needs at least 3 vertices")
        poly = [pt(p, f"points[{i}]")[:2] for i, p in enumerate(points)]
        scale_m = positive(unit_to_m, "unit_to_m")
        th = positive(text_height, "text_height")
        layer = validate_layer_name(layer)
        area_raw = abs(geom2.polygon_area(poly))
        area_m2 = area_raw * (scale_m ** 2)
        cx, cy = geom2.polygon_centroid(poly)

        def go(b: Binding) -> dict:
            pl = self._build(self._space(b), "polyline", {"points": [(p[0], p[1], 0.0) for p in poly], "closed": True})
            self._tx_created(pl)
            self._apply_common(pl, layer, None)
            label = f"{name}\\P{area_m2:.2f} m²"
            mt = self._build(self._space(b), "mtext", {"text": label, "insertion": (cx, cy, 0.0), "width": max(th * 8, 60.0), "height": th})
            self._tx_created(mt)
            self._apply_common(mt, layer, None)
            hatch_h = None
            if hatch_pattern:
                from .adapter import VIC_HATCH_PREDEFINED
                ht = self._space(b).AddHatch(VIC_HATCH_PREDEFINED, hatch_pattern.upper(), True)
                self._tx_created(ht)
                self.ad.hatch_boundary(b.doc, ht, [pl], (cx, cy, 0.0))
                self._apply_common(ht, "A-TRATTEGGI", None)
                hatch_h = str(ht.Handle)
            return {
                "name": name, "area_m2": round(area_m2, 4), "centroid": [cx, cy, 0.0],
                "polyline_handle": str(pl.Handle), "label_handle": str(mt.Handle), "hatch_handle": hatch_h,
            }

        return self._write(go, "arch_room")

    @tool(category="architecture")
    def arch_rooms_detect(self, wall_layer: str = "A-MURI", unit_to_m: float = 0.01,
                          min_area_m2: float = 0.5) -> dict:
        """Detect enclosed rooms automatically using planar face detection over wall lines."""
        scale_m = positive(unit_to_m, "unit_to_m")

        def run() -> dict:
            b = self._require_binding(write=False)
            segs = self._collect_segments(b, None, wall_layer)
            faces = geom2.find_planar_faces(segs)
            rooms = []
            for idx, f in enumerate(faces, 1):
                area_m2 = abs(geom2.polygon_area(f)) * (scale_m ** 2)
                if area_m2 < min_area_m2:
                    continue
                cx, cy = geom2.polygon_centroid(f)
                rooms.append({
                    "index": idx,
                    "area_m2": round(area_m2, 4),
                    "centroid": [round(cx, 3), round(cy, 3), 0.0],
                    "vertices": [[round(p[0], 3), round(p[1], 3)] for p in f],
                })
            rooms.sort(key=lambda r: -r["area_m2"])
            return {"wall_layer": wall_layer, "count": len(rooms), "rooms": rooms}

        return self.call(run, "arch_rooms_detect")

    @tool(category="architecture")
    def arch_schedule(self, kind: str = "openings", insertion: list[float] = [0.0, 0.0, 0.0],
                      row_height: float = 15.0, col_width: float = 60.0,
                      layer: str = "A-TESTI") -> dict:
        """Generate an architectural schedule table (openings or rooms) using table_mode (AddTable -> lines_text)."""
        if kind not in ("openings", "rooms"):
            raise CadError("invalid_argument", "kind must be 'openings' or 'rooms'")
        rows_data: list[list[str]] = []
        if kind == "openings":
            rows_data.append(["Codice", "Blocco", "Qta", "Larghezza"])
            bom = self.bom_extract()
            for it in bom["items"]:
                if any(k in it["block"].lower() for k in ("door", "window", "porta", "finestra")):
                    attrs = it["attributes"]
                    rows_data.append([
                        attrs.get("CODICE") or attrs.get("NUM") or "-",
                        it["block"],
                        str(it["quantity"]),
                        attrs.get("LARGHEZZA") or "-",
                    ])
        else:
            rows_data.append(["Locale", "Superficie (m²)"])
            det = self.arch_rooms_detect()
            for r in det["rooms"]:
                rows_data.append([f"Locale {r['index']}", f"{r['area_m2']:.2f}"])
        if len(rows_data) == 1:
            rows_data.append(["(nessuno)", "-"] + ["-"] * (len(rows_data[0]) - 2))
        tbl = self.entity_create_table(insertion, len(rows_data), len(rows_data[0]), row_height, col_width, rows_data, layer=layer)
        return {"kind": kind, "rows": len(rows_data), **tbl}

    @tool(category="architecture")
    def arch_catalogue_list(self) -> dict:
        """List built-in parametric architectural furniture and sanitary blocks."""
        return {"items": [{"name": k, **v} for k, v in ARCH_CATALOGUE.items()]}

    @tool(category="architecture")
    def arch_catalogue_insert(self, item: str, insertion: list[float], width: float | None = None,
                              depth: float | None = None, rotation_deg: float = 0.0,
                              layer: str = "A-ARREDI") -> dict:
        """Define (if needed) and insert a built-in parametric architectural block (door, window, wc, washbasin, bidet, shower, bath, bed, table, chair, kitchen)."""
        key = str(item).lower()
        if key not in ARCH_CATALOGUE:
            raise CadError("invalid_argument", f"unknown catalogue item {item!r}", available=sorted(ARCH_CATALOGUE))
        spec = ARCH_CATALOGUE[key]
        w = positive(width, "width") if width is not None else spec["default_w"]
        d = positive(depth, "depth") if depth is not None else spec["default_d"]
        bname = f"ARCH_CAT_{key.upper()}_{int(round(w))}x{int(round(d))}"
        existing = {b["name"].lower() for b in self.block_list()["blocks"]}
        if bname.lower() not in existing:
            self.block_define(bname, [0, 0, 0], _catalogue_items(key, w, d))
        res = self.block_insert(bname, insertion, scale=1.0, rotation_deg=rotation_deg, layer=layer)
        res["catalogue_item"] = key
        return res

    @tool(category="architecture")
    def arch_grid(self, origin: list[float], x_spacings: list[float], y_spacings: list[float],
                  bubble_radius: float = 20.0, overhang: float = 60.0, layer: str = "A-ASSI") -> dict:
        """Draw a structural column grid (X letters A, B, C... and Y numbers 1, 2, 3...) with label bubbles."""
        ox, oy, _ = pt(origin, "origin")
        if not x_spacings or not y_spacings:
            raise CadError("invalid_argument", "x_spacings and y_spacings must be non-empty lists")
        xs = [ox]
        for s in x_spacings:
            xs.append(xs[-1] + positive(s, "x_spacing"))
        ys = [oy]
        for s in y_spacings:
            ys.append(ys[-1] + positive(s, "y_spacing"))
        br = positive(bubble_radius, "bubble_radius")
        ov = positive(overhang, "overhang")
        layer = validate_layer_name(layer)

        def go(b: Binding) -> dict:
            hs: list[str] = []
            for idx, x in enumerate(xs):
                lbl = chr(ord("A") + (idx % 26))
                ln = self._build(self._space(b), "line", {"start": (x, ys[0] - ov, 0.0), "end": (x, ys[-1] + ov, 0.0)})
                c = self._build(self._space(b), "circle", {"center": (x, ys[-1] + ov + br, 0.0), "radius": br})
                t = self._build(self._space(b), "text", {"text": lbl, "insertion": (x - br * 0.35, ys[-1] + ov + br * 0.65, 0.0), "height": br * 0.9, "rotation_deg": 0.0})
                for e in (ln, c, t):
                    self._tx_created(e)
                    self._apply_common(e, layer, None)
                    hs.append(str(e.Handle))
            for idx, y in enumerate(ys, 1):
                ln = self._build(self._space(b), "line", {"start": (xs[0] - ov, y, 0.0), "end": (xs[-1] + ov, y, 0.0)})
                c = self._build(self._space(b), "circle", {"center": (xs[0] - ov - br, y, 0.0), "radius": br})
                t = self._build(self._space(b), "text", {"text": str(idx), "insertion": (xs[0] - ov - br * 1.35, y - br * 0.4, 0.0), "height": br * 0.9, "rotation_deg": 0.0})
                for e in (ln, c, t):
                    self._tx_created(e)
                    self._apply_common(e, layer, None)
                    hs.append(str(e.Handle))
            return {"x_axes": len(xs), "y_axes": len(ys), "handles": hs, "layer": layer}

        return self._write(go, "arch_grid")

    @tool(category="architecture")
    def arch_symbol(self, kind: str, insertion: list[float], scale: float = 1.0,
                    label: str = "", rotation_deg: float = 0.0, layer: str = "A-TESTI") -> dict:
        """Draw an architectural annotation symbol: north_arrow, section_mark or level_mark."""
        k = str(kind).lower()
        if k not in ("north_arrow", "section_mark", "level_mark"):
            raise CadError("invalid_argument", "kind must be north_arrow, section_mark or level_mark")
        ox, oy, _ = pt(insertion, "insertion")
        sc = positive(scale, "scale")
        ang = math.radians(num(rotation_deg, "rotation_deg"))
        ca, sa = math.cos(ang), math.sin(ang)
        layer = validate_layer_name(layer)

        def xf(lx: float, ly: float) -> tuple[float, float, float]:
            return (ox + (lx * ca - ly * sa) * sc, oy + (lx * sa + ly * ca) * sc, 0.0)

        def go(b: Binding) -> dict:
            hs: list[str] = []
            if k == "north_arrow":
                c = self._build(self._space(b), "circle", {"center": (ox, oy, 0.0), "radius": 20.0 * sc})
                arrow = self._build(self._space(b), "polyline", {"points": [xf(0, 28), xf(-8, -10), xf(0, -4), xf(8, -10)], "closed": True})
                t = self._build(self._space(b), "text", {"text": label or "N", "insertion": xf(-4, 30), "height": 10.0 * sc, "rotation_deg": rotation_deg})
                created = [c, arrow, t]
            elif k == "section_mark":
                c = self._build(self._space(b), "circle", {"center": (ox, oy, 0.0), "radius": 15.0 * sc})
                arr = self._build(self._space(b), "polyline", {"points": [xf(0, 24), xf(-12, 8), xf(12, 8)], "closed": True})
                t = self._build(self._space(b), "text", {"text": label or "A", "insertion": xf(-5, -5), "height": 10.0 * sc, "rotation_deg": rotation_deg})
                created = [c, arr, t]
            else:  # level_mark
                tri = self._build(self._space(b), "polyline", {"points": [xf(0, 0), xf(-8, 12), xf(8, 12)], "closed": True})
                bar = self._build(self._space(b), "line", {"start": xf(-8, 12), "end": xf(36, 12)})
                t = self._build(self._space(b), "text", {"text": label or "+0.00", "insertion": xf(10, 15), "height": 8.0 * sc, "rotation_deg": rotation_deg})
                created = [tri, bar, t]
            for e in created:
                self._tx_created(e)
                self._apply_common(e, layer, None)
                hs.append(str(e.Handle))
            return {"kind": k, "handles": hs, "layer": layer}

        return self._write(go, "arch_symbol")

    @tool(category="architecture")
    def arch_plan_from_spec(self, spec: dict[str, Any]) -> dict:
        """Build an architectural plan from a structured spec (walls, rooms, furniture, grid, symbols) inside one transaction."""
        if not isinstance(spec, dict):
            raise CadError("invalid_argument", "spec must be an object")
        started_tx = self.tx is None
        if started_tx:
            self.transaction_begin("arch_plan_from_spec")
        try:
            self.template_apply_layers("arch_ita")
            walls_out = [self.arch_wall(**w) for w in spec.get("walls", [])]
            rooms_out = [self.arch_room(**r) for r in spec.get("rooms", [])]
            furn_out = [self.arch_catalogue_insert(**f) for f in spec.get("furniture", [])]
            grid_out = self.arch_grid(**spec["grid"]) if spec.get("grid") else None
            syms_out = [self.arch_symbol(**s) for s in spec.get("symbols", [])]
            if started_tx:
                self.transaction_commit()
            return {"walls": len(walls_out), "rooms": len(rooms_out), "furniture": len(furn_out),
                    "grid": bool(grid_out), "symbols": len(syms_out)}
        except Exception:
            if started_tx and self.tx is not None:
                self.transaction_rollback()
            raise
