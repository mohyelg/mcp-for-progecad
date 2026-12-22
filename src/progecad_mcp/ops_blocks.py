"""Blocks, attributes and hatches.

ActiveX members used: Blocks.Add(InsertionPoint, Name) As Block,
Block.Add*(...) (same creation methods as ModelSpace, incl. AddAttributeDef(
Height, Mode, Prompt, InsertionPoint, Tag, Value)), Block.AddItems(
SelectionSet, DeleteOriginals=True), Block.IsLayout/IsXRef/Name/Count/Delete,
ModelSpace.InsertBlock(Point, Name, X, Y, Z, Rotation) As BlockInsert,
BlockInsert.GetAttributes() As Attributes, Attribute.TagString/TextString,
BlockInsert.Explode() As SelectionSet, ModelSpace.AddHatch(HatchType,
PatternName, Associativity), Hatch.AppendOuterLoop(Variant) / ApplyHatch(
SelectionSet, Points), Hatch.SetPattern/PatternScale/PatternAngle/Area.
"""

from __future__ import annotations

from typing import Any

from .adapter import VIC_HATCH_PREDEFINED
from .common import Binding, color_index, handle, handles, num, positive, pt, validate_layer_name, validate_table_name
from .errors import CadError
from .parsing import parse

BLOCK_ITEM_KINDS = ("line", "circle", "arc", "polyline", "rectangle", "point", "text", "mtext", "attribute")


def _is_insert(ent: Any) -> bool:
    try:
        n = str(ent.EntityName).lower()
    except Exception:
        return False
    return "blockreference" in n or n in ("acdbblockreference", "insert", "blockinsert")


