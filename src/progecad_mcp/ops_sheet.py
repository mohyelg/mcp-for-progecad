"""Sheet furniture and annotation pack: ISO sheet frames (A4-A0), title blocks,
revisions, balloons, BOM tables, section lines, persistent MLeader styles (stored as
hidden blocks ``PCMCP_MLSTYLE_<name>``) and material-to-hatch presets.
"""

from __future__ import annotations

import math
from typing import Any

from .common import Binding, positive, pt, text_value, validate_layer_name, validate_table_name
from .errors import CadError
from .registry import tool

SHEET_SIZES_MM: dict[str, tuple[float, float]] = {
    "A4": (297.0, 210.0),
    "A3": (420.0, 297.0),
    "A2": (594.0, 420.0),
    "A1": (841.0, 594.0),
    "A0": (1189.0, 841.0),
}

MATERIAL_HATCH_MAP: dict[str, dict[str, Any]] = {
    "concrete": {"pattern": "AR-CONC", "scale": 1.0, "angle_deg": 0.0, "label_it": "Calcestruzzo"},
    "calcestruzzo": {"pattern": "AR-CONC", "scale": 1.0, "angle_deg": 0.0, "label_it": "Calcestruzzo"},
    "brick": {"pattern": "AR-B816", "scale": 1.0, "angle_deg": 0.0, "label_it": "Muratura in laterizio"},
    "muratura": {"pattern": "AR-B816", "scale": 1.0, "angle_deg": 0.0, "label_it": "Muratura in laterizio"},
    "steel": {"pattern": "ANSI32", "scale": 1.0, "angle_deg": 45.0, "label_it": "Acciaio"},
    "acciaio": {"pattern": "ANSI32", "scale": 1.0, "angle_deg": 45.0, "label_it": "Acciaio"},
    "iron": {"pattern": "ANSI31", "scale": 1.0, "angle_deg": 45.0, "label_it": "Ghisa / Ferro"},
    "wood": {"pattern": "ANSI31", "scale": 2.0, "angle_deg": 0.0, "label_it": "Legno"},
    "legno": {"pattern": "ANSI31", "scale": 2.0, "angle_deg": 0.0, "label_it": "Legno"},
    "insulation": {"pattern": "HONEY", "scale": 1.0, "angle_deg": 0.0, "label_it": "Isolante termico"},
    "isolante": {"pattern": "HONEY", "scale": 1.0, "angle_deg": 0.0, "label_it": "Isolante termico"},
    "earth": {"pattern": "EARTH", "scale": 1.0, "angle_deg": 0.0, "label_it": "Terreno"},
    "terreno": {"pattern": "EARTH", "scale": 1.0, "angle_deg": 0.0, "label_it": "Terreno"},
    "solid": {"pattern": "SOLID", "scale": 1.0, "angle_deg": 0.0, "label_it": "Riempimento pieno"},
    "glass": {"pattern": "ANSI31", "scale": 0.5, "angle_deg": 45.0, "label_it": "Vetro"},
    "vetro": {"pattern": "ANSI31", "scale": 0.5, "angle_deg": 45.0, "label_it": "Vetro"},
}

MLSTYLE_PREFIX = "PCMCP_MLSTYLE_"


