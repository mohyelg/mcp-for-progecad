"""Agent workflow helpers: server-side QA checks, preflight, topology, scale, diff,
requirement verification, understanding, planning, critique, safe refine, finalize,
deliverable packaging (with SHA-256 manifest), auto-dimensioning and smart selection.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any

from . import geom2
from .common import Binding, handles as _hs, positive, validate_layer_name
from .errors import CadError
from .registry import tool


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


class WorkflowOps:
    # ------------------------------------------------------------------ preflight & validation
    def _preflight_scan(self, b: Binding) -> dict:
        ents = self._model_entities(b)
        on_layer_0: list[str] = []
        zero_length: list[str] = []
        duplicates: list[tuple[str, str]] = []
        text_heights: set[float] = set()
        seen_sig: dict[tuple, str] = {}

        for e in ents:
            h = str(e.Handle)
            lay = str(e.Layer)
            if lay == "0":
                on_layer_0.append(h)
            sh = self.ad.shape(e)
            k = sh.get("kind")
            if k == "line":
                s, en = sh["start"], sh["end"]
                if math.hypot(en[0] - s[0], en[1] - s[1]) < 1e-6:
                    zero_length.append(h)
                sig = ("line", lay, tuple(sorted(((round(s[0], 3), round(s[1], 3)), (round(en[0], 3), round(en[1], 3))))))
                if sig in seen_sig:
                    duplicates.append((seen_sig[sig], h))
                else:
                    seen_sig[sig] = h
            elif k == "circle":
                c = sh["center"]
                sig = ("circle", lay, round(c[0], 3), round(c[1], 3), round(sh["radius"], 3))
                if sig in seen_sig:
                    duplicates.append((seen_sig[sig], h))
                else:
                    seen_sig[sig] = h
            try:
                if "text" in str(e.EntityName).lower():
                    text_heights.add(round(float(e.Height), 4))
            except Exception:
                pass

        saved = self._is_saved(b.doc)
        issues: list[dict[str, Any]] = []
        if on_layer_0:
            issues.append({"code": "entities_on_layer_0", "severity": "warning", "count": len(on_layer_0), "handles": on_layer_0[:50]})
        if zero_length:
            issues.append({"code": "zero_length_entities", "severity": "error", "count": len(zero_length), "handles": zero_length[:50]})
        if duplicates:
            issues.append({"code": "duplicate_entities", "severity": "warning", "count": len(duplicates), "pairs": duplicates[:50]})
        if len(text_heights) > 5:
            issues.append({"code": "inconsistent_text_heights", "severity": "warning", "heights": sorted(text_heights)})
        if saved is False:
            issues.append({"code": "unsaved_changes", "severity": "info"})
        return {
            "passed": not any(i["severity"] == "error" for i in issues),
            "entity_count": len(ents),
            "saved": saved,
            "issues": issues,
        }

    @tool(category="workflow")
    def validation_check(self) -> dict:
        """Run server-side drawing validation checks (layer 0, zero-length entities, duplicates, text heights, save status)."""
        return self.call(lambda: self._preflight_scan(self._require_binding(write=False)), "validation_check")

    @tool(category="workflow")
    def drawing_preflight(self) -> dict:
        """Run a full preflight check (validation + layout/viewport audit) before plotting or delivery."""
        def run() -> dict:
            b = self._require_binding(write=False)
            scan = self._preflight_scan(b)
            layouts = self.ad.items(b.doc.Layouts)
            paper_layouts = [str(l.Name) for l in layouts if not self._is_model(l)]
            scan["paper_layouts"] = paper_layouts
            if not paper_layouts:
                scan["issues"].append({"code": "no_paper_layout", "severity": "warning"})
            return scan

        return self.call(run, "drawing_preflight")

    @tool(category="workflow")
    def drawing_scale_check(self, target_scale: float = 100.0) -> dict:
        """Check INSUNITS vs model extents, text heights vs target_scale (e.g. 100 for 1:100), and paper viewport scales."""
        sc = positive(target_scale, "target_scale")

        def run() -> dict:
            b = self._require_binding(write=False)
            try:
                insunits = int(b.doc.GetVariable("INSUNITS"))
            except Exception:
                insunits = None
            ents = self._model_entities(b)
            lo, hi = [math.inf, math.inf], [-math.inf, -math.inf]
            text_hs: list[float] = []
            for e in ents:
                try:
                    mn, mx = self.ad.bounding_box(e)
                    lo[0], lo[1] = min(lo[0], mn[0]), min(lo[1], mn[1])
                    hi[0], hi[1] = max(hi[0], mx[0]), max(hi[1], mx[1])
                except Exception:
                    pass
                if "text" in str(e.EntityName).lower():
                    try:
                        text_hs.append(float(e.Height))
                    except Exception:
                        pass
            extents = None if math.isinf(lo[0]) else {"width": hi[0] - lo[0], "height": hi[1] - lo[1], "min": lo, "max": hi}
            vps = []
            for lay in self.ad.items(b.doc.Layouts):
                if self._is_model(lay):
                    continue
                for e in self.ad.items(lay.Block):
                    if "viewport" in str(e.EntityName).lower():
                        try:
                            vps.append({"layout": str(lay.Name), "handle": str(e.Handle), "scale": float(e.CustomScale)})
                        except Exception:
                            pass
            warnings = []
            if insunits == 0:
                warnings.append("INSUNITS=0 (unitless): set 4=mm, 5=cm or 6=m")
            if text_hs and insunits == 4:  # mm: 2.5mm paper height -> 2.5 * scale
                expected_h = 2.5 * sc / 100.0
                if min(text_hs) < expected_h * 0.1:
                    warnings.append(f"very small text height {min(text_hs)} for 1:{int(sc)}")
            return {
                "insunits": insunits,
                "target_scale": sc,
                "extents": extents,
                "text_heights": sorted(set(round(h, 4) for h in text_hs)),
                "viewports": vps,
                "warnings": warnings,
                "ok": not warnings,
            }

        return self.call(run, "drawing_scale_check")

    @tool(category="workflow")
    def drawing_topology_check(self, snap_tol: float = 1e-3, layer: str | None = None) -> dict:
        """Check 2D linework topology: dangling endpoints, open polylines and crossing self-intersections."""
        tol = positive(snap_tol, "snap_tol")

        def run() -> dict:
            b = self._require_binding(write=False)
            segs: list[tuple[tuple[float, float], tuple[float, float], str]] = []
            open_polylines: list[str] = []
            for e in self._model_entities(b):
                if layer and str(e.Layer).lower() != layer.lower():
                    continue
                sh = self.ad.shape(e)
                h = str(e.Handle)
                if sh.get("kind") == "polyline" and not sh.get("closed"):
                    open_polylines.append(h)
                for a, bp in geom2.shape_segments(sh):
                    segs.append((a, bp, h))
            # degree count per snapped vertex
            nodes: list[tuple[float, float]] = []
            deg: list[int] = []

            def node_id(p: tuple[float, float]) -> int:
                for i, np in enumerate(nodes):
                    if math.hypot(p[0] - np[0], p[1] - np[1]) <= tol:
                        return i
                nodes.append(p)
                deg.append(0)
                return len(nodes) - 1

            for a, bp, _ in segs:
                u, v = node_id(a), node_id(bp)
                if u != v:
                    deg[u] += 1
                    deg[v] += 1
            dangling = [[nodes[i][0], nodes[i][1]] for i, d in enumerate(deg) if d == 1]
            # interior crossing intersections
            crossings: list[list[float]] = []
            n = len(segs)
            for i in range(min(n, 300)):
                a1, b1, _ = segs[i]
                for j in range(i + 1, min(n, 300)):
                    a2, b2, _ = segs[j]
                    for ix, iy in geom2._line_line(a1, b1, a2, b2, False, False):
                        if not any(math.hypot(ix - p[0], iy - p[1]) <= tol * 2 for p in (a1, b1, a2, b2)):
                            crossings.append([ix, iy])
            return {
                "segment_count": len(segs),
                "dangling_endpoints": len(dangling),
                "dangling_sample": dangling[:30],
                "open_polylines": open_polylines[:50],
                "interior_crossings": len(crossings),
                "clean": len(dangling) == 0 and len(crossings) == 0,
            }

        return self.call(run, "drawing_topology_check")

    @tool(category="workflow")
    def drawing_diff(self, baseline_path: str | None = None, save_snapshot: str | None = None) -> dict:
        """Compare the bound drawing against a JSON snapshot or another DWG in the work folder (opened read-only), or save a snapshot."""
        cur = self.drawing_info()["summary"]
        if save_snapshot:
            target = self.paths.resolve_target(save_snapshot, for_write=True, overwrite=True, suffixes={".json"})
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(cur, indent=2, ensure_ascii=False), encoding="utf-8")
            self.paths.record_produced(target)
            return {"saved_snapshot": str(target), "summary": cur}
        if not baseline_path:
            raise CadError("invalid_argument", "provide baseline_path (.json or .dwg in workdir) or save_snapshot")
        target = self.paths.resolve_target(baseline_path, for_write=False, suffixes={".json", ".dwg"})
        if target.suffix.lower() == ".json":
            base = json.loads(target.read_text(encoding="utf-8"))
        else:
            def read_dwg() -> dict:
                doc = self._app().Documents.Open(str(target), True)
                try:
                    by_type: dict[str, int] = {}
                    by_layer: dict[str, int] = {}
                    ents = self.ad.items(doc.ModelSpace)
                    for e in ents:
                        t, l = str(e.EntityName), str(e.Layer)
                        by_type[t] = by_type.get(t, 0) + 1
                        by_layer[l] = by_layer.get(l, 0) + 1
                    layers = sorted(str(l.Name) for l in self.ad.items(doc.Layers))
                    return {"entity_count": len(ents), "by_type": by_type, "by_layer": by_layer, "layers": layers}
                finally:
                    doc.Close(False)

            base = self.call(read_dwg, "drawing_diff.read_dwg")
        diffs: dict[str, Any] = {}
        if base.get("entity_count") != cur.get("entity_count"):
            diffs["entity_count"] = {"baseline": base.get("entity_count"), "current": cur.get("entity_count")}
        added_layers = sorted(set(cur.get("layers", [])) - set(base.get("layers", [])))
        removed_layers = sorted(set(base.get("layers", [])) - set(cur.get("layers", [])))
        if added_layers or removed_layers:
            diffs["layers"] = {"added": added_layers, "removed": removed_layers}
        for key in ("by_type", "by_layer"):
            bmap, cmap = base.get(key, {}), cur.get(key, {})
            delta = {}
            for k in sorted(set(bmap) | set(cmap)):
                if bmap.get(k, 0) != cmap.get(k, 0):
                    delta[k] = {"baseline": bmap.get(k, 0), "current": cmap.get(k, 0)}
            if delta:
                diffs[key] = delta
        return {"baseline": str(target), "equal": not diffs, "differences": diffs}

    @tool(category="workflow")
    def drawing_verify_requirements(self, requirements: list[dict[str, Any]]) -> dict:
        """Verify a list of drawing requirements: layer_exists, min_count, max_count, text_contains, block_exists, layout_exists."""
        if not isinstance(requirements, list) or not requirements:
            raise CadError("invalid_argument", "requirements must be a non-empty list of rule dicts")

        def run() -> dict:
            b = self._require_binding(write=False)
            summary = self._summary(b)
            layers_low = {l.lower() for l in summary["layers"]}
            blocks_low = {str(bl.Name).lower() for bl in self.ad.items(b.doc.Blocks)}
            layouts_low = {str(ly.Name).lower() for ly in self.ad.items(b.doc.Layouts)}
            texts = []
            for e in self._model_entities(b):
                try:
                    texts.append(str(e.TextString))
                except Exception:
                    pass
            results = []
            for i, req in enumerate(requirements):
                kind = str(req.get("type", "")).lower()
                ok = False
                detail = ""
                if kind == "layer_exists":
                    name = str(req.get("name", ""))
                    ok = name.lower() in layers_low
                    detail = f"layer {name!r}"
                elif kind == "min_count":
                    n = int(req.get("count", 1))
                    lay = req.get("layer")
                    got = summary["by_layer"].get(lay, 0) if lay else summary["entity_count"]
                    ok = got >= n
                    detail = f"got {got} >= {n}"
                elif kind == "max_count":
                    n = int(req.get("count", 0))
                    lay = req.get("layer")
                    got = summary["by_layer"].get(lay, 0) if lay else summary["entity_count"]
                    ok = got <= n
                    detail = f"got {got} <= {n}"
                elif kind == "text_contains":
                    needle = str(req.get("text", ""))
                    ok = any(needle.lower() in t.lower() for t in texts)
                    detail = f"text contains {needle!r}"
                elif kind == "block_exists":
                    name = str(req.get("name", ""))
                    ok = name.lower() in blocks_low
                    detail = f"block {name!r}"
                elif kind == "layout_exists":
                    name = str(req.get("name", ""))
                    ok = name.lower() in layouts_low
                    detail = f"layout {name!r}"
                else:
                    raise CadError("invalid_argument", f"requirements[{i}]: unknown type {kind!r}")
                results.append({"index": i, "type": kind, "passed": ok, "detail": detail})
            return {"all_passed": all(r["passed"] for r in results), "results": results}

        return self.call(run, "drawing_verify_requirements")

    @tool(category="workflow")
    def drawing_understand(self) -> dict:
        """Return a structured architectural/engineering overview of the bound drawing (extents, layers, blocks, texts, layouts)."""
        def run() -> dict:
            b = self._require_binding(write=False)
            summary = self._summary(b)
            units = self._units(b.doc)
            ents = self._model_entities(b)
            lo, hi = [math.inf, math.inf], [-math.inf, -math.inf]
            texts: list[str] = []
            for e in ents:
                try:
                    mn, mx = self.ad.bounding_box(e)
                    lo[0], lo[1] = min(lo[0], mn[0]), min(lo[1], mn[1])
                    hi[0], hi[1] = max(hi[0], mx[0]), max(hi[1], mx[1])
                except Exception:
                    pass
                try:
                    t = str(e.TextString)
                    if t:
                        texts.append(t)
                except Exception:
                    pass
            blocks = [str(bl.Name) for bl in self.ad.items(b.doc.Blocks) if not str(bl.Name).startswith("*")]
            layouts = [str(l.Name) for l in self.ad.items(b.doc.Layouts)]
            return {
                "document": b.describe(),
                "units": units,
                "summary": summary,
                "extents": None if math.isinf(lo[0]) else {"min": lo, "max": hi, "width": hi[0] - lo[0], "height": hi[1] - lo[1]},
                "blocks": sorted(blocks),
                "layouts": layouts,
                "sample_texts": texts[:40],
            }

        return self.call(run, "drawing_understand")

    @tool(category="workflow")
    def drawing_plan(self, spec: dict[str, Any]) -> dict:
        """Validate a high-level drawing specification and return an ordered list of MCP operations."""
        if not isinstance(spec, dict):
            raise CadError("invalid_argument", "spec must be a dict")
        ops: list[dict[str, Any]] = []
        if spec.get("standard"):
            ops.append({"step": len(ops) + 1, "tool": "drawing_apply_standard", "args": {"standard": spec["standard"]}})
        for lay in spec.get("layers", []):
            if isinstance(lay, str):
                ops.append({"step": len(ops) + 1, "tool": "layer_create", "args": {"name": lay}})
            elif isinstance(lay, dict) and lay.get("name"):
                ops.append({"step": len(ops) + 1, "tool": "layer_create", "args": lay})
        for w in spec.get("walls", []):
            ops.append({"step": len(ops) + 1, "tool": "arch_wall", "args": w})
        for r in spec.get("rooms", []):
            ops.append({"step": len(ops) + 1, "tool": "arch_room", "args": r})
        for ent in spec.get("entities", []):
            if isinstance(ent, dict) and ent.get("op"):
                ops.append({"step": len(ops) + 1, "tool": "batch_execute", "args": {"operations": [ent]}})
        if spec.get("sheet"):
            ops.append({"step": len(ops) + 1, "tool": "sheet_frame", "args": spec["sheet"]})
        if spec.get("titleblock"):
            ops.append({"step": len(ops) + 1, "tool": "titleblock_apply", "args": spec["titleblock"]})
        if spec.get("finalize"):
            ops.append({"step": len(ops) + 1, "tool": "drawing_finalize", "args": {}})
        return {"valid": True, "operation_count": len(ops), "operations": ops}

    @tool(category="workflow")
    def drawing_critique(self, target_scale: float = 100.0) -> dict:
        """Run preflight, topology and scale checks together and compute a 0..100 quality score with recommendations."""
        pre = self.drawing_preflight()
        topo = self.drawing_topology_check()
        scale = self.drawing_scale_check(target_scale=target_scale)
        score = 100
        recs: list[str] = []
        for iss in pre["issues"]:
            if iss["severity"] == "error":
                score -= 20
                recs.append(f"Fix error: {iss['code']}")
            elif iss["severity"] == "warning":
                score -= 8
                recs.append(f"Review warning: {iss['code']}")
        if topo["dangling_endpoints"] > 0:
            score -= min(15, topo["dangling_endpoints"])
            recs.append(f"Close or trim {topo['dangling_endpoints']} dangling endpoint(s)")
        if topo["interior_crossings"] > 0:
            score -= min(15, topo["interior_crossings"] * 3)
            recs.append(f"Check {topo['interior_crossings']} interior line crossing(s)")
        for w in scale["warnings"]:
            score -= 5
            recs.append(w)
        score = max(0, min(100, score))
        return {"score": score, "preflight": pre, "topology": topo, "scale": scale, "recommendations": recs}

    @tool(category="workflow")
    def drawing_refine(self, remove_zero_length: bool = True, remove_duplicates: bool = True,
                       move_layer0_to: str | None = None) -> dict:
        """Apply safe automatic cleanup fixes (zero-length removal, duplicate removal, optional layer-0 reassignment) inside a transaction."""
        if move_layer0_to is not None:
            validate_layer_name(move_layer0_to)
        started_tx = self.tx is None
        if started_tx:
            self.transaction_begin("drawing_refine")
        try:
            def go(b: Binding) -> dict:
                scan = self._preflight_scan(b)
                removed_zero: list[str] = []
                removed_dups: list[str] = []
                moved_l0: list[str] = []
                by_code = {i["code"]: i for i in scan["issues"]}
                if remove_zero_length and "zero_length_entities" in by_code:
                    for h in by_code["zero_length_entities"]["handles"]:
                        try:
                            self._delete(self._by_handle(b, h))
                            removed_zero.append(h)
                        except Exception:
                            pass
                if remove_duplicates and "duplicate_entities" in by_code:
                    for _, dup_h in by_code["duplicate_entities"]["pairs"]:
                        try:
                            self._delete(self._by_handle(b, dup_h))
                            removed_dups.append(dup_h)
                        except Exception:
                            pass
                if move_layer0_to and "entities_on_layer_0" in by_code:
                    self._ensure_layer(b, move_layer0_to)
                    for h in by_code["entities_on_layer_0"]["handles"]:
                        try:
                            e = self._by_handle(b, h)
                            self._tx_before_modify(e)
                            e.Layer = move_layer0_to
                            self._update(e)
                            moved_l0.append(h)
                        except Exception:
                            pass
                return {"removed_zero_length": removed_zero, "removed_duplicates": removed_dups, "moved_from_layer0": moved_l0}

            res = self._write(go, "drawing_refine")
            if started_tx:
                self.transaction_commit()
            return res
        except Exception:
            if started_tx and self.tx is not None:
                self.transaction_rollback()
            raise

    @tool(category="workflow")
    def drawing_finalize(self, save_name: str | None = None, overwrite: bool = True) -> dict:
        """Finalize the bound drawing: purge unused definitions, audit database, zoom extents, and save (inside work folder)."""
        self._no_tx("drawing_finalize")
        purged = self.drawing_purge()
        audited = self.drawing_audit(fix_errors=True)
        try:
            zoomed = self.view_zoom_extents()
        except Exception:
            zoomed = {"zoom": "skipped"}
        saved = None
        if save_name:
            saved = self.drawing_save_as(save_name, overwrite=overwrite)
        elif self.binding and self.binding.full_name and self.paths.produced_by_us(Path(self.binding.full_name)):
            saved = self.drawing_save()
        return {"purged": purged, "audited": audited, "zoomed": zoomed, "saved": saved}

    @tool(category="workflow")
    def drawing_deliver(self, base_name: str, layout: str | None = None,
                        overwrite: bool = False) -> dict:
        """Deliver a complete package (DWG + DXF + PDF + SHA-256 JSON manifest) inside the server's work folder."""
        self._no_tx("drawing_deliver")
        safe = re.sub(r"[^A-Za-z0-9_\-]", "_", str(base_name).strip())
        if not safe:
            raise CadError("invalid_argument", "base_name must be a non-empty file stem")
        dxf = self.drawing_export_dxf(f"{safe}.dxf", overwrite=overwrite)
        pdf = self.drawing_export_pdf(f"{safe}.pdf", layout=layout, overwrite=overwrite)
        dwg = self.drawing_save_as(f"{safe}.dwg", overwrite=overwrite)
        files = []
        for label, rec in (("dwg", dwg), ("dxf", dxf), ("pdf", pdf)):
            p = Path(rec["path"])
            files.append({"kind": label, "name": p.name, "path": str(p), "bytes": p.stat().st_size, "sha256": _sha256(p)})
        manifest_path = self.paths.resolve_target(f"{safe}_manifest.json", for_write=True, overwrite=overwrite, suffixes={".json"})
        manifest = {"base_name": safe, "document": self.binding.name if self.binding else None, "files": files}
        manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
        self.paths.record_produced(manifest_path)
        return {"manifest_path": str(manifest_path), "files": files}

    @tool(category="workflow")
    def dimension_auto(self, handles: list[str], offset: float = 20.0, layer: str | None = None) -> dict:
        """Automatically add linear/aligned/radial dimensions to the given lines, circles and polylines."""
        hs = _hs(handles)
        off = positive(offset, "offset")
        if layer is not None:
            validate_layer_name(layer)

        def go(b: Binding) -> dict:
            created: list[str] = []
            for h in hs:
                e = self._by_handle(b, h)
                sh = self.ad.shape(e)
                k = sh.get("kind")
                if k == "line":
                    s, en = sh["start"], sh["end"]
                    dx, dy = en[0] - s[0], en[1] - s[1]
                    ln = math.hypot(dx, dy)
                    if ln < 1e-6:
                        continue
                    mx, my = (s[0] + en[0]) / 2.0 - dy / ln * off, (s[1] + en[1]) / 2.0 + dx / ln * off
                    d = self._build(self._space(b), "dim_aligned", {"p1": tuple(s), "p2": tuple(en), "text_location": (mx, my, 0.0)})
                    self._tx_created(d)
                    self._apply_common(d, layer, None)
                    created.append(str(d.Handle))
                elif k == "circle":
                    c, r = sh["center"], sh["radius"]
                    d = self._build(self._space(b), "dim_radial", {
                        "center": tuple(c), "chord_point": (c[0] + r, c[1], c[2]), "leader_length": off,
                    })
                    self._tx_created(d)
                    self._apply_common(d, layer, None)
                    created.append(str(d.Handle))
                elif k == "polyline":
                    for a, bp in geom2.shape_segments(sh):
                        dx, dy = bp[0] - a[0], bp[1] - a[1]
                        ln = math.hypot(dx, dy)
                        if ln < 1e-6:
                            continue
                        mx, my = (a[0] + bp[0]) / 2.0 - dy / ln * off, (a[1] + bp[1]) / 2.0 + dx / ln * off
                        d = self._build(self._space(b), "dim_aligned", {
                            "p1": (a[0], a[1], 0.0), "p2": (bp[0], bp[1], 0.0), "text_location": (mx, my, 0.0),
                        })
                        self._tx_created(d)
                        self._apply_common(d, layer, None)
                        created.append(str(d.Handle))
            return {"count": len(created), "handles": created}

        return self._write(go, "dimension_auto")

    @tool(category="workflow")
    def entity_select_smart(self, query: str, limit: int = 200) -> dict:
        """Select entities matching a natural query string (e.g. 'lines on Muri', 'circles radius>20', 'text Soggiorno')."""
        q = str(query or "").strip()
        if not q:
            raise CadError("invalid_argument", "query must be a non-empty string")
        ql = q.lower()
        type_map = {
            "line": "line", "lines": "line", "linee": "line",
            "circle": "circle", "circles": "circle", "cerchi": "circle",
            "arc": "arc", "arcs": "arc", "archi": "arc",
            "polyline": "polyline", "polylines": "polyline", "polilinee": "polyline",
            "text": "text", "texts": "text", "testi": "text", "mtext": "mtext",
            "hatch": "hatch", "hatches": "hatch", "tratteggi": "hatch",
            "block": "blockreference", "blocks": "blockreference", "blocchi": "blockreference",
            "dimension": "dimension", "dimensions": "dimension", "quote": "dimension",
        }
        want_type = next((v for k, v in type_map.items() if re.search(rf"\b{k}\b", ql)), None)
        m_lay = re.search(r"(?:on|layer|su)\s+([A-Za-z0-9_\-À-ÿ]+)", q, flags=re.IGNORECASE)
        want_layer = m_lay.group(1) if m_lay else None
        m_minr = re.search(r"radius\s*>\s*([0-9.]+)", ql)
        min_r = float(m_minr.group(1)) if m_minr else None

        def run() -> dict:
            b = self._require_binding(write=False)
            out = []
            for e in self._model_entities(b):
                info = self.entity_info(e)
                tl = (info["type"] or "").lower()
                if want_type:
                    if want_type == "blockreference":
                        if "blockreference" not in tl and "blockinsert" not in tl:
                            continue
                    elif want_type not in tl:
                        continue
                if want_layer and (info["layer"] or "").lower() != want_layer.lower():
                    continue
                if min_r is not None:
                    try:
                        if float(e.Radius) <= min_r:
                            continue
                    except Exception:
                        continue
                out.append(info)
                if len(out) >= limit:
                    break
            return {"query": q, "parsed": {"type": want_type, "layer": want_layer, "min_radius": min_r},
                    "count": len(out), "entities": out}

        return self.call(run, "entity_select_smart")
