"""P&ID / plant engineering pack (ISA-5.1 symbols, process/signal lines, connectivity graph,
instrument index, line list, equipment list, spec builder, tag parser, project summary,
pipe & cable material takeoffs).
"""

from __future__ import annotations

import math
import re
from typing import Any

from .common import Binding, num, positive, pt, text_value, validate_layer_name
from .errors import CadError
from .registry import tool

PID_SYMBOLS: dict[str, dict[str, Any]] = {
    "gate_valve": {"category": "valve", "size": 20.0, "label": "Valvola a saracinesca"},
    "globe_valve": {"category": "valve", "size": 20.0, "label": "Valvola a globo"},
    "check_valve": {"category": "valve", "size": 20.0, "label": "Valvola di ritegno"},
    "control_valve": {"category": "valve", "size": 24.0, "label": "Valvola di regolazione"},
    "pump": {"category": "equipment", "size": 30.0, "label": "Pompa centrifuga"},
    "vessel": {"category": "equipment", "size": 50.0, "label": "Serbatoio / Vessel"},
    "heat_exchanger": {"category": "equipment", "size": 34.0, "label": "Scambiatore di calore"},
    "compressor": {"category": "equipment", "size": 34.0, "label": "Compressore"},
    "instrument_field": {"category": "instrument", "size": 16.0, "label": "Strumento locale (ISA)"},
    "instrument_panel": {"category": "instrument", "size": 16.0, "label": "Strumento quadro (ISA)"},
}

ISA_FIRST_LETTER: dict[str, str] = {
    "F": "Flow (Portata)", "P": "Pressure (Pressione)", "T": "Temperature (Temperatura)",
    "L": "Level (Livello)", "A": "Analysis (Analisi)", "S": "Speed/Safety", "V": "Vibration/Valve",
}
ISA_FUNCTION: dict[str, str] = {
    "I": "Indicator", "C": "Controller", "T": "Transmitter", "V": "Valve",
    "S": "Switch", "A": "Alarm", "R": "Recorder", "E": "Element", "G": "Gauge",
}


def _pid_block_items(kind: str, s: float) -> list[dict]:
    h = s / 2.0
    base_attrs = [
        {"kind": "attribute", "tag": "TAG", "prompt": "Tag", "default": "TAG-001", "insertion": [-h, h + 3.0], "height": max(2.5, s * 0.22)},
        {"kind": "attribute", "tag": "SERVICE", "prompt": "Service", "default": "", "insertion": [-h, -h - 6.0], "height": max(2.0, s * 0.16)},
    ]
    if kind in ("gate_valve", "globe_valve", "control_valve"):
        items: list[dict] = [
            {"kind": "polyline", "points": [[-h, -h * 0.6], [h, h * 0.6], [h, -h * 0.6], [-h, h * 0.6]], "closed": True},
        ]
        if kind == "globe_valve":
            items.append({"kind": "circle", "center": [0, 0], "radius": s * 0.14})
        if kind == "control_valve":
            items.append({"kind": "line", "start": [0, 0], "end": [0, h]})
            items.append({"kind": "arc", "center": [0, h], "radius": h * 0.6, "start_angle_deg": 0, "end_angle_deg": 180})
        return items + base_attrs
    if kind == "check_valve":
        return [
            {"kind": "line", "start": [-h, -h * 0.5], "end": [-h, h * 0.5]},
            {"kind": "line", "start": [h, -h * 0.5], "end": [h, h * 0.5]},
            {"kind": "line", "start": [-h, h * 0.4], "end": [h, -h * 0.4]},
        ] + base_attrs
    if kind == "pump":
        return [
            {"kind": "circle", "center": [0, 0], "radius": h},
            {"kind": "polyline", "points": [[-h * 0.5, -h * 0.5], [h * 0.7, 0], [-h * 0.5, h * 0.5]], "closed": True},
        ] + base_attrs
    if kind == "vessel":
        return [
            {"kind": "rectangle", "corner1": [-h * 0.6, -h], "corner2": [h * 0.6, h]},
        ] + base_attrs
    if kind == "heat_exchanger":
        return [
            {"kind": "circle", "center": [0, 0], "radius": h},
            {"kind": "polyline", "points": [[-h, 0], [-h * 0.4, h * 0.4], [h * 0.4, -h * 0.4], [h, 0]], "closed": False},
        ] + base_attrs
    if kind == "compressor":
        return [
            {"kind": "circle", "center": [0, 0], "radius": h},
            {"kind": "line", "start": [-h * 0.6, h * 0.5], "end": [h * 0.7, h * 0.25]},
            {"kind": "line", "start": [-h * 0.6, -h * 0.5], "end": [h * 0.7, -h * 0.25]},
        ] + base_attrs
    if kind in ("instrument_field", "instrument_panel"):
        items = [{"kind": "circle", "center": [0, 0], "radius": h}]
        if kind == "instrument_panel":
            items.append({"kind": "line", "start": [-h, 0], "end": [h, 0]})
        return items + base_attrs
    return [{"kind": "circle", "center": [0, 0], "radius": h}] + base_attrs


