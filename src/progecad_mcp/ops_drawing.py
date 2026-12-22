"""Drawing settings, properties, variables, layers, styles, views, UCS, layouts/spaces,
xrefs, images, layer states, templates/standards, batch plotting and data/BOM extraction.

All file paths stay inside the server's work folder via ``PathPolicy``.
``system_set_variable`` strictly whitelists drawing-saved variables only (never global profile state).
``system_preferences_get`` is strictly read-only.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .common import (
    Binding,
    color_index,
    handle as _h,
    handles as _hs,
    num,
    positive,
    pt,
    validate_layer_name,
    validate_table_name,
)
from .errors import CadError
from .registry import tool

# Whitelist of drawing-saved system variables safe for Document.SetVariable (never global profile state)
DRAWING_SAVED_SYSVARS: dict[str, tuple[type | tuple[type, ...], str]] = {
    "INSUNITS": (int, "Unita' di inserimento blocchi (0=senza unita', 4=mm, 5=cm, 6=m)."),
    "MEASUREMENT": (int, "Sistema di misura del disegno (0=imperiale, 1=metrico)."),
    "LUNITS": (int, "Formato unita' lineari (1=scientifico, 2=decimale, 3=ingegneristico, 4=architettonico, 5=frazionario)."),
    "LUPREC": (int, "Precisione decimale delle unita' lineari (0..8)."),
    "AUNITS": (int, "Formato unita' angolari (0=gradi decimali, 1=g/m/s, 2=gradi centesimali, 3=radianti)."),
    "AUPREC": (int, "Precisione decimale delle unita' angolari (0..8)."),
    "ANGBASE": ((int, float), "Direzione dell'angolo zero (gradi)."),
    "ANGDIR": (int, "Direzione positiva degli angoli (0=antiorario, 1=orario)."),
    "LTSCALE": ((int, float), "Fattore di scala globale del tipo di linea."),
    "CELTSCALE": ((int, float), "Fattore di scala del tipo di linea per i nuovi oggetti."),
    "PSLTSCALE": (int, "Scala tipo di linea nello spazio carta (0=disattiva, 1=attiva)."),
    "DIMSCALE": ((int, float), "Fattore di scala globale delle quote."),
    "DIMTXT": ((int, float), "Altezza del testo di quota."),
    "DIMASZ": ((int, float), "Dimensione delle frecce di quota."),
    "TEXTSIZE": ((int, float), "Altezza predefinita per i nuovi testi."),
    "PDMODE": (int, "Stile grafico di visualizzazione dei punti (0..4, 32..36, 64..68, 96..100)."),
    "PDSIZE": ((int, float), "Dimensione visualizzazione dei punti."),
    "FILLMODE": (int, "Riempimento di tratteggi solidi e polilinee larghe (0=spento, 1=acceso)."),
    "MIRRTEXT": (int, "Specchiatura del testo (0=mantieni leggibile, 1=specchia)."),
    "LWDISPLAY": (int, "Visualizzazione degli spessori di linea (0=spento, 1=acceso)."),
    "ELEVATION": ((int, float), "Elevazione Z corrente per i nuovi oggetti."),
    "THICKNESS": ((int, float), "Spessore 3D corrente per i nuovi oggetti."),
    "ORTHOMODE": (int, "Modalita' ortogonale (0=spento, 1=acceso)."),
    "GRIDMODE": (int, "Visualizzazione griglia (0=spento, 1=acceso)."),
    "SNAPMODE": (int, "Snap alla griglia (0=spento, 1=acceso)."),
    "CLAYER": (str, "Nome del layer corrente."),
    "USERS1": (str, "Variabile stringa utente 1 salvata nel disegno."),
    "USERS2": (str, "Variabile stringa utente 2 salvata nel disegno."),
}

READONLY_SYSVAR_DESC: dict[str, str] = {
    "DWGCODEPAGE": "Codifica caratteri del file DWG (es. ANSI_1252).",
    "CMDACTIVE": "Bitmask dei comandi attivi (0 = nessun comando attivo).",
    "EXTMIN": "Angolo inferiore sinistro dell'estensione del disegno.",
    "EXTMAX": "Angolo superiore destro dell'estensione del disegno.",
    "LIMMIN": "Limite inferiore sinistro del disegno.",
    "LIMMAX": "Limite superiore destro del disegno.",
    "ACADVER": "Versione del formato DWG corrente.",
    "DWGNAME": "Nome del file DWG aperto.",
    "DWGPREFIX": "Percorso della cartella del file DWG.",
    "DBMOD": "Bitmask delle modifiche non salvate nel database del disegno.",
}

LAYER_TEMPLATES: dict[str, list[dict[str, Any]]] = {
    "arch_ita": [
        {"name": "A-MURI", "color": 7, "linetype": "CONTINUOUS"},
        {"name": "A-MURI-TAGLIO", "color": 1, "linetype": "CONTINUOUS"},
        {"name": "A-PORTE", "color": 3, "linetype": "CONTINUOUS"},
        {"name": "A-FINESTRE", "color": 4, "linetype": "CONTINUOUS"},
        {"name": "A-SCALE", "color": 2, "linetype": "CONTINUOUS"},
        {"name": "A-ARREDI", "color": 8, "linetype": "CONTINUOUS"},
        {"name": "A-QUOTE", "color": 2, "linetype": "CONTINUOUS"},
        {"name": "A-TESTI", "color": 7, "linetype": "CONTINUOUS"},
        {"name": "A-TRATTEGGI", "color": 8, "linetype": "CONTINUOUS"},
        {"name": "A-ASSI", "color": 1, "linetype": "DASHED"},
        {"name": "A-CARTIGLIO", "color": 7, "linetype": "CONTINUOUS"},
    ],
    "iso_13567": [
        {"name": "A-WALL", "color": 7, "linetype": "CONTINUOUS"},
        {"name": "A-DOOR", "color": 3, "linetype": "CONTINUOUS"},
        {"name": "A-WIND", "color": 4, "linetype": "CONTINUOUS"},
        {"name": "A-STAI", "color": 2, "linetype": "CONTINUOUS"},
        {"name": "A-FURN", "color": 8, "linetype": "CONTINUOUS"},
        {"name": "A-DIMS", "color": 2, "linetype": "CONTINUOUS"},
        {"name": "A-TEXT", "color": 7, "linetype": "CONTINUOUS"},
        {"name": "A-GRID", "color": 1, "linetype": "DASHED"},
        {"name": "A-ANNO", "color": 6, "linetype": "CONTINUOUS"},
    ],
    "mech_iso": [
        {"name": "M-CONTORNO", "color": 7, "linetype": "CONTINUOUS"},
        {"name": "M-NASCOSTO", "color": 4, "linetype": "DASHED"},
        {"name": "M-ASSI", "color": 1, "linetype": "DASHED"},
        {"name": "M-QUOTE", "color": 3, "linetype": "CONTINUOUS"},
        {"name": "M-SEZIONI", "color": 5, "linetype": "CONTINUOUS"},
        {"name": "M-SIMBOLI", "color": 2, "linetype": "CONTINUOUS"},
        {"name": "M-CARTIGLIO", "color": 7, "linetype": "CONTINUOUS"},
    ],
    "pid_isa": [
        {"name": "PID-PROCESS", "color": 7, "linetype": "CONTINUOUS"},
        {"name": "PID-UTILITY", "color": 4, "linetype": "DASHED"},
        {"name": "PID-SIGNAL", "color": 3, "linetype": "DASHED"},
        {"name": "PID-EQUIP", "color": 2, "linetype": "CONTINUOUS"},
        {"name": "PID-INSTR", "color": 6, "linetype": "CONTINUOUS"},
        {"name": "PID-VALVES", "color": 1, "linetype": "CONTINUOUS"},
        {"name": "PID-TEXT", "color": 7, "linetype": "CONTINUOUS"},
    ],
}

STANDARDS_PRESETS: dict[str, dict[str, Any]] = {
    "ISO": {"template": "iso_13567", "vars": {"INSUNITS": 4, "MEASUREMENT": 1, "LUNITS": 2, "LTSCALE": 1.0, "DIMSCALE": 1.0}},
    "UNI_ITA": {"template": "arch_ita", "vars": {"INSUNITS": 5, "MEASUREMENT": 1, "LUNITS": 2, "LTSCALE": 1.0, "DIMSCALE": 1.0}},
    "DIN_MECH": {"template": "mech_iso", "vars": {"INSUNITS": 4, "MEASUREMENT": 1, "LUNITS": 2, "LTSCALE": 1.0, "DIMSCALE": 1.0}},
    "ISA_PID": {"template": "pid_isa", "vars": {"INSUNITS": 4, "MEASUREMENT": 1, "LUNITS": 2, "LTSCALE": 1.0, "DIMSCALE": 1.0}},
}

SUMMARY_FIELDS = ("Author", "Comments", "HyperlinkBase", "Keywords", "LastSavedBy", "RevisionNumber", "Subject", "Title")


class DrawingExtOps:
    # ------------------------------------------------------------------ layers & linetypes
    @tool(category="layers")
    def layer_isolate(self, names: list[str], mode: str = "off") -> dict:
        """Isolate one or more layers by turning off ('off') or locking ('lock') all other layers."""
        if not isinstance(names, (list, tuple)) or not names:
            raise CadError("invalid_argument", "names must be a non-empty list of layer names")
        keep = {validate_layer_name(n).lower() for n in names}
        if mode not in ("off", "lock"):
            raise CadError("invalid_argument", "mode must be 'off' or 'lock'")

        def go(b: Binding) -> dict:
            existing = {str(l.Name).lower(): l for l in self.ad.items(b.doc.Layers)}
            missing = [n for n in keep if n not in existing]
            if missing:
                raise CadError("not_found", f"layer(s) not found: {missing}")
            # Switch ActiveLayer into the kept set first so we never turn off the current layer
            try:
                cur_low = str(b.doc.ActiveLayer.Name).lower()
            except Exception:
                cur_low = ""
            if cur_low not in keep:
                first_keep = existing[next(iter(keep))]
                try:
                    first_keep.LayerOn = True
                    first_keep.Freeze = False
                    self.ad.put_ref(b.doc, "ActiveLayer", first_keep)
                except Exception:
                    pass
            affected = []
            for lname, lay in existing.items():
                if lname in keep:
                    try:
                        if not bool(lay.LayerOn):
                            lay.LayerOn = True
                        if bool(lay.Lock):
                            lay.Lock = False
                    except Exception:
                        pass
                elif mode == "off":
                    try:
                        if bool(lay.LayerOn):
                            lay.LayerOn = False
                        affected.append(str(lay.Name))
                    except Exception:
                        pass
                else:
                    try:
                        if not bool(lay.Lock):
                            lay.Lock = True
                        affected.append(str(lay.Name))
                    except Exception:
                        pass
            return {"isolated": sorted(keep), "mode": mode, "affected_count": len(affected), "affected": affected}

        return self._write(go, "layer_isolate")

    @tool(category="layers")
    def layer_merge(self, source_layers: list[str], target_layer: str, delete_sources: bool = True) -> dict:
        """Move all model-space entities from source_layers onto target_layer and optionally delete empty source layers."""
        if not isinstance(source_layers, (list, tuple)) or not source_layers:
            raise CadError("invalid_argument", "source_layers must be a non-empty list")
        srcs = [validate_layer_name(n) for n in source_layers]
        tgt = validate_layer_name(target_layer)

        def go(b: Binding) -> dict:
            self._ensure_layer(b, tgt)
            src_low = {s.lower() for s in srcs if s.lower() != tgt.lower()}
            moved = 0
            for e in self._model_entities(b):
                if str(e.Layer).lower() in src_low:
                    self._tx_before_modify(e)
                    e.Layer = tgt
                    self._update(e)
                    moved += 1
            deleted = []
            if delete_sources:
                for s in srcs:
                    if s.lower() in (tgt.lower(), "0", "defpoints"):
                        continue
                    try:
                        if str(b.doc.ActiveLayer.Name).lower() == s.lower():
                            self.ad.put_ref(b.doc, "ActiveLayer", self._layer(b, tgt))
                        self._layer(b, s).Delete()
                        deleted.append(s)
                    except Exception:
                        pass
            return {"target_layer": tgt, "entities_moved": moved, "deleted_layers": deleted}

        return self._write(go, "layer_merge")

    @tool(category="layers")
    def linetype_load(self, name: str, lin_file: str) -> dict:
        """Load a linetype definition from a .lin file strictly inside the work folder (Linetypes.Load)."""
        lt_name = validate_table_name(name, "linetype")
        target = self.paths.resolve_target(lin_file, for_write=False, suffixes={".lin"})

        def go(b: Binding) -> dict:
            b.doc.Linetypes.Load(lt_name, str(target))
            return {"loaded": lt_name, "file": str(target)}

        return self._write(go, "Linetypes.Load")

    # ------------------------------------------------------------------ variables, descriptions, preferences & properties
    @tool(category="system")
    def system_set_variable(self, name: str, value: Any) -> dict:
        """Set a whitelisted drawing-saved system variable (Document.SetVariable). Global profile variables are refused."""
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$]{0,63}", name):
            raise CadError("invalid_argument", "variable name must be a system variable identifier")
        key = name.upper()
        if key not in DRAWING_SAVED_SYSVARS:
            raise CadError("invalid_argument", f"variable {key!r} is not in the drawing-saved whitelist",
                           allowed=sorted(DRAWING_SAVED_SYSVARS))
        expected_type, _ = DRAWING_SAVED_SYSVARS[key]
        if isinstance(value, bool) or not isinstance(value, expected_type):
            raise CadError("invalid_argument", f"{key} expects {expected_type}, got {type(value).__name__}")

        def go(b: Binding) -> dict:
            b.doc.SetVariable(key, value)
            got = b.doc.GetVariable(key)
            return {"name": key, "value": got}

        return self._write(go, "SetVariable")

    @tool(category="system")
    def system_variable_describe(self, name: str) -> dict:
        """Return Italian description, writability, and current value (if a drawing is bound) for a system variable."""
        key = str(name).strip().upper()
        if not key:
            raise CadError("invalid_argument", "name is required")
        writable = key in DRAWING_SAVED_SYSVARS
        if writable:
            desc = DRAWING_SAVED_SYSVARS[key][1]
        elif key in READONLY_SYSVAR_DESC:
            desc = READONLY_SYSVAR_DESC[key]
        else:
            desc = "Variabile di sistema IntelliCAD/progeCAD (non nella lista di scrittura sicura)."
        current = None
        if self.binding is not None:
            try:
                current = self.system_get_variable(key)["value"]
            except Exception:
                current = None
        return {"name": key, "writable": writable, "description_it": desc, "current_value": current}

    @tool(category="system")
    def system_preferences_get(self) -> dict:
        """Read-only snapshot of Application.Preferences (never writes global profile state)."""
        def run() -> dict:
            app = self._app()
            prefs = getattr(app, "Preferences", None)
            if prefs is None:
                raise CadError("unsupported", "Application.Preferences is not exposed")
            out: dict[str, Any] = {}
            for section in ("Display", "Files", "Drafting", "OpenSave", "Output", "System", "User", "Selection"):
                sub = getattr(prefs, section, None)
                if sub is None:
                    continue
                sec_dict: dict[str, Any] = {}
                for attr in ("AutoSaveInterval", "SupportPath", "TemplateDwgPath", "PrinterConfigPath",
                             "GraphicsWinModelBackgrndColor", "CursorSize", "PickBoxSize", "LogFilePath"):
                    try:
                        v = getattr(sub, attr)
                        if isinstance(v, (int, float, str, bool)):
                            sec_dict[attr] = v
                    except Exception:
                        pass
                if sec_dict:
                    out[section] = sec_dict
            return {"read_only": True, "preferences": out}

        return self.call(run, "Preferences (read-only)")

    @tool(category="drawing")
    def drawing_settings(self, set_vars: dict[str, Any] | None = None) -> dict:
        """Read (and optionally update whitelisted) drawing unit/scale/precision settings."""
        if set_vars:
            for k, v in set_vars.items():
                self.system_set_variable(k, v)

        def run() -> dict:
            b = self._require_binding(write=False)
            vals = {}
            for k in ("INSUNITS", "MEASUREMENT", "LUNITS", "LUPREC", "AUNITS", "AUPREC",
                      "LTSCALE", "DIMSCALE", "TEXTSIZE", "PDMODE", "LWDISPLAY", "DWGCODEPAGE"):
                try:
                    vals[k] = b.doc.GetVariable(k)
                except Exception:
                    vals[k] = None
            return {"document": b.name, "settings": vals}

        return self.call(run, "drawing_settings")

    @tool(category="drawing")
    def drawing_properties_get(self) -> dict:
        """Read Document.SummaryInfo metadata (Title, Author, Subject, Comments, Keywords, RevisionNumber, custom props)."""
        def run() -> dict:
            b = self._require_binding(write=False)
            si = b.doc.SummaryInfo
            props = {}
            for f in SUMMARY_FIELDS:
                try:
                    props[f] = str(getattr(si, f) or "")
                except Exception:
                    props[f] = None
            custom = {}
            try:
                n = int(si.NumCustomInfo())
                for i in range(n):
                    k, v = si.GetCustomByIndex(i)
                    custom[str(k)] = str(v)
            except Exception:
                pass
            return {"document": b.name, "properties": props, "custom": custom}

        return self.call(run, "SummaryInfo.get")

    @tool(category="drawing")
    def drawing_properties_set(self, properties: dict[str, str] | None = None,
                               custom: dict[str, str] | None = None) -> dict:
        """Update Document.SummaryInfo standard fields and/or custom key-value properties."""
        if not properties and not custom:
            raise CadError("invalid_argument", "provide properties and/or custom")

        def go(b: Binding) -> dict:
            si = b.doc.SummaryInfo
            updated = []
            if properties:
                for k, v in properties.items():
                    if k not in SUMMARY_FIELDS:
                        raise CadError("invalid_argument", f"unknown SummaryInfo field {k!r}; valid: {SUMMARY_FIELDS}")
                    setattr(si, k, str(v))
                    updated.append(k)
            if custom:
                for k, v in custom.items():
                    try:
                        si.SetCustomByKey(str(k), str(v))
                    except Exception:
                        si.AddCustomInfo(str(k), str(v))
                    updated.append(f"custom:{k}")
            return {"document": b.name, "updated": updated}

        return self._write(go, "SummaryInfo.set")

    @tool(category="drawing")
    def drawing_audit(self, fix_errors: bool = True) -> dict:
        """Run Document.AuditInfo on the bound drawing to check (and optionally fix) database integrity."""
        def go(b: Binding) -> dict:
            b.doc.AuditInfo(bool(fix_errors))
            return {"document": b.name, "fix_errors": bool(fix_errors), "audited": True}

        return self._write(go, "Document.AuditInfo")

    # ------------------------------------------------------------------ layouts & spaces
    @tool(category="layout")
    def layout_copy(self, source: str, new_name: str) -> dict:
        """Duplicate a paper layout (page setup + paper-space entities via CopyObjects)."""
        source = validate_table_name(source, "layout")
        new_name = validate_table_name(new_name, "layout")

        def go(b: Binding) -> dict:
            src = self._layout(b, source)
            if self._is_model(src):
                raise CadError("invalid_argument", "cannot copy the Model layout")
            if any(str(l.Name).lower() == new_name.lower() for l in self.ad.items(b.doc.Layouts)):
                raise CadError("invalid_argument", f"layout {new_name!r} already exists")
            dst = b.doc.Layouts.Add(new_name)
            self._tx_note("layouts_created", new_name)
            for attr in ("ConfigName", "CanonicalMediaName", "StyleSheet", "CenterPlot", "PlotWithLineweights"):
                try:
                    setattr(dst, attr, getattr(src, attr))
                except Exception:
                    pass
            src_ents = [e for e in self.ad.items(src.Block) if "viewport" not in str(e.EntityName).lower()]
            copied = 0
            route = "none"
            if src_ents:
                out, route = self.ad.copy_objects(b.doc, src_ents, dst.Block)
                copied = len(out)
            return {"source": source, "created": str(dst.Name), "entities_copied": copied, "route": route}

        return self._write(go, "layout_copy")

    @tool(category="layout")
    def viewport_delete(self, handle: str) -> dict:
        """Delete a paper-space viewport by handle."""
        h = _h(handle)

        def go(b: Binding) -> dict:
            vp = self._by_handle(b, h)
            if "viewport" not in str(vp.EntityName).lower():
                raise CadError("invalid_argument", f"{h} is not a viewport")
            mode = self._delete(vp)
            return {"deleted": h, "mode": mode}

        return self._write(go, "viewport_delete")

    @tool(category="layout")
    def entity_change_space(self, handles: list[str], target_space: str = "paper",
                            layout: str | None = None, delete_originals: bool = True) -> dict:
        """Move or copy entities between ModelSpace and PaperSpace (CopyObjects + recreate fallback)."""
        hs = _hs(handles)
        if target_space not in ("model", "paper"):
            raise CadError("invalid_argument", "target_space must be 'model' or 'paper'")

        def go(b: Binding) -> dict:
            ents = [self._by_handle(b, h) for h in hs]
            if target_space == "model":
                dst = b.doc.ModelSpace
            else:
                if layout:
                    dst = self._layout(b, layout).Block
                else:
                    dst = b.doc.PaperSpace
            copied, route = self.ad.copy_objects(b.doc, ents, dst)
            new_hs = []
            for e in copied:
                self._tx_created(e)
                new_hs.append(str(e.Handle))
            if delete_originals:
                for e in ents:
                    self._delete(e)
            return {"target_space": target_space, "new_handles": new_hs, "originals_deleted": bool(delete_originals), "route": route}

        return self._write(go, "entity_change_space")

    @tool(category="layout")
    def batch_plot(self, layouts: list[str] | None = None, prefix: str = "plot",
                   device: str | None = None, overwrite: bool = False) -> dict:
        """Export PDFs for multiple paper layouts of the bound drawing into the work folder."""
        self._no_tx("batch_plot")
        if layouts is None:
            layouts = [l["name"] for l in self.layout_list()["layouts"] if not l["model"]]
        if not layouts:
            raise CadError("invalid_argument", "no paper layouts available to plot")
        safe_prefix = re.sub(r"[^A-Za-z0-9_\-]", "_", prefix or "plot")
        outputs = []
        for lay in layouts:
            safe_lay = re.sub(r"[^A-Za-z0-9_\-]", "_", lay)
            res = self.drawing_export_pdf(f"{safe_prefix}_{safe_lay}.pdf", layout=lay, device=device, overwrite=overwrite)
            outputs.append({"layout": lay, **res})
        return {"count": len(outputs), "outputs": outputs}

    # ------------------------------------------------------------------ dimstyles & textstyles
    @tool(category="styles")
    def dimstyle_list(self) -> dict:
        """List dimension styles and the active dimension style."""
        def run() -> dict:
            b = self._require_binding(write=False)
            styles = [{"name": str(s.Name)} for s in self.ad.items(b.doc.DimStyles)]
            try:
                active = str(b.doc.ActiveDimStyle.Name)
            except Exception:
                active = None
            return {"dimstyles": styles, "active": active}

        return self.call(run, "dimstyle_list")

    @tool(category="styles")
    def dimstyle_create(self, name: str, make_current: bool = False, settings: dict[str, Any] | None = None) -> dict:
        """Create a new dimension style (Document.DimStyles.Add) and optionally copy current settings."""
        name = validate_table_name(name, "dimstyle")

        def go(b: Binding) -> dict:
            ds = b.doc.DimStyles.Add(name)
            if settings:
                for k, v in settings.items():
                    if k.upper() in DRAWING_SAVED_SYSVARS:
                        b.doc.SetVariable(k.upper(), v)
                try:
                    ds.CopyFrom(b.doc)
                except Exception:
                    pass
            if make_current:
                self.ad.put_ref(b.doc, "ActiveDimStyle", ds)
            return {"name": str(ds.Name), "current": bool(make_current)}

        return self._write(go, "dimstyle_create")

    @tool(category="styles")
    def dimstyle_modify(self, name: str, settings: dict[str, Any]) -> dict:
        """Modify dimension style settings (applies whitelisted DIM* variables and copies them into the style)."""
        name = validate_table_name(name, "dimstyle")
        if not isinstance(settings, dict) or not settings:
            raise CadError("invalid_argument", "settings must be a non-empty dict")

        def go(b: Binding) -> dict:
            try:
                ds = b.doc.DimStyles.Item(name)
            except Exception:
                ds = None
            if ds is None:
                raise CadError("not_found", f"dimstyle {name!r} not found")
            applied = {}
            for k, v in settings.items():
                ku = k.upper()
                if ku in DRAWING_SAVED_SYSVARS:
                    b.doc.SetVariable(ku, v)
                    applied[ku] = v
                else:
                    try:
                        setattr(ds, k, v)
                        applied[k] = v
                    except Exception:
                        pass
            try:
                ds.CopyFrom(b.doc)
            except Exception:
                pass
            return {"name": str(ds.Name), "applied": applied}

        return self._write(go, "dimstyle_modify")

    @tool(category="styles")
    def dimstyle_set_current(self, name: str) -> dict:
        """Set the active dimension style (Document.ActiveDimStyle)."""
        name = validate_table_name(name, "dimstyle")

        def go(b: Binding) -> dict:
            try:
                ds = b.doc.DimStyles.Item(name)
            except Exception:
                ds = None
            if ds is None:
                raise CadError("not_found", f"dimstyle {name!r} not found")
            self.ad.put_ref(b.doc, "ActiveDimStyle", ds)
            return {"current": str(b.doc.ActiveDimStyle.Name)}

        return self._write(go, "dimstyle_set_current")

    @tool(category="styles")
    def textstyle_list(self) -> dict:
        """List text styles and the active text style."""
        def run() -> dict:
            b = self._require_binding(write=False)
            out = []
            for ts in self.ad.items(b.doc.TextStyles):
                rec: dict[str, Any] = {"name": str(ts.Name)}
                for k, attr in (("font", "FontFile"), ("height", "Height"), ("width_factor", "Width")):
                    try:
                        rec[k] = getattr(ts, attr)
                    except Exception:
                        pass
                out.append(rec)
            try:
                active = str(b.doc.ActiveTextStyle.Name)
            except Exception:
                active = None
            return {"textstyles": out, "active": active}

        return self.call(run, "textstyle_list")

    @tool(category="styles")
    def textstyle_create(self, name: str, font_file: str = "txt.shx", height: float = 0.0,
                         width_factor: float = 1.0, make_current: bool = False) -> dict:
        """Create a text style (Document.TextStyles.Add)."""
        name = validate_table_name(name, "textstyle")
        hgt = num(height, "height")
        if hgt < 0:
            raise CadError("invalid_argument", "height must be >= 0")
        wf = positive(width_factor, "width_factor")

        def go(b: Binding) -> dict:
            ts = b.doc.TextStyles.Add(name)
            try:
                ts.FontFile = str(font_file)
            except Exception:
                pass
            try:
                ts.Height = hgt
            except Exception:
                pass
            try:
                ts.Width = wf
            except Exception:
                pass
            if make_current:
                self.ad.put_ref(b.doc, "ActiveTextStyle", ts)
            return {"name": str(ts.Name), "font_file": font_file, "height": hgt, "current": bool(make_current)}

        return self._write(go, "textstyle_create")

    @tool(category="styles")
    def textstyle_set_current(self, name: str) -> dict:
        """Set the active text style (Document.ActiveTextStyle)."""
        name = validate_table_name(name, "textstyle")

        def go(b: Binding) -> dict:
            try:
                ts = b.doc.TextStyles.Item(name)
            except Exception:
                ts = None
            if ts is None:
                raise CadError("not_found", f"textstyle {name!r} not found")
            self.ad.put_ref(b.doc, "ActiveTextStyle", ts)
            return {"current": str(b.doc.ActiveTextStyle.Name)}

        return self._write(go, "textstyle_set_current")

    # ------------------------------------------------------------------ named views & UCS
    @tool(category="view")
    def view_named_list(self) -> dict:
        """List saved named views (Document.Views)."""
        def run() -> dict:
            b = self._require_binding(write=False)
            out = []
            for v in self.ad.items(b.doc.Views):
                rec: dict[str, Any] = {"name": str(v.Name)}
                for k, attr in (("width", "Width"), ("height", "Height")):
                    try:
                        rec[k] = float(getattr(v, attr))
                    except Exception:
                        pass
                try:
                    rec["center"] = self.ad.read_point(v.Center)
                except Exception:
                    pass
                out.append(rec)
            return {"views": out}

        return self.call(run, "view_named_list")

    @tool(category="view")
    def view_named_save(self, name: str, center: list[float] | None = None,
                        width: float = 200.0, height: float = 150.0) -> dict:
        """Save a named view (Document.Views.Add)."""
        name = validate_table_name(name, "view")
        c = pt(center, "center") if center is not None else (0.0, 0.0, 0.0)
        w, h = positive(width, "width"), positive(height, "height")

        def go(b: Binding) -> dict:
            v = b.doc.Views.Add(name)
            try:
                self.ad.set_point_property(v, "Center", c)
                v.Width = w
                v.Height = h
            except Exception:
                pass
            return {"name": str(v.Name), "center": list(c), "width": w, "height": h}

        return self._write(go, "view_named_save")

    @tool(category="view")
    def view_named_restore(self, name: str) -> dict:
        """Restore a saved named view (zooms to the view's Center/Width/Height or sets ActiveViewport.SetView)."""
        name = validate_table_name(name, "view")

        def run() -> dict:
            b = self._require_binding(write=False)
            try:
                v = b.doc.Views.Item(name)
            except Exception:
                v = None
            if v is None:
                raise CadError("not_found", f"named view {name!r} not found")
            try:
                b.doc.ActiveViewport.SetView(v)
                return {"restored": str(v.Name), "method": "ActiveViewport.SetView"}
            except Exception:
                c = self.ad.read_point(v.Center)
                w, h = float(v.Width), float(v.Height)
                self.ad.fallback("point_mode", lambda: self._app().ZoomWindow(
                    self.ad.point((c[0] - w / 2, c[1] - h / 2, 0.0)),
                    self.ad.point((c[0] + w / 2, c[1] + h / 2, 0.0)),
                ))
                return {"restored": str(v.Name), "method": "ZoomWindow"}

        return self.call(run, "view_named_restore")

    @tool(category="view")
    def ucs_list(self) -> dict:
        """List named User Coordinate Systems (Document.UserCoordinateSystems)."""
        def run() -> dict:
            b = self._require_binding(write=False)
            out = []
            for u in self.ad.items(b.doc.UserCoordinateSystems):
                rec: dict[str, Any] = {"name": str(u.Name)}
                for k, attr in (("origin", "Origin"), ("x_vector", "XVector"), ("y_vector", "YVector")):
                    try:
                        rec[k] = self.ad.read_point(getattr(u, attr))
                    except Exception:
                        pass
                out.append(rec)
            try:
                active = str(b.doc.ActiveUCS.Name) if b.doc.ActiveUCS else None
            except Exception:
                active = None
            return {"ucs": out, "active": active}

        return self.call(run, "ucs_list")

    @tool(category="view")
    def ucs_set(self, name: str, origin: list[float], x_axis: list[float], y_axis: list[float],
                make_current: bool = True) -> dict:
        """Create and optionally activate a named UCS (UserCoordinateSystems.Add)."""
        name = validate_table_name(name, "ucs")
        orig, xa, ya = pt(origin, "origin"), pt(x_axis, "x_axis"), pt(y_axis, "y_axis")

        def go(b: Binding) -> dict:
            u = self.ad.fallback(
                "point_mode",
                lambda: b.doc.UserCoordinateSystems.Add(self.ad.point(orig), self.ad.vector(xa), self.ad.vector(ya), name),
            )
            if make_current:
                self.ad.put_ref(b.doc, "ActiveUCS", u)
            return {"name": str(u.Name), "origin": list(orig), "current": bool(make_current)}

        return self._write(go, "ucs_set")

    @tool(category="view")
    def ucs_restore(self, name: str) -> dict:
        """Activate a previously saved named UCS (or 'World' to reset)."""
        name = validate_table_name(name, "ucs")

        def go(b: Binding) -> dict:
            if name.lower() == "world":
                u = self.ad.fallback(
                    "point_mode",
                    lambda: b.doc.UserCoordinateSystems.Add(
                        self.ad.point((0, 0, 0)), self.ad.vector((1, 0, 0)), self.ad.vector((0, 1, 0)), "World"
                    ),
                )
                self.ad.put_ref(b.doc, "ActiveUCS", u)
                return {"active": "World"}
            try:
                u = b.doc.UserCoordinateSystems.Item(name)
            except Exception:
                u = None
            if u is None:
                raise CadError("not_found", f"UCS {name!r} not found")
            self.ad.put_ref(b.doc, "ActiveUCS", u)
            return {"active": str(u.Name)}

        return self._write(go, "ucs_restore")

    # ------------------------------------------------------------------ xrefs & images
    @tool(category="references")
    def xref_attach(self, path: str, name: str, insertion: list[float] = [0.0, 0.0, 0.0],
                    scale: float = 1.0, rotation_deg: float = 0.0, overlay: bool = False) -> dict:
        """Attach an external DWG reference from inside the work folder (ModelSpace.AttachExternalReference)."""
        target = self.paths.resolve_target(path, for_write=False, suffixes={".dwg"})
        name = validate_table_name(name, "xref")
        ins = pt(insertion, "insertion")
        sc = positive(scale, "scale")
        rot = num(rotation_deg, "rotation_deg")

        def go(b: Binding) -> dict:
            xr = self.ad.fallback(
                "point_mode",
                lambda: self._space(b).AttachExternalReference(
                    str(target), name, self.ad.point(ins), sc, sc, sc, self.ad.angle_out(rot), bool(overlay)
                ),
            )
            self._tx_created(xr)
            self._update(xr)
            info = self.entity_info(xr)
            info.update({"xref_name": name, "path": str(target), "overlay": bool(overlay)})
            return info

        return self._write(go, "AttachExternalReference")

    @tool(category="references")
    def xref_manage(self, action: str = "list", name: str | None = None) -> dict:
        """Manage attached XRefs: action='list' | 'reload' | 'unload' | 'detach' | 'bind'."""
        action = str(action).lower()
        if action not in ("list", "reload", "unload", "detach", "bind"):
            raise CadError("invalid_argument", "action must be list, reload, unload, detach or bind")
        if action != "list" and not name:
            raise CadError("invalid_argument", f"action={action!r} requires an xref name")

        def run() -> dict:
            b = self._require_binding(write=(action != "list"))
            xrefs = [blk for blk in self.ad.items(b.doc.Blocks) if bool(getattr(blk, "IsXRef", False))]
            if action == "list":
                return {"xrefs": [{"name": str(x.Name), "path": getattr(x, "Path", None)} for x in xrefs]}
            target = next((x for x in xrefs if str(x.Name).lower() == str(name).lower()), None)
            if target is None:
                raise CadError("not_found", f"xref {name!r} not found")
            if action == "detach":
                # In progeCAD 2026, calling Block.Detach() directly via COM throws
                # RPC_E_SERVERFAULT and crashes pcad.exe. Deleting the referencing
                # ExternalReference entities first and then deleting the block (or
                # using _-XREF _D) avoids the crash.
                xname = str(target.Name)
                for e in list(self._model_entities(b)):
                    if str(getattr(e, "Name", "")).lower() == xname.lower():
                        try:
                            self._delete(e)
                        except Exception:
                            pass
                try:
                    target.Delete()
                    return {"xref": xname, "action": "detach", "route": "Delete"}
                except Exception:
                    try:
                        self.ad.send_command(b.doc, f"_-XREF _D {xname}\n")
                        return {"xref": xname, "action": "detach", "route": "command"}
                    except Exception as exc:
                        raise CadError("com_error", f"xref detach failed: {exc}") from None
            meth_map = {"reload": "Reload", "unload": "Unload", "bind": "Bind"}
            mname = meth_map[action]
            fn = getattr(target, mname, None)
            if callable(fn):
                fn() if action != "bind" else fn(False)
                return {"xref": str(target.Name), "action": action, "route": f"Block.{mname}"}
            if self.settings.advanced_mode:
                flag = {"reload": "_R", "unload": "_U", "bind": "_B"}[action]
                self.ad.send_command(b.doc, f"_-XREF {flag} {target.Name}\n")
                return {"xref": str(target.Name), "action": action, "route": "command"}
            raise CadError("unsupported", f"progeCAD Block object does not expose {mname}; enable advanced mode for _-XREF")

        return self.call(run, f"xref_manage:{action}")

    @tool(category="references")
    def image_attach(self, path: str, insertion: list[float] = [0.0, 0.0, 0.0],
                     scale: float = 1.0, rotation_deg: float = 0.0,
                     layer: str | None = None) -> dict:
        """Attach a raster image (.png/.jpg/.jpeg/.bmp/.tif/.tiff) from inside the work folder (ModelSpace.AddImage)."""
        target = self.paths.resolve_target(path, for_write=False, suffixes={".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"})
        ins = pt(insertion, "insertion")
        sc = positive(scale, "scale")
        rot = num(rotation_deg, "rotation_deg")
        if layer is not None:
            validate_layer_name(layer)

        def go(b: Binding) -> dict:
            img = self.ad.fallback(
                "point_mode",
                lambda: self._space(b).AddImage(str(target), self.ad.point(ins), sc, self.ad.angle_out(rot)),
            )
            self._tx_created(img)
            self._apply_common(img, layer, None)
            self._update(img)
            info = self.entity_info(img)
            info.update({"path": str(target), "scale": sc, "rotation_deg": rot})
            return info

        return self._write(go, "AddImage")

    # ------------------------------------------------------------------ layer states (JSON snapshots in work folder)
    def _layer_states_dir(self) -> Path:
        d = self.settings.workdir / "layer_states"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _safe_state_file(self, name: str) -> Path:
        clean = validate_table_name(name, "layer_state")
        safe = re.sub(r"[^A-Za-z0-9_\-]", "_", clean)
        p = (self._layer_states_dir() / f"{safe}.json").resolve()
        p.relative_to(self.settings.workdir.resolve())
        return p

    @tool(category="layers")
    def layer_state_save(self, name: str) -> dict:
        """Save all current layer properties (on/frozen/locked/color/linetype/active) as a JSON snapshot in the work folder."""
        path = self._safe_state_file(name)
        snap = self.layer_list()
        payload = {"name": name.strip(), "active": snap["active"], "layers": snap["layers"]}
        path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        return {"name": name.strip(), "layer_count": len(snap["layers"]), "path": str(path)}

    @tool(category="layers")
    def layer_state_restore(self, name: str) -> dict:
        """Restore layer properties from a previously saved layer-state snapshot."""
        path = self._safe_state_file(name)
        if not path.exists():
            raise CadError("not_found", f"layer state {name!r} not found")
        payload = json.loads(path.read_text(encoding="utf-8"))

        def go(b: Binding) -> dict:
            import time as _time

            # Restore ActiveLayer first (unfrozen/on) so we never try to freeze or turn off the active layer
            active_name = payload.get("active")
            if active_name:
                try:
                    act = self._ensure_layer(b, active_name)
                    if not bool(act.LayerOn):
                        act.LayerOn = True
                    if bool(act.Freeze):
                        act.Freeze = False
                    self.ad.put_ref(b.doc, "ActiveLayer", act)
                except Exception:
                    pass
            try:
                cur_low = str(b.doc.ActiveLayer.Name).lower()
            except Exception:
                cur_low = ""

            restored = 0
            for rec in payload.get("layers", []):
                lname = rec["name"]
                lay = self._ensure_layer(b, lname)
                is_cur = lname.lower() == cur_low
                changed = False
                if rec.get("on") is not None:
                    try:
                        if bool(lay.LayerOn) != bool(rec["on"]):
                            lay.LayerOn = bool(rec["on"])
                            changed = True
                    except Exception:
                        pass
                if rec.get("frozen") is not None and not is_cur:
                    try:
                        if bool(lay.Freeze) != bool(rec["frozen"]):
                            lay.Freeze = bool(rec["frozen"])
                            changed = True
                    except Exception:
                        pass
                if rec.get("locked") is not None:
                    try:
                        if bool(lay.Lock) != bool(rec["locked"]):
                            lay.Lock = bool(rec["locked"])
                            changed = True
                    except Exception:
                        pass
                if rec.get("color") is not None:
                    try:
                        if self.ad.get_color(lay) != int(rec["color"]):
                            self.ad.set_color(lay, int(rec["color"]))
                            changed = True
                    except Exception:
                        pass
                if rec.get("linetype"):
                    try:
                        if str(lay.Linetype).lower() != str(rec["linetype"]).lower():
                            lay.Linetype = str(rec["linetype"])
                            changed = True
                    except Exception:
                        pass
                if changed:
                    _time.sleep(0.01)
                restored += 1
            return {"name": payload["name"], "restored_layers": restored, "active": active_name}

        return self._write(go, "layer_state_restore")

    @tool(category="layers")
    def layer_state_list(self) -> dict:
        """List saved layer-state snapshots in the work folder."""
        d = self._layer_states_dir()
        states = []
        for p in sorted(d.glob("*.json")):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                states.append({"name": data.get("name", p.stem), "layers": len(data.get("layers", []))})
            except Exception:
                continue
        return {"states": states}

    @tool(category="layers")
    def layer_state_delete(self, name: str) -> dict:
        """Delete a saved layer-state snapshot."""
        path = self._safe_state_file(name)
        if not path.exists():
            raise CadError("not_found", f"layer state {name!r} not found")
        path.unlink()
        return {"deleted": name.strip()}

    # ------------------------------------------------------------------ templates & standards
    def _templates_dir(self) -> Path:
        d = self.settings.workdir / "templates"
        d.mkdir(parents=True, exist_ok=True)
        return d

    @tool(category="templates")
    def template_list(self) -> dict:
        """List built-in layer templates and user-saved drawing templates."""
        builtin = [{"name": k, "layer_count": len(v), "source": "builtin"} for k, v in LAYER_TEMPLATES.items()]
        saved = [{"name": p.stem, "path": str(p), "source": "workdir"} for p in sorted(self._templates_dir().glob("*.json"))]
        return {"templates": builtin + saved, "standards": sorted(STANDARDS_PRESETS)}

    @tool(category="templates")
    def template_apply_layers(self, template: str = "arch_ita") -> dict:
        """Create all layers defined by a named layer template (arch_ita, iso_13567, mech_iso, pid_isa or saved JSON)."""
        spec = LAYER_TEMPLATES.get(template)
        if spec is None:
            p = self._templates_dir() / f"{re.sub(r'[^A-Za-z0-9_-]', '_', template)}.json"
            if p.exists():
                spec = json.loads(p.read_text(encoding="utf-8")).get("layers")
        if not spec:
            raise CadError("not_found", f"template {template!r} not found", available=sorted(LAYER_TEMPLATES))
        loaded_lts = {n.lower(): n for n in self.linetype_list()["linetypes"]}
        created = []
        for item in spec:
            req_lt = item.get("linetype")
            lt = loaded_lts.get(str(req_lt).lower()) if req_lt else None
            r = self.layer_create(item["name"], color=item.get("color"), linetype=lt)
            created.append(r["name"])
        return {"template": template, "layers": created, "count": len(created)}

    @tool(category="templates")
    def drawing_template_list(self) -> dict:
        """List saved drawing templates (.json / .dwg / .dwt) stored in the work folder."""
        d = self._templates_dir()
        items = [{"name": p.name, "path": str(p), "bytes": p.stat().st_size}
                 for p in sorted(d.iterdir()) if p.is_file() and p.suffix.lower() in (".json", ".dwg", ".dwt")]
        return {"templates": items, "builtin_layer_templates": sorted(LAYER_TEMPLATES)}

    @tool(category="templates")
    def drawing_template_save(self, name: str) -> dict:
        """Save the bound drawing's layers, styles and unit variables as a reusable JSON template in the work folder."""
        clean = validate_table_name(name, "template")
        safe = re.sub(r"[^A-Za-z0-9_\-]", "_", clean)
        target = (self._templates_dir() / f"{safe}.json").resolve()
        target.relative_to(self.settings.workdir.resolve())
        layers = self.layer_list()["layers"]
        settings = self.drawing_settings()["settings"]
        payload = {"name": clean, "layers": layers, "settings": settings}
        target.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        return {"name": clean, "path": str(target), "layer_count": len(layers)}

    @tool(category="templates")
    def drawing_apply_iso_layers(self) -> dict:
        """Apply ISO 13567 standard architectural layer structure to the bound drawing."""
        return self.template_apply_layers("iso_13567")

    @tool(category="templates")
    def drawing_apply_standard(self, standard: str = "UNI_ITA") -> dict:
        """Apply a drafting standard preset (ISO, UNI_ITA, DIN_MECH, ISA_PID): layers + drawing variables."""
        key = str(standard).upper()
        preset = STANDARDS_PRESETS.get(key)
        if preset is None:
            raise CadError("invalid_argument", f"unknown standard {standard!r}; valid: {sorted(STANDARDS_PRESETS)}")
        layers_res = self.template_apply_layers(preset["template"])
        vars_applied = {}
        for vk, vv in preset["vars"].items():
            try:
                vars_applied[vk] = self.system_set_variable(vk, vv)["value"]
            except Exception:
                pass
        return {"standard": key, "layers": layers_res["layers"], "variables": vars_applied}

    # ------------------------------------------------------------------ data & BOM extraction
    @tool(category="query")
    def data_extract(self, layer: str | None = None, entity_type: str | None = None,
                     include_attributes: bool = True) -> dict:
        """Extract structured records (handle, type, layer, color, geometry, block attributes) from model space."""
        def run() -> dict:
            b = self._require_binding(write=False)
            rows = []
            for e in self._model_entities(b):
                info = self.entity_info(e)
                if layer and (info["layer"] or "").lower() != layer.lower():
                    continue
                if entity_type and entity_type.lower() not in (info["type"] or "").lower():
                    continue
                row: dict[str, Any] = {**info, "geometry": self._geometry(e)}
                if include_attributes and ("blockreference" in (info["type"] or "").lower() or "blockinsert" in (info["type"] or "").lower()):
                    row["block"] = str(getattr(e, "Name", ""))
                    row["attributes"] = self._get_attrs(e)
                rows.append(row)
            return {"count": len(rows), "rows": rows}

        return self.call(run, "data_extract")

    @tool(category="query")
    def bom_extract(self, block_filter: str | None = None, group_by_attributes: bool = True) -> dict:
        """Extract a Bill of Materials (BOM) by counting block references and grouping their attributes."""
        def run() -> dict:
            b = self._require_binding(write=False)
            counts: dict[tuple, dict[str, Any]] = {}
            for e in self._model_entities(b):
                en_low = str(getattr(e, "EntityName", "")).lower()
                if "blockreference" not in en_low and "blockinsert" not in en_low:
                    continue
                bname = str(getattr(e, "Name", ""))
                if block_filter and block_filter.lower() not in bname.lower():
                    continue
                attrs = self._get_attrs(e)
                key = (bname, tuple(sorted(attrs.items()))) if group_by_attributes else (bname,)
                if key not in counts:
                    counts[key] = {"block": bname, "quantity": 0, "attributes": attrs, "handles": []}
                counts[key]["quantity"] += 1
                counts[key]["handles"].append(str(e.Handle))
            items = sorted(counts.values(), key=lambda x: (x["block"], -x["quantity"]))
            return {"total_references": sum(i["quantity"] for i in items), "unique_items": len(items), "items": items}

        return self.call(run, "bom_extract")