class BlockOps:
    # ------------------------------------------------------------------ blocks
    def _block(self, b: Binding, name: str) -> Any:
        try:
            blk = b.doc.Blocks.Item(name)
        except Exception:
            blk = None
        if blk is None:
            raise CadError("not_found", f"block {name!r} not defined")
        return blk

    def block_list(self, include_layouts: bool = False) -> dict:
        def run() -> dict:
            b = self._require_binding(write=False)
            refs: dict[str, int] = {}
            for e in self._model_entities(b):
                if _is_insert(e):
                    n = str(e.Name)
                    refs[n] = refs.get(n, 0) + 1
            out = []
            for blk in self.ad.items(b.doc.Blocks):
                name = str(blk.Name)
                is_layout = bool(getattr(blk, "IsLayout", False))
                if not include_layouts and (is_layout or name.startswith("*")):
                    continue
                rec = {"name": name, "entities": int(blk.Count), "references_in_model": refs.get(name, 0)}
                try:
                    rec["is_xref"] = bool(blk.IsXRef)
                except Exception:
                    pass
                out.append(rec)
            return {"blocks": out}

        return self.call(run, "block_list")

    def block_define(self, name: str, base_point, items: list[dict], replace: bool = False) -> dict:
        name = validate_table_name(name, "block")
        base = pt(base_point, "base_point")
        if not isinstance(items, list) or not items:
            raise CadError("invalid_argument", "items must be a non-empty list of {kind: ..., ...}")
        parsed = []
        for i, it in enumerate(items):
            if not isinstance(it, dict) or it.get("kind") not in BLOCK_ITEM_KINDS:
                raise CadError("invalid_argument", f"items[{i}].kind must be one of {BLOCK_ITEM_KINDS}")
            raw = {k: v for k, v in it.items() if k not in ("kind", "layer", "color")}
            parsed.append((it["kind"], parse(it["kind"], raw), it.get("layer"), it.get("color")))

        def go(b: Binding) -> dict:
            existing = None
            try:
                existing = b.doc.Blocks.Item(name)
            except Exception:
                pass
            if existing is not None:
                if not replace:
                    raise CadError("invalid_argument", f"block {name!r} already exists (pass replace=true to redefine an unused block)")
                if any(_is_insert(e) and str(e.Name).lower() == name.lower() for e in self.ad.items(b.doc.ModelSpace)):
                    raise CadError("invalid_argument", f"block {name!r} is referenced; redefining it is not supported")
                existing.Delete()
            blk = b.doc.Blocks.Add(self.ad.point(base), name)
            self._tx_note("blocks_created", name)
            tags = []
            for kind, a, layer, color in parsed:
                ent = self._build(blk, kind, a)
                self._apply_common(ent, layer, color)
                if kind == "attribute":
                    tags.append(a["tag"])
            return {"name": name, "entities": int(blk.Count), "attribute_tags": tags}

        return self._write(go, "block_define")

    def block_create_from_entities(self, name: str, base_point, handles_: list[str], delete_originals: bool = False) -> dict:
        name = validate_table_name(name, "block")
        base = pt(base_point, "base_point")
        hs = handles(handles_)
        if delete_originals and self.tx is not None:
            raise CadError("transaction_open", "delete_originals=true cannot be rolled back; use it outside a transaction")

        def go(b: Binding) -> dict:
            existing = None
            try:
                existing = b.doc.Blocks.Item(name)
            except Exception:
                existing = None
            if existing is not None:
                raise CadError("invalid_argument", f"block {name!r} already exists")
            ents = [self._by_handle(b, h) for h in hs]
            blk = b.doc.Blocks.Add(self.ad.point(base), name)
            self._tx_note("blocks_created", name)
            ss = self.ad.selection_set(b.doc, ents, "PCMCP_BLOCK")
            try:
                blk.AddItems(ss, bool(delete_originals))
            finally:
                try:
                    ss.Delete()
                except Exception:
                    pass
            return {"name": name, "entities": int(blk.Count), "originals_deleted": bool(delete_originals)}

        return self._write(go, "Block.AddItems")

    def block_insert(self, name: str, insertion, scale: float = 1.0, rotation_deg: float = 0.0,
                     attributes: dict | None = None, layer: str | None = None, color: int | None = None) -> dict:
        name = validate_table_name(name, "block")
        p = pt(insertion, "insertion")
        s = positive(scale, "scale")
        rot = num(rotation_deg, "rotation_deg")
        attrs = _attr_values(attributes)

        def go(b: Binding) -> dict:
            blk = self._block(b, name)
            if attrs:
                # refuse unknown tags BEFORE writing anything, so nothing half-done is left behind
                known = self._attdef_tags(blk)
                unknown = sorted({k.upper() for k in attrs} - known)
                if unknown:
                    raise CadError("invalid_argument", f"block {name!r} has no attribute(s) {unknown}",
                                   known_tags=sorted(known))
            ins = self._space(b).InsertBlock(self.ad.point(p), name, s, s, s, self.ad.angle_out(rot))
            self._tx_created(ins)
            self._apply_common(ins, layer, color)
            applied, unknown = self._set_attrs(ins, attrs)
            self._update(ins)
            info = self.entity_info(ins)
            info.update({"block": name, "attributes": self._get_attrs(ins), "attributes_set": applied, "unknown_tags": unknown})
            return info

        return self._write(go, "InsertBlock")

    def _attdef_tags(self, blk: Any) -> set[str]:
        """Tags of the non-constant attribute definitions in a block definition."""
        tags = set()
        for e in self.ad.items(blk):
            try:
                en = str(e.EntityName).lower()
                if ("attributedef" in en or "attdef" in en) and not (int(e.Mode) & 2):
                    tags.add(str(e.TagString).upper())
            except Exception:
                continue
        return tags

    def _get_attrs(self, ins: Any) -> dict:
        out = {}
        try:
            for a in self.ad.items(ins.GetAttributes()):
                out[str(a.TagString)] = str(a.TextString)
        except Exception:
            pass
        return out

    def _set_attrs(self, ins: Any, values: dict) -> tuple[list[str], list[str]]:
        if not values:
            return [], []
        wanted = {k.upper(): v for k, v in values.items()}
        applied = []
        for a in self.ad.items(ins.GetAttributes()):
            tag = str(a.TagString).upper()
            if tag in wanted:
                a.TextString = wanted[tag]
                try:
                    a.Update()
                except Exception:
                    pass
                applied.append(tag)
        return applied, sorted(set(wanted) - set(applied))

    def block_get_attributes(self, handle_: str) -> dict:
        h = handle(handle_)

        def run() -> dict:
            b = self._require_binding(write=False)
            ins = self._by_handle(b, h)
            if not _is_insert(ins):
                raise CadError("invalid_argument", f"{h} is not a block reference")
            return {"handle": h, "block": str(ins.Name), "attributes": self._get_attrs(ins)}

        return self.call(run, "GetAttributes")

    def block_set_attributes(self, handle_: str, values: dict) -> dict:
        h = handle(handle_)
        vals = _attr_values(values)
        if not vals:
            raise CadError("invalid_argument", "values must be a non-empty {TAG: text} object")

        def go(b: Binding) -> dict:
            ins = self._by_handle(b, h)
            if not _is_insert(ins):
                raise CadError("invalid_argument", f"{h} is not a block reference")
            self._tx_before_modify(ins)
            applied, unknown = self._set_attrs(ins, vals)
            if unknown:
                raise CadError("not_found", f"block reference has no attribute(s) {unknown}", available=list(self._get_attrs(ins)))
            self._update(ins)
            return {"handle": h, "attributes": self._get_attrs(ins), "set": applied}

        return self._write(go, "set attributes")

    def block_explode(self, handle_: str, delete_original: bool = True) -> dict:
        h = handle(handle_)

        def go(b: Binding) -> dict:
            ins = self._by_handle(b, h)
            try:
                parts = ins.Explode()
            except AttributeError:
                raise CadError("unsupported", f"{ins.EntityName} cannot be exploded through the API") from None
            new = []
            for o in self.ad.items(parts):
                self._tx_created(o)
                new.append(str(o.Handle))
            mode = self._delete(ins) if delete_original else "kept"
            return {"source": h, "new_handles": new, "original": mode}

        return self._write(go, "Explode")

    def block_find_references(self, name: str) -> dict:
        name = validate_table_name(name, "block")

        def run() -> dict:
            b = self._require_binding(write=False)
            refs = []
            for e in self._model_entities(b):
                if _is_insert(e) and str(e.Name).lower() == name.lower():
                    info = self.entity_info(e)
                    try:
                        info["insertion"] = self.ad.read_point(e.InsertionPoint)
                    except Exception:
                        pass
                    info["attributes"] = self._get_attrs(e)
                    refs.append(info)
            return {"block": name, "count": len(refs), "references": refs}

        return self.call(run, "find references")

    # ------------------------------------------------------------------ hatch
    def hatch_create(self, boundary_handles: list[str] | None = None, points: list | None = None, pattern: str = "ANSI31",
                     scale: float = 1.0, angle_deg: float = 0.0, associative: bool = True,
                     layer: str | None = None, color: int | None = None, keep_boundary: bool = True) -> dict:
        if (boundary_handles is None) == (points is None):
            raise CadError("invalid_argument", "give exactly one of boundary_handles (closed entities) or points (polygon)")
        hs = handles(boundary_handles, "boundary_handles", 50) if boundary_handles is not None else None
        poly = parse("polyline", {"points": points, "closed": True}) if points is not None else None
        if poly is not None and len(poly["points"]) < 3:
            raise CadError("invalid_argument", "a hatch polygon needs at least 3 points")
        pat = _pattern(pattern)
        sc, ang = positive(scale, "scale"), num(angle_deg, "angle_deg")
        if layer is not None:
            validate_layer_name(layer)
        if color is not None:
            color_index(color)

        def go(b: Binding) -> dict:
            space = self._space(b)
            created_boundary = None
            if hs is not None:
                bounds = [self._by_handle(b, h) for h in hs]
            else:
                created_boundary = self._build(space, "polyline", poly)
                self._tx_created(created_boundary)
                self._apply_common(created_boundary, layer, None)
                bounds = [created_boundary]
            hatch = space.AddHatch(VIC_HATCH_PREDEFINED, pat, bool(associative))
            self._tx_created(hatch)
            try:
                hatch.PatternScale = sc
                if ang:
                    hatch.PatternAngle = self.ad.angle_out(ang)
            except Exception:
                pass
            seed = None
            if poly is not None:
                xs = [p[0] for p in poly["points"]]
                ys = [p[1] for p in poly["points"]]
                seed = (sum(xs) / len(xs), sum(ys) / len(ys), 0.0)
            self.ad.hatch_boundary(b.doc, hatch, bounds, seed)
            self._apply_common(hatch, layer, color)
            self._update(hatch)
            info = self.entity_info(hatch)
            info["pattern"] = pat
            try:
                info["area"] = float(hatch.Area)
            except Exception:
                info["area"] = None
            if created_boundary is not None:
                if keep_boundary:
                    info["boundary_handle"] = str(created_boundary.Handle)
                else:
                    self._delete(created_boundary)
            return info

        return self._write(go, "AddHatch")

    def hatch_edit(self, handle_: str, pattern: str | None = None, scale: float | None = None, angle_deg: float | None = None) -> dict:
        h = handle(handle_)
        pat = _pattern(pattern) if pattern is not None else None
        sc = positive(scale, "scale") if scale is not None else None
        ang = num(angle_deg, "angle_deg") if angle_deg is not None else None

        def go(b: Binding) -> dict:
            hatch = self._by_handle(b, h)
            if "hatch" not in str(hatch.EntityName).lower():
                raise CadError("invalid_argument", f"{h} is not a hatch")
            self._tx_before_modify(hatch)
            if pat is not None:
                hatch.SetPattern(VIC_HATCH_PREDEFINED, pat)
            if sc is not None:
                hatch.PatternScale = sc
            if ang is not None:
                hatch.PatternAngle = self.ad.angle_out(ang)
            self._update(hatch)
            return {"handle": h, "pattern": str(hatch.PatternName), "scale": float(hatch.PatternScale),
                    "angle_deg": round(self.ad.angle_in(hatch.PatternAngle), 9)}

        return self._write(go, "hatch_edit")


def _pattern(p: Any) -> str:
    if not isinstance(p, str) or not p.strip() or len(p) > 64 or any(c in p for c in '<>/\\":;?*|=`,'):
        raise CadError("invalid_argument", "pattern must be a predefined hatch pattern name such as ANSI31, SOLID, AR-CONC, AR-B816")
    return p.strip().upper()


def _attr_values(values: Any) -> dict:
    if values is None:
        return {}
    if not isinstance(values, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in values.items()):
        raise CadError("invalid_argument", "attributes must be an object of {TAG: text}")
    return values