class PidOps:
    @tool(category="pid")
    def pid_symbol_list(self) -> dict:
        """List built-in ISA-5.1 P&ID symbols (valves, pumps, vessels, heat exchangers, instruments)."""
        return {"symbols": [{"name": k, **v} for k, v in PID_SYMBOLS.items()]}

    @tool(category="pid")
    def pid_symbol_insert(self, symbol: str, insertion: list[float], tag: str = "",
                          service: str = "", rotation_deg: float = 0.0, scale: float = 1.0,
                          layer: str | None = None) -> dict:
        """Define (if needed) and insert a P&ID symbol block with TAG and SERVICE attributes."""
        key = str(symbol).lower()
        if key not in PID_SYMBOLS:
            raise CadError("invalid_argument", f"unknown P&ID symbol {symbol!r}", available=sorted(PID_SYMBOLS))
        spec = PID_SYMBOLS[key]
        bname = f"PID_{key.upper()}"
        existing = {b["name"].lower() for b in self.block_list()["blocks"]}
        if bname.lower() not in existing:
            self.block_define(bname, [0, 0, 0], _pid_block_items(key, spec["size"]))
        default_layer = {"valve": "PID-VALVES", "equipment": "PID-EQUIP", "instrument": "PID-INSTR"}[spec["category"]]
        attrs = {}
        if tag:
            attrs["TAG"] = str(tag)
        if service:
            attrs["SERVICE"] = str(service)
        res = self.block_insert(bname, insertion, scale=scale, rotation_deg=rotation_deg,
                                attributes=attrs or None, layer=layer or default_layer)
        res["pid_symbol"] = key
        res["category"] = spec["category"]
        return res

    @tool(category="pid")
    def pid_line_draw(self, points: list[list[float]], line_tag: str, line_class: str = "process",
                      dn: str = "DN100", fluid: str = "W", layer: str | None = None) -> dict:
        """Draw a P&ID process, utility or instrument signal line with tag label and XData metadata."""
        if not isinstance(points, (list, tuple)) or len(points) < 2:
            raise CadError("invalid_argument", "pid line needs at least 2 points")
        pts = [pt(p, f"points[{i}]") for i, p in enumerate(points)]
        text_value(line_tag, "line_tag")
        lc = str(line_class).lower()
        if lc not in ("process", "utility", "signal", "electrical"):
            raise CadError("invalid_argument", "line_class must be process, utility, signal or electrical")
        lay_map = {"process": "PID-PROCESS", "utility": "PID-UTILITY", "signal": "PID-SIGNAL", "electrical": "PID-SIGNAL"}
        eff_layer = validate_layer_name(layer or lay_map[lc])
        col_map = {"process": 7, "utility": 4, "signal": 3, "electrical": 1}
        pl = self.create_polyline([[p[0], p[1]] for p in pts], closed=False, layer=eff_layer, color=col_map[lc])
        h = pl["handle"]
        self.entity_set_xdata(h, "PCMCP_PID_LINE", [
            {"code": 1000, "value": f"TAG={line_tag}"},
            {"code": 1000, "value": f"CLASS={lc}"},
            {"code": 1000, "value": f"DN={dn}"},
            {"code": 1000, "value": f"FLUID={fluid}"},
        ])
        mid_x, mid_y = (pts[0][0] + pts[1][0]) / 2.0, (pts[0][1] + pts[1][1]) / 2.0 + 3.0
        lbl = self.create_text(f"{line_tag} ({dn})", [mid_x, mid_y], 3.5, layer="PID-TEXT")
        total_len = sum(math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]) for i in range(len(pts) - 1))
        return {"handle": h, "label_handle": lbl["handle"], "line_tag": line_tag, "line_class": lc,
                "dn": dn, "fluid": fluid, "length": round(total_len, 4)}

    def _pid_scan(self, b: Binding) -> dict:
        nodes = []
        lines = []
        for e in self._model_entities(b):
            en = str(getattr(e, "EntityName", "")).lower()
            h = str(e.Handle)
            if ("blockreference" in en or "blockinsert" in en) and str(getattr(e, "Name", "")).upper().startswith("PID_"):
                bn = str(e.Name).upper()
                sym = bn[4:].lower()
                spec = PID_SYMBOLS.get(sym, {"category": "other"})
                pos = self.ad.read_point(e.InsertionPoint)
                attrs = self._get_attrs(e)
                nodes.append({"handle": h, "symbol": sym, "category": spec["category"],
                              "tag": attrs.get("TAG", ""), "service": attrs.get("SERVICE", ""), "position": pos})
            elif "polyline" in en:
                xd = self.ad.get_xdata(e, "PCMCP_PID_LINE")
                if xd:
                    meta = {}
                    for item in xd:
                        val = str(item.get("value", ""))
                        if "=" in val:
                            k, v = val.split("=", 1)
                            meta[k] = v
                    verts = self.ad.read_points(e.Coordinates)
                    length = sum(math.hypot(verts[i + 1][0] - verts[i][0], verts[i + 1][1] - verts[i][1])
                                 for i in range(len(verts) - 1))
                    lines.append({"handle": h, "tag": meta.get("TAG", ""), "line_class": meta.get("CLASS", "process"),
                                  "dn": meta.get("DN", ""), "fluid": meta.get("FLUID", ""), "length": round(length, 4),
                                  "start": verts[0] if verts else None, "end": verts[-1] if verts else None})
        return {"nodes": nodes, "lines": lines}

    @tool(category="pid")
    def pid_graph(self, snap_radius: float = 35.0) -> dict:
        """Build a connectivity graph of P&ID symbols and process/signal lines based on endpoint proximity."""
        sr = positive(snap_radius, "snap_radius")

        def run() -> dict:
            scan = self._pid_scan(self._require_binding(write=False))
            edges = []
            for ln in scan["lines"]:
                def nearest(p):
                    if not p:
                        return None
                    best, bd = None, sr
                    for nd in scan["nodes"]:
                        d = math.hypot(p[0] - nd["position"][0], p[1] - nd["position"][1])
                        if d <= bd:
                            bd, best = d, nd["tag"] or nd["handle"]
                    return best
                edges.append({"line_tag": ln["tag"], "from": nearest(ln["start"]), "to": nearest(ln["end"]),
                              "line_class": ln["line_class"], "dn": ln["dn"], "length": ln["length"]})
            return {"nodes": scan["nodes"], "edges": edges}

        return self.call(run, "pid_graph")

    @tool(category="pid")
    def pid_instrument_index(self) -> dict:
        """Extract the ISA instrument index from all inserted P&ID instrument blocks."""
        def run() -> dict:
            scan = self._pid_scan(self._require_binding(write=False))
            insts = [n for n in scan["nodes"] if n["category"] == "instrument"]
            return {"count": len(insts), "instruments": insts}

        return self.call(run, "pid_instrument_index")

    @tool(category="pid")
    def pid_line_list(self) -> dict:
        """Extract the process/utility/signal line list with tags, DN, fluid codes and lengths."""
        def run() -> dict:
            scan = self._pid_scan(self._require_binding(write=False))
            return {"count": len(scan["lines"]), "lines": scan["lines"]}

        return self.call(run, "pid_line_list")

    @tool(category="pid")
    def pid_equipment_list(self) -> dict:
        """Extract the equipment list (pumps, vessels, heat exchangers, compressors) from the bound drawing."""
        def run() -> dict:
            scan = self._pid_scan(self._require_binding(write=False))
            eq = [n for n in scan["nodes"] if n["category"] == "equipment"]
            return {"count": len(eq), "equipment": eq}

        return self.call(run, "pid_equipment_list")

    @tool(category="pid")
    def pid_from_spec(self, spec: dict[str, Any]) -> dict:
        """Build a P&ID schematic from a structured spec (symbols + lines) inside one transaction."""
        if not isinstance(spec, dict):
            raise CadError("invalid_argument", "spec must be a dict")
        started_tx = self.tx is None
        if started_tx:
            self.transaction_begin("pid_from_spec")
        try:
            self.template_apply_layers("pid_isa")
            syms = [self.pid_symbol_insert(**s) for s in spec.get("symbols", [])]
            lines = [self.pid_line_draw(**ln) for ln in spec.get("lines", [])]
            if started_tx:
                self.transaction_commit()
            return {"symbols": len(syms), "lines": len(lines)}
        except Exception:
            if started_tx and self.tx is not None:
                self.transaction_rollback()
            raise

    @tool(category="pid")
    def pid_tag_parse(self, tag: str) -> dict:
        """Parse an ISA-5.1 instrument/equipment/line tag (e.g. 'FT-101A', 'P-201', '4\"-CW-1001-A1')."""
        s = text_value(tag, "tag").strip().upper()
        m_line = re.fullmatch(r'([0-9.]+["\']?|DN[0-9]+)-([A-Z]+)-([0-9]+)(?:-([A-Z0-9]+))?', s)
        if m_line:
            return {"tag": s, "kind": "line", "size": m_line.group(1), "fluid": m_line.group(2),
                    "number": m_line.group(3), "spec_class": m_line.group(4)}
        m_inst = re.fullmatch(r"([A-Z]{1,4})-?([0-9]{1,5})([A-Z]?)", s)
        if not m_inst:
            return {"tag": s, "kind": "unknown", "raw": s}
        letters, num_s, suffix = m_inst.groups()
        return {
            "tag": s,
            "kind": "instrument" if len(letters) >= 2 else "equipment",
            "letters": letters,
            "measured_variable": ISA_FIRST_LETTER.get(letters[0], "Other"),
            "functions": [ISA_FUNCTION.get(ch, ch) for ch in letters[1:]],
            "loop_number": num_s,
            "suffix": suffix or None,
        }

    @tool(category="pid")
    def pid_project(self) -> dict:
        """Return a unified P&ID project summary (equipment, valves, instruments, lines, connectivity)."""
        graph = self.pid_graph()
        nodes = graph["nodes"]
        return {
            "equipment": [n for n in nodes if n["category"] == "equipment"],
            "valves": [n for n in nodes if n["category"] == "valve"],
            "instruments": [n for n in nodes if n["category"] == "instrument"],
            "lines": graph["edges"],
            "counts": {
                "equipment": sum(1 for n in nodes if n["category"] == "equipment"),
                "valves": sum(1 for n in nodes if n["category"] == "valve"),
                "instruments": sum(1 for n in nodes if n["category"] == "instrument"),
                "lines": len(graph["edges"]),
            },
        }

    @tool(category="pid")
    def pipe_takeoff(self, unit_scale: float = 0.001) -> dict:
        """Compute piping material takeoff (total length grouped by DN and fluid code)."""
        us = positive(unit_scale, "unit_scale")
        ll = self.pid_line_list()["lines"]
        groups: dict[tuple[str, str], float] = {}
        for ln in ll:
            if ln["line_class"] in ("process", "utility"):
                k = (ln["dn"] or "UNKNOWN", ln["fluid"] or "GEN")
                groups[k] = groups.get(k, 0.0) + ln["length"] * us
        items = [{"dn": dn, "fluid": fl, "length_m": round(v, 3)} for (dn, fl), v in sorted(groups.items())]
        return {"items": items, "total_length_m": round(sum(i["length_m"] for i in items), 3)}

    @tool(category="pid")
    def cable_takeoff(self, unit_scale: float = 0.001) -> dict:
        """Compute instrument signal and electrical cable takeoff (total length grouped by class)."""
        us = positive(unit_scale, "unit_scale")
        ll = self.pid_line_list()["lines"]
        groups: dict[str, float] = {}
        for ln in ll:
            if ln["line_class"] in ("signal", "electrical"):
                groups[ln["line_class"]] = groups.get(ln["line_class"], 0.0) + ln["length"] * us
        items = [{"cable_class": k, "length_m": round(v, 3)} for k, v in sorted(groups.items())]
        return {"items": items, "total_length_m": round(sum(i["length_m"] for i in items), 3)}
