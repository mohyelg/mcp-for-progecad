"""Layouts, paper-space viewports, page setup, PDF and DXF export.

ActiveX members used: Document.Layouts / ActiveLayout /
PaperSpace / Export(FileName, Extension, [SelectionSet]); Layouts.Add(Name),
Layout.Name/TabOrder/ModelType/Block/Delete/ConfigName/CanonicalMediaName/
StyleSheet/CenterPlot/PlotType/StandardScale/RefreshPlotDeviceInfo/
GetPlotDeviceNames/GetCanonicalMediaNames/GetPlotStyleTableNames;
PaperSpace.AddPViewport(Center, Width, Height); PViewport.CustomScale/
DisplayLocked/ViewportOn; Application.PlotManager (Printer, PlotToFile,
SetLayoutsToPlot, UseSettingsFromLayout, QuietErrorMode).

Every output file goes through PathPolicy: inside ``<work folder>/drawings`` only and
never over a file this server did not produce.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .common import Binding, handle, positive, pt, validate_table_name
from .errors import CadError

PDF_SUFFIX = {".pdf"}
DXF_SUFFIX = {".dxf"}


def _rank_pdf_devices(devices: list[str]) -> list[str]:
    """Prefer native CAD .pc3 PDF plotters (DWG to PDF.pc3, progeCAD PDF*.pc3) over Windows virtual printers/faxes."""
    pdfs = [d for d in devices if "pdf" in d.lower() and "fax" not in d.lower()]
    if not pdfs:
        pdfs = [d for d in devices if "pdf" in d.lower()]
    def key(d: str) -> tuple[int, str]:
        dl = d.lower()
        if dl == "dwg to pdf.pc3":
            return (0, dl)
        if dl.endswith(".pc3") and "progecad pdf" in dl:
            return (1, dl)
        if dl.endswith(".pc3"):
            return (2, dl)
        return (3, dl)
    return sorted(pdfs, key=key)


class LayoutOps:
    def _layout(self, b: Binding, name: str) -> Any:
        for lay in self.ad.items(b.doc.Layouts):
            if str(lay.Name).lower() == name.lower():
                return lay
        raise CadError("not_found", f"layout {name!r} not found")

    @staticmethod
    def _is_model(lay: Any) -> bool:
        try:
            return bool(lay.ModelType)
        except Exception:
            return str(lay.Name).lower() == "model"

    def layout_list(self) -> dict:
        def run() -> dict:
            b = self._require_binding(write=False)
            out = []
            for lay in self.ad.items(b.doc.Layouts):
                rec: dict[str, Any] = {"name": str(lay.Name), "model": self._is_model(lay)}
                for key, attr in (("tab_order", "TabOrder"), ("device", "ConfigName"), ("media", "CanonicalMediaName"),
                                  ("style_sheet", "StyleSheet")):
                    try:
                        v = getattr(lay, attr)
                        rec[key] = v if isinstance(v, (int, str)) else str(v)
                    except Exception:
                        rec[key] = None
                out.append(rec)
            try:
                active = str(b.doc.ActiveLayout.Name)
            except Exception:
                active = None
            return {"layouts": out, "active": active}

        return self.call(run, "layout_list")

    def layout_create(self, name: str, make_current: bool = False) -> dict:
        name = validate_table_name(name, "layout")

        def go(b: Binding) -> dict:
            for lay in self.ad.items(b.doc.Layouts):
                if str(lay.Name).lower() == name.lower():
                    raise CadError("invalid_argument", f"layout {name!r} already exists")
            lay = b.doc.Layouts.Add(name)
            self._tx_note("layouts_created", name)
            if make_current:
                self.ad.put_ref(b.doc, "ActiveLayout", lay)
            return {"name": str(lay.Name), "current": bool(make_current)}

        return self._write(go, "Layouts.Add")

    def layout_set_current(self, name: str) -> dict:
        name = validate_table_name(name, "layout")

        def go(b: Binding) -> dict:
            lay = self._layout(b, name)
            self.ad.put_ref(b.doc, "ActiveLayout", lay)
            return {"current": str(b.doc.ActiveLayout.Name)}

        return self._write(go, "ActiveLayout")

    def layout_rename(self, name: str, new_name: str) -> dict:
        name, new_name = validate_table_name(name, "layout"), validate_table_name(new_name, "layout")

        def go(b: Binding) -> dict:
            lay = self._layout(b, name)
            if self._is_model(lay):
                raise CadError("invalid_argument", "the Model layout cannot be renamed")
            if any(str(l.Name).lower() == new_name.lower() for l in self.ad.items(b.doc.Layouts)):
                raise CadError("invalid_argument", f"layout {new_name!r} already exists")
            lay.Name = new_name
            return {"renamed": name, "to": str(lay.Name)}

        return self._write(go, "layout rename")

    def layout_delete(self, name: str) -> dict:
        name = validate_table_name(name, "layout")

        def go(b: Binding) -> dict:
            lay = self._layout(b, name)
            if self._is_model(lay):
                raise CadError("invalid_argument", "the Model layout cannot be deleted")
            paper = [l for l in self.ad.items(b.doc.Layouts) if not self._is_model(l)]
            if len(paper) <= 1:
                raise CadError("invalid_argument", "a drawing keeps at least one paper layout")
            lay.Delete()
            return {"deleted": name}

        return self._write(go, "Layout.Delete")

    # ------------------------------------------------------------------ viewports
    def viewport_create(self, layout: str, center, width: float, height: float, scale: float | None = None,
                        lock: bool = False) -> dict:
        layout = validate_table_name(layout, "layout")
        c, w, h = pt(center, "center"), positive(width, "width"), positive(height, "height")
        sc = positive(scale, "scale") if scale is not None else None

        def go(b: Binding) -> dict:
            lay = self._layout(b, layout)
            if self._is_model(lay):
                raise CadError("invalid_argument", "viewports go on paper layouts, not Model")
            self.ad.put_ref(b.doc, "ActiveLayout", lay)  # PaperSpace is the active layout's paper space
            vp = b.doc.PaperSpace.AddPViewport(self.ad.point(c), w, h)
            self._tx_created(vp)
            try:
                vp.ViewportOn = True
            except Exception:
                pass
            if sc is not None:
                vp.CustomScale = sc
            if lock:
                vp.DisplayLocked = True
            self._update(vp)
            out = self.entity_info(vp)
            out.update({"layout": layout, "scale": sc, "locked": bool(lock)})
            return out

        return self._write(go, "AddPViewport")

    def viewport_list(self, layout: str) -> dict:
        layout = validate_table_name(layout, "layout")

        def run() -> dict:
            b = self._require_binding(write=False)
            lay = self._layout(b, layout)
            out = []
            for e in self.ad.items(lay.Block):
                if "viewport" not in str(e.EntityName).lower():
                    continue
                rec = self.entity_info(e)
                for key, attr in (("scale", "CustomScale"), ("width", "Width"), ("height", "Height")):
                    try:
                        rec[key] = float(getattr(e, attr))
                    except Exception:
                        rec[key] = None
                try:
                    rec["locked"] = bool(e.DisplayLocked)
                except Exception:
                    rec["locked"] = None
                try:
                    rec["center"] = self.ad.read_point(e.Center)
                except Exception:
                    pass
                out.append(rec)
            return {"layout": layout, "viewports": out}

        return self.call(run, "viewport_list")

    def viewport_set(self, handle_: str, scale: float | None = None, lock: bool | None = None, on: bool | None = None) -> dict:
        h = handle(handle_)
        sc = positive(scale, "scale") if scale is not None else None

        def go(b: Binding) -> dict:
            vp = self._by_handle_any_space(b, h)
            if "viewport" not in str(vp.EntityName).lower():
                raise CadError("invalid_argument", f"{h} is not a viewport")
            self._tx_before_modify(vp)
            if sc is not None:
                vp.CustomScale = sc
            if lock is not None:
                vp.DisplayLocked = bool(lock)
            if on is not None:
                vp.ViewportOn = bool(on)
            self._update(vp)
            return {"handle": h, "scale": float(vp.CustomScale), "locked": bool(vp.DisplayLocked)}

        return self._write(go, "viewport_set")

    def _by_handle_any_space(self, b: Binding, h: str) -> Any:
        return self._by_handle(b, h)  # HandleToObject is database-wide

    # ------------------------------------------------------------------ plot settings
    def plot_device_list(self, layout: str | None = None) -> dict:
        def run() -> dict:
            b = self._require_binding(write=False)
            lay = self._layout(b, layout) if layout else b.doc.ActiveLayout
            try:
                lay.RefreshPlotDeviceInfo()
            except Exception:
                pass
            out: dict[str, Any] = {"layout": str(lay.Name)}
            for key, meth in (("devices", "GetPlotDeviceNames"), ("media", "GetCanonicalMediaNames"),
                              ("style_sheets", "GetPlotStyleTableNames")):
                try:
                    v = getattr(lay, meth)()
                    out[key] = [str(x) for x in (v or ())]
                except Exception as exc:
                    out[key] = None
                    out[key + "_error"] = str(exc)
            out["pdf_candidates"] = _rank_pdf_devices(out.get("devices") or [])
            return out

        return self.call(run, "plot devices")

    def page_setup_apply(self, layout: str, device: str | None = None, media: str | None = None,
                         style_sheet: str | None = None, center: bool | None = None,
                         plot_with_lineweights: bool | None = None) -> dict:
        layout = validate_table_name(layout, "layout")

        def go(b: Binding) -> dict:
            lay = self._layout(b, layout)
            changed = {}
            if device is not None:
                lay.ConfigName = str(device)
                changed["device"] = str(lay.ConfigName)
                try:
                    lay.RefreshPlotDeviceInfo()
                except Exception:
                    pass
            if media is not None:
                lay.CanonicalMediaName = str(media)
                changed["media"] = str(lay.CanonicalMediaName)
            if style_sheet is not None:
                lay.StyleSheet = str(style_sheet)
                changed["style_sheet"] = str(lay.StyleSheet)
            if center is not None:
                lay.CenterPlot = bool(center)
                changed["center"] = bool(center)
            if plot_with_lineweights is not None:
                lay.PlotWithLineweights = bool(plot_with_lineweights)
                changed["plot_with_lineweights"] = bool(plot_with_lineweights)
            if not changed:
                raise CadError("invalid_argument", "nothing to change")
            return {"layout": layout, "applied": changed}

        return self._write(go, "page setup")

    # ------------------------------------------------------------------ outputs
    def _output_target(self, name: str, suffixes: set[str], overwrite: bool) -> Path:
        target = self.paths.resolve_target(name, for_write=True, overwrite=overwrite, suffixes=suffixes)
        target.parent.mkdir(parents=True, exist_ok=True)
        return target

    def _finish_output(self, target: Path, before_mtime: float | None, extra: dict) -> dict:
        if not target.exists() or (before_mtime is not None and target.stat().st_mtime <= before_mtime):
            raise CadError("export_failed", path=str(target), **extra)
        self.paths.record_produced(target)
        out = {"path": str(target), "bytes": target.stat().st_size}
        out.update(extra)
        return out

    def drawing_export_pdf(self, name: str, layout: str | None = None, device: str | None = None, overwrite: bool = False) -> dict:
        self._no_tx("drawing_export_pdf")
        target = self._output_target(name, PDF_SUFFIX, overwrite)
        before = target.stat().st_mtime if target.exists() else None
        if layout is not None:
            validate_table_name(layout, "layout")

        def run() -> dict:
            b = self._require_binding(write=False)
            dev = device
            if layout is not None:
                self._layout(b, layout)
            if dev is None and self.ad.profile.pdf_mode == "plot_manager":
                lay = self._layout(b, layout) if layout else b.doc.ActiveLayout
                try:
                    lay.RefreshPlotDeviceInfo()
                except Exception:
                    pass
                names = [str(x) for x in (lay.GetPlotDeviceNames() or ())]
                pdfs = _rank_pdf_devices(names)
                if not pdfs:
                    raise CadError("unsupported", "no PDF plot device found; pass device= (see plot_device_list)", devices=names)
                dev = pdfs[0]
            try:
                meta = self.ad.plot_pdf(b.doc, target, dev, layout)
            except CadError:
                raise
            except Exception as exc:  # noqa: BLE001 - surface as a typed, actionable error
                raise CadError("export_failed", f"PDF output failed: {exc}", path=str(target), device=dev,
                               pdf_mode=self.ad.profile.pdf_mode) from None
            return self._finish_output(target, before, meta)

        return self.call(run, "export PDF", timeout=max(self.settings.call_timeout_s, 180))

    def drawing_export_dxf(self, name: str, overwrite: bool = False) -> dict:
        self._no_tx("drawing_export_dxf")
        target = self._output_target(name, DXF_SUFFIX, overwrite)
        before = target.stat().st_mtime if target.exists() else None

        def run() -> dict:
            b = self._require_binding(write=False)
            try:
                self.ad.export(b.doc, target, "dxf")
            except Exception as exc:  # noqa: BLE001
                raise CadError("export_failed", f"Document.Export failed: {exc}", path=str(target),
                               export_name_mode=self.ad.profile.export_name_mode) from None
            return self._finish_output(target, before, {"method": "Document.Export"})

        return self.call(run, "export DXF")