class SheetOps:
    @tool(category="sheet")
    def sheet_frame(self, size: str = "A3", origin: list[float] = [0.0, 0.0, 0.0],
                    orientation: str = "landscape", margin_left: float = 20.0,
                    margin_other: float = 10.0, scale: float = 1.0,
                    layer: str = "A-CARTIGLIO") -> dict:
        """Draw an ISO sheet border and inner drawing frame (A4, A3, A2, A1, A0)."""
        sz = str(size).upper()
        if sz not in SHEET_SIZES_MM:
            raise CadError("invalid_argument", f"size must be one of {sorted(SHEET_SIZES_MM)}")
        if orientation not in ("landscape", "portrait"):
            raise CadError("invalid_argument", "orientation must be 'landscape' or 'portrait'")
        w, h = SHEET_SIZES_MM[sz]
        if orientation == "portrait":
            w, h = h, w
        sc = positive(scale, "scale")
        w, h = w * sc, h * sc
        ml, mo = positive(margin_left, "margin_left") * sc, positive(margin_other, "margin_other") * sc
        ox, oy, _ = pt(origin, "origin")
        layer = validate_layer_name(layer)

        def go(b: Binding) -> dict:
            outer = self._build(self._space(b), "rectangle", {"points": [(ox, oy, 0.0), (ox + w, oy, 0.0), (ox + w, oy + h, 0.0), (ox, oy + h, 0.0)], "closed": True})
            inner = self._build(self._space(b), "rectangle", {"points": [(ox + ml, oy + mo, 0.0), (ox + w - mo, oy + mo, 0.0), (ox + w - mo, oy + h - mo, 0.0), (ox + ml, oy + h - mo, 0.0)], "closed": True})
            for e in (outer, inner):
                self._tx_created(e)
                self._apply_common(e, layer, None)
                self._update(e)
            return {
                "size": sz, "orientation": orientation, "width": w, "height": h,
                "outer_handle": str(outer.Handle), "inner_handle": str(inner.Handle),
                "inner_origin": [ox + ml, oy + mo], "inner_size": [w - ml - mo, h - 2 * mo],
            }

        return self._write(go, "sheet_frame")

    @tool(category="sheet")
    def titleblock_apply(self, insertion: list[float] = [230.0, 10.0, 0.0],
                         fields: dict[str, str] | None = None,
                         width: float = 180.0, height: float = 55.0,
                         block_name: str = "PCMCP_CARTIGLIO",
                         layer: str = "A-CARTIGLIO") -> dict:
        """Define (if needed) and insert an Italian/ISO title block with attributes (TITOLO, PROGETTO, SCALA, DATA, TAVOLA, DISEGNATORE)."""
        bname = validate_table_name(block_name, "block")
        w, h = positive(width, "width"), positive(height, "height")
        layer = validate_layer_name(layer)
        defaults = {
            "TITOLO": "Elaborato tecnico",
            "PROGETTO": "Progetto",
            "SCALA": "1:100",
            "DATA": "2026-12-21",
            "TAVOLA": "TAV. 01",
            "DISEGNATORE": "Studio Tecnico",
        }
        vals = {**defaults, **({k.upper(): str(v) for k, v in (fields or {}).items()})}
        existing = {b["name"].lower() for b in self.block_list()["blocks"]}
        if bname.lower() not in existing:
            items = [
                {"kind": "rectangle", "corner1": [0, 0], "corner2": [w, h]},
                {"kind": "line", "start": [0, h * 0.55], "end": [w, h * 0.55]},
                {"kind": "line", "start": [0, h * 0.25], "end": [w, h * 0.25]},
                {"kind": "line", "start": [w * 0.5, 0], "end": [w * 0.5, h * 0.55]},
                {"kind": "line", "start": [w * 0.75, 0], "end": [w * 0.75, h * 0.25]},
                {"kind": "attribute", "tag": "TITOLO", "prompt": "Titolo", "default": defaults["TITOLO"], "insertion": [4, h * 0.7], "height": h * 0.14},
                {"kind": "attribute", "tag": "PROGETTO", "prompt": "Progetto", "default": defaults["PROGETTO"], "insertion": [4, h * 0.36], "height": h * 0.10},
                {"kind": "attribute", "tag": "DISEGNATORE", "prompt": "Disegnatore", "default": defaults["DISEGNATORE"], "insertion": [w * 0.52, h * 0.36], "height": h * 0.09},
                {"kind": "attribute", "tag": "SCALA", "prompt": "Scala", "default": defaults["SCALA"], "insertion": [4, h * 0.08], "height": h * 0.09},
                {"kind": "attribute", "tag": "DATA", "prompt": "Data", "default": defaults["DATA"], "insertion": [w * 0.52, h * 0.08], "height": h * 0.09},
                {"kind": "attribute", "tag": "TAVOLA", "prompt": "Tavola", "default": defaults["TAVOLA"], "insertion": [w * 0.77, h * 0.08], "height": h * 0.10},
            ]
            self.block_define(bname, [0, 0, 0], items)
        allowed_tags = {"TITOLO", "PROGETTO", "SCALA", "DATA", "TAVOLA", "DISEGNATORE"}
        filtered = {k: v for k, v in vals.items() if k in allowed_tags}
        return self.block_insert(bname, insertion, scale=1.0, rotation_deg=0.0, attributes=filtered, layer=layer)

    @tool(category="sheet")
    def titleblock_apply_iso_a3(self, origin: list[float] = [0.0, 0.0, 0.0],
                                fields: dict[str, str] | None = None,
                                scale: float = 1.0, layer: str = "A-CARTIGLIO") -> dict:
        """Apply a complete ISO A3 landscape frame plus bottom-right title block."""
        ox, oy, _ = pt(origin, "origin")
        sc = positive(scale, "scale")
        frame = self.sheet_frame("A3", [ox, oy, 0.0], "landscape", 20.0, 10.0, sc, layer=layer)
        tb_w, tb_h = 180.0 * sc, 55.0 * sc
        tb_x = ox + 420.0 * sc - 10.0 * sc - tb_w
        tb_y = oy + 10.0 * sc
        tb = self.titleblock_apply([tb_x, tb_y, 0.0], fields=fields, width=tb_w, height=tb_h,
                                   block_name=f"PCMCP_ISO_A3_TB_{int(round(sc * 100))}", layer=layer)
        return {"frame": frame, "titleblock": tb}

    @tool(category="sheet")
    def revision_add(self, insertion: list[float], rev: str, date: str, description: str,
                     author: str = "", row_height: float = 8.0, col_width: float = 35.0,
                     layer: str = "A-CARTIGLIO") -> dict:
        """Add a revision entry table row (Rev | Data | Descrizione | Autore)."""
        text_value(rev, "rev")
        text_value(description, "description")
        data = [["REV", "DATA", "DESCRIZIONE", "AUTORE"], [rev, date, description, author]]
        return self.entity_create_table(insertion, 2, 4, row_height, col_width, data, layer=layer)

    @tool(category="sheet")
    def balloon_add(self, target_point: list[float], balloon_center: list[float], item_number: str,
                    radius: float = 6.0, layer: str = "A-TESTI") -> dict:
        """Add an item callout balloon (leader line + circle + item number text)."""
        tp = pt(target_point, "target_point")
        bc = pt(balloon_center, "balloon_center")
        r = positive(radius, "radius")
        text_value(str(item_number), "item_number")
        layer = validate_layer_name(layer)
        dx, dy = tp[0] - bc[0], tp[1] - bc[1]
        d = math.hypot(dx, dy) or 1.0
        edge = (bc[0] + dx / d * r, bc[1] + dy / d * r, 0.0)

        def go(b: Binding) -> dict:
            ln = self._build(self._space(b), "line", {"start": tp, "end": edge})
            c = self._build(self._space(b), "circle", {"center": bc, "radius": r})
            t = self._build(self._space(b), "text", {
                "text": str(item_number), "insertion": (bc[0] - r * 0.35, bc[1] - r * 0.35, 0.0),
                "height": r * 0.85, "rotation_deg": 0.0,
            })
            hs = []
            for e in (ln, c, t):
                self._tx_created(e)
                self._apply_common(e, layer, None)
                hs.append(str(e.Handle))
            return {"item": str(item_number), "handles": hs, "circle_handle": str(c.Handle)}

        return self._write(go, "balloon_add")

    @tool(category="sheet")
    def bom_table(self, insertion: list[float], block_filter: str | None = None,
                  row_height: float = 10.0, col_width: float = 45.0,
                  layer: str = "A-CARTIGLIO") -> dict:
        """Extract BOM from model-space blocks and draw it as a CAD table (AddTable -> lines_text fallback)."""
        bom = self.bom_extract(block_filter=block_filter)
        data = [["POS", "BLOCCO", "QTA", "NOTE"]]
        for idx, it in enumerate(bom["items"], 1):
            note = ", ".join(f"{k}={v}" for k, v in it["attributes"].items()) or "-"
            data.append([str(idx), it["block"], str(it["quantity"]), note])
        if len(data) == 1:
            data.append(["-", "(vuoto)", "0", "-"])
        tbl = self.entity_create_table(insertion, len(data), 4, row_height, col_width, data, layer=layer)
        return {"bom_items": len(bom["items"]), **tbl}

    @tool(category="sheet")
    def section_line(self, start: list[float], end: list[float], label: str = "A",
                     arrow_length: float = 20.0, layer: str = "A-ASSI") -> dict:
        """Draw a cutting-plane section line with thick end markers, direction arrows and section letters (A-A)."""
        s, e = pt(start, "start"), pt(end, "end")
        al = positive(arrow_length, "arrow_length")
        layer = validate_layer_name(layer)
        dx, dy = e[0] - s[0], e[1] - s[1]
        ln = math.hypot(dx, dy)
        if ln < 1e-6:
            raise CadError("invalid_argument", "section_line start and end must differ")
        nx, ny = -dy / ln * al, dx / ln * al

        def go(b: Binding) -> dict:
            main = self._build(self._space(b), "line", {"start": s, "end": e})
            a1 = self._build(self._space(b), "line", {"start": s, "end": (s[0] + nx, s[1] + ny, 0.0)})
            a2 = self._build(self._space(b), "line", {"start": e, "end": (e[0] + nx, e[1] + ny, 0.0)})
            t1 = self._build(self._space(b), "text", {"text": label, "insertion": (s[0] + nx * 1.2, s[1] + ny * 1.2, 0.0), "height": al * 0.5, "rotation_deg": 0.0})
            t2 = self._build(self._space(b), "text", {"text": label, "insertion": (e[0] + nx * 1.2, e[1] + ny * 1.2, 0.0), "height": al * 0.5, "rotation_deg": 0.0})
            hs = []
            for ent in (main, a1, a2, t1, t2):
                self._tx_created(ent)
                self._apply_common(ent, layer, None)
                hs.append(str(ent.Handle))
            return {"label": f"{label}-{label}", "handles": hs, "layer": layer}

        return self._write(go, "section_line")

    @tool(category="styles")
    def mleaderstyle_create(self, name: str, text_height: float = 2.5, arrow_size: float = 2.5,
                            landing_gap: float = 1.0, color: int = 7) -> dict:
        """Create a persistent MLeader style stored as a hidden block ``PCMCP_MLSTYLE_<name>`` (survives DWG save/reopen)."""
        clean = validate_table_name(name, "mleaderstyle")
        th = positive(text_height, "text_height")
        asz = positive(arrow_size, "arrow_size")
        lg = positive(landing_gap, "landing_gap")
        bname = MLSTYLE_PREFIX + clean
        items = [
            {"kind": "attribute", "tag": "TEXT_HEIGHT", "prompt": "TextHeight", "default": str(th), "insertion": [0, 0], "height": 1.0, "mode": "invisible"},
            {"kind": "attribute", "tag": "ARROW_SIZE", "prompt": "ArrowSize", "default": str(asz), "insertion": [0, 0], "height": 1.0, "mode": "invisible"},
            {"kind": "attribute", "tag": "LANDING_GAP", "prompt": "LandingGap", "default": str(lg), "insertion": [0, 0], "height": 1.0, "mode": "invisible"},
            {"kind": "attribute", "tag": "COLOR", "prompt": "Color", "default": str(int(color)), "insertion": [0, 0], "height": 1.0, "mode": "invisible"},
        ]
        self.block_define(bname, [0, 0, 0], items, replace=True)
        return {"name": clean, "storage_block": bname, "text_height": th, "arrow_size": asz, "landing_gap": lg, "color": int(color)}

    @tool(category="styles")
    def mleaderstyle_list(self) -> dict:
        """List stored MLeader styles (read from ``PCMCP_MLSTYLE_*`` blocks in the bound drawing)."""
        def run() -> dict:
            b = self._require_binding(write=False)
            styles = []
            for blk in self.ad.items(b.doc.Blocks):
                bn = str(blk.Name)
                if not bn.upper().startswith(MLSTYLE_PREFIX):
                    continue
                cfg: dict[str, Any] = {"name": bn[len(MLSTYLE_PREFIX):]}
                for item in self.ad.items(blk):
                    tag = str(getattr(item, "TagString", "")).lower()
                    if tag:
                        cfg[tag] = str(getattr(item, "TextString", ""))
                styles.append(cfg)
            return {"styles": styles, "count": len(styles)}

        return self.call(run, "mleaderstyle_list")

    @tool(category="sheet")
    def hatch_material(self, material: str, boundary_handles: list[str] | None = None,
                       points: list[list[float]] | None = None, scale: float | None = None,
                       angle_deg: float | None = None, layer: str = "A-TRATTEGGI",
                       color: int | None = None) -> dict:
        """Create a hatch using a built-in material preset (concrete/calcestruzzo, brick/muratura, steel/acciaio, wood/legno, insulation/isolante, earth/terreno, glass/vetro, solid)."""
        key = str(material).strip().lower()
        if key not in MATERIAL_HATCH_MAP:
            raise CadError("invalid_argument", f"unknown material {material!r}", available=sorted(MATERIAL_HATCH_MAP))
        preset = MATERIAL_HATCH_MAP[key]
        res = self.hatch_create(
            boundary_handles=boundary_handles,
            points=points,
            pattern=preset["pattern"],
            scale=scale if scale is not None else preset["scale"],
            angle_deg=angle_deg if angle_deg is not None else preset["angle_deg"],
            layer=layer,
            color=color,
        )
        res["material"] = key
        res["label_it"] = preset["label_it"]
        return res
