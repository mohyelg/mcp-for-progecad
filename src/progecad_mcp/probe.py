"""Live measurement of every adapter assumption (phase 1 of the live validation).

``adapter_probe`` opens its OWN scratch drawing (Documents.Add), tries every
option of every assumption in :data:`~progecad_mcp.adapter.ASSUMPTIONS`,
reads the result back, closes the scratch drawing without saving, and returns
a recommended :class:`~progecad_mcp.adapter.AdapterProfile`. Export probes
write only into ``<work>/drawings/_probe``. The current binding is left as
it was.
"""

from __future__ import annotations

import math
import time
from dataclasses import replace
from typing import Any

from .adapter import ASSUMPTIONS, VIC_HATCH_PREDEFINED, IcadAdapter


def _close(a, b, tol=1e-6) -> bool:
    return all(abs(x - y) <= tol * max(1.0, abs(y)) for x, y in zip(a, b))


def _del(*objs: Any) -> None:
    for o in objs:
        if o is None:
            continue
        if isinstance(o, (list, tuple)):
            for x in o:
                _del(x)
            continue
        try:
            o.Delete()
        except Exception:
            pass


class ProbeOps:
    def adapter_probe(self, apply: bool = False, persist: bool = False, include_exports: bool = True) -> dict:
        self._no_tx("adapter_probe")

        def run() -> dict:
            app = self._app()
            doc = app.Documents.Add()
            results: dict[str, Any] = {}
            rec = dict(self.ad.profile.to_dict())
            try:
                ms = doc.ModelSpace

                def ad_with(**kw) -> IcadAdapter:
                    return IcadAdapter(self.connector, lambda: self._app(), replace(self.ad.profile, **kw))

                def pick_first(key: str, res_map: dict[str, str]) -> None:
                    results[key] = res_map
                    works = [o for o in ASSUMPTIONS[key]["options"] if res_map.get(o) == "ok"]
                    if works:
                        rec[key] = works[0]

                # 1. point creation + point read-back ---------------------------------
                pm: dict[str, Any] = {}
                read_ok: dict[str, bool] = {}
                for opt in ASSUMPTIONS["point_mode"]["options"]:
                    try:
                        ad = ad_with(point_mode=opt)
                        ln = ms.AddLine(ad.point((1.5, 2.5, 0)), ad.point((4.0, 6.0, 0)))
                        got = None
                        for rmode in ASSUMPTIONS["point_read_mode"]["options"]:
                            try:
                                v = ad_with(point_mode=opt, point_read_mode=rmode).read_point(ln.StartPoint)
                                if _close(v[:2], (1.5, 2.5)):
                                    read_ok[rmode] = True
                                    got = v
                            except Exception as exc:  # noqa: BLE001
                                read_ok.setdefault(rmode, False)
                                pm.setdefault("read_errors", {})[rmode] = str(exc)[:200]
                        pm[opt] = "ok" if got else "created, read-back mismatch"
                        _del(ln)
                    except Exception as exc:  # noqa: BLE001
                        pm[opt] = f"error: {str(exc)[:200]}"
                pick_first("point_mode", pm)
                reads = [o for o, ok in read_ok.items() if ok]
                results["point_read_mode"] = {"working": reads}
                if reads:
                    rec["point_read_mode"] = reads[0]
                base = ad_with(point_mode=rec["point_mode"], point_read_mode=rec["point_read_mode"])

                # 2. angle unit -----------------------------------------------------------
                try:
                    arc = ms.AddArc(base.point((0, 0, 0)), 10.0, 0.0, math.pi / 2)
                    end = base.read_point(arc.EndPoint)
                    if _close(end[:2], (0.0, 10.0), 1e-4):
                        rec["angle_unit"] = "radians"
                        verdict = "radians (arc 0..pi/2 ends at (0,10))"
                    elif _close(end[:2], (10 * math.cos(math.radians(math.pi / 2)), 10 * math.sin(math.radians(math.pi / 2))), 1e-4):
                        rec["angle_unit"] = "degrees"
                        verdict = "degrees (arc end only 1.57 deg from start)"
                    else:
                        verdict = f"undetermined, EndPoint={end}"
                    results["angle_unit"] = {"verdict": verdict, "end_point": end}
                    _del(arc)
                except Exception as exc:  # noqa: BLE001
                    results["angle_unit"] = {"verdict": f"error: {str(exc)[:200]}"}
                base = ad_with(point_mode=rec["point_mode"], point_read_mode=rec["point_read_mode"], angle_unit=rec["angle_unit"])

                # 3. colour ---------------------------------------------------------------
                cm: dict[str, str] = {}
                for opt in ASSUMPTIONS["color_mode"]["options"]:
                    ln = None
                    try:
                        ln = ms.AddLine(base.point((0, 0, 0)), base.point((1, 0, 0)))
                        ad_c = IcadAdapter(self.connector, lambda: self._app(), replace(base.profile, color_mode=opt))
                        ad_c._set_color_once(ln, 3)
                        got = base.get_color(ln)
                        cm[opt] = "ok" if got == 3 else f"read back {got}"
                    except Exception as exc:  # noqa: BLE001
                        cm[opt] = f"error: {str(exc)[:200]}"
                    finally:
                        _del(ln)
                pick_first("color_mode", cm)
                base = ad_with(point_mode=rec["point_mode"], point_read_mode=rec["point_read_mode"],
                               angle_unit=rec["angle_unit"], color_mode=rec["color_mode"])

                # 4. object arrays + hatch boundary ------------------------------------
                hm: dict[str, str] = {}
                found = None
                for hmode in ASSUMPTIONS["hatch_mode"]["options"]:
                    for amode in ASSUMPTIONS["object_array_mode"]["options"]:
                        key = f"{hmode}+{amode}"
                        pl = hatch = None
                        try:
                            pl = ms.AddLightWeightPolyline(base.points([(0, 0, 0), (10, 0, 0), (10, 5, 0), (0, 5, 0)]))
                            pl.Closed = True
                            hatch = ms.AddHatch(VIC_HATCH_PREDEFINED, "SOLID", True)
                            ad_h = IcadAdapter(self.connector, lambda: self._app(),
                                               replace(base.profile, hatch_mode=hmode, object_array_mode=amode))
                            ad_h._hatch_boundary_once(doc, hatch, [pl], (5, 2.5, 0))
                            try:
                                area = float(hatch.Area)
                            except Exception:
                                area = None
                            hm[key] = "ok" if (area is None or abs(area - 50) < 1e-3) else f"area {area}"
                            if hm[key] == "ok" and found is None:
                                found = (hmode, amode)
                        except Exception as exc:  # noqa: BLE001
                            hm[key] = f"error: {str(exc)[:200]}"
                        finally:
                            _del(hatch, pl)
                results["hatch_mode+object_array_mode"] = hm
                if found:
                    rec["hatch_mode"], rec["object_array_mode"] = found
                base = IcadAdapter(self.connector, lambda: self._app(),
                                   replace(base.profile, hatch_mode=rec["hatch_mode"], object_array_mode=rec["object_array_mode"]))

                # 5. intersect_mode -----------------------------------------------------
                im: dict[str, str] = {}
                l1 = l2 = None
                try:
                    l1 = ms.AddLine(base.point((0, 0, 0)), base.point((10, 10, 0)))
                    l2 = ms.AddLine(base.point((0, 10, 0)), base.point((10, 0, 0)))
                    for opt in ASSUMPTIONS["intersect_mode"]["options"]:
                        try:
                            ad_i = IcadAdapter(self.connector, lambda: self._app(), replace(base.profile, intersect_mode=opt))
                            pts = ad_i._intersect_once(l1, l2, 0)
                            im[opt] = "ok" if pts and _close(pts[0][:2], (5.0, 5.0), 1e-3) else f"got {pts}"
                        except Exception as exc:  # noqa: BLE001
                            im[opt] = f"error: {str(exc)[:200]}"
                finally:
                    _del(l1, l2)
                pick_first("intersect_mode", im)

                # 6. bulge_mode ---------------------------------------------------------
                bm: dict[str, str] = {}
                for opt in ASSUMPTIONS["bulge_mode"]["options"]:
                    ent = None
                    try:
                        ad_b = IcadAdapter(self.connector, lambda: self._app(), replace(base.profile, bulge_mode=opt))
                        if opt == "set_bulge":
                            ent = ms.AddLightWeightPolyline(ad_b.points([(0, 0, 0), (10, 0, 0)]))
                            ent.SetBulge(0, 0.5)
                        else:
                            ent, _ = ad_b.add_bulged_polyline(ms, [(0, 0), (10, 0)], {0: 0.5}, False)
                        bm[opt] = "ok"
                    except Exception as exc:  # noqa: BLE001
                        bm[opt] = f"error: {str(exc)[:200]}"
                    finally:
                        _del(ent)
                pick_first("bulge_mode", bm)

                # 7. coordinates_mode ---------------------------------------------------
                cdm: dict[str, str] = {}
                for opt in ASSUMPTIONS["coordinates_mode"]["options"]:
                    pl = ent2 = None
                    try:
                        pl = ms.AddLightWeightPolyline(base.points([(0, 0, 0), (5, 0, 0)]))
                        ad_cd = IcadAdapter(self.connector, lambda: self._app(), replace(base.profile, coordinates_mode=opt))
                        if opt == "put_coordinates":
                            ad_cd.put_ref(pl, "Coordinates", ad_cd.points([(0, 0, 0), (10, 0, 0), (10, 5, 0)]))
                            got = ad_cd.read_points(pl.Coordinates)
                            cdm[opt] = "ok" if len(got) == 3 else f"len={len(got)}"
                        else:
                            ent2, recd = ad_cd.set_polyline_coordinates(ms, pl, [(0, 0), (10, 0), (10, 5)], False)
                            cdm[opt] = "ok" if recd else "unexpected"
                    except Exception as exc:  # noqa: BLE001
                        cdm[opt] = f"error: {str(exc)[:200]}"
                    finally:
                        _del(ent2, pl)
                pick_first("coordinates_mode", cdm)

                # 8. spline_mode --------------------------------------------------------
                spm: dict[str, str] = {}
                for opt in ASSUMPTIONS["spline_mode"]["options"]:
                    ent = None
                    try:
                        ad_s = IcadAdapter(self.connector, lambda: self._app(), replace(base.profile, spline_mode=opt))
                        pts = [(0.0, 0.0, 0.0), (5.0, 5.0, 0.0), (10.0, 0.0, 0.0)]
                        if opt == "add_spline":
                            ent = ms.AddSpline(ad_s.points(pts), ad_s.vector((1, 1, 0)), ad_s.vector((1, -1, 0)))
                        else:
                            ent, _ = ad_s.add_spline(ms, pts)
                        spm[opt] = "ok"
                    except Exception as exc:  # noqa: BLE001
                        spm[opt] = f"error: {str(exc)[:200]}"
                    finally:
                        _del(ent)
                pick_first("spline_mode", spm)

                # 9. ellipse_mode -------------------------------------------------------
                elm: dict[str, str] = {}
                for opt in ASSUMPTIONS["ellipse_mode"]["options"]:
                    ent = None
                    try:
                        ad_e = IcadAdapter(self.connector, lambda: self._app(), replace(base.profile, ellipse_mode=opt))
                        if opt == "add_ellipse":
                            ent = ms.AddEllipse(ad_e.point((0, 0, 0)), ad_e.vector((10, 0, 0)), 0.5)
                        else:
                            ent, _ = ad_e.add_ellipse(ms, (0, 0, 0), (10, 0, 0), 0.5)
                        elm[opt] = "ok"
                    except Exception as exc:  # noqa: BLE001
                        elm[opt] = f"error: {str(exc)[:200]}"
                    finally:
                        _del(ent)
                pick_first("ellipse_mode", elm)

                # 10. table_mode --------------------------------------------------------
                tbm: dict[str, str] = {}
                for opt in ASSUMPTIONS["table_mode"]["options"]:
                    ents: list[Any] = []
                    try:
                        ad_t = IcadAdapter(self.connector, lambda: self._app(), replace(base.profile, table_mode=opt))
                        if opt == "add_table":
                            t = ms.AddTable(ad_t.point((0, 0, 0)), 2, 2, 5.0, 20.0)
                            ents = [t]
                            t.SetText(0, 0, "A")
                        else:
                            ents, _ = ad_t.add_table(ms, (0, 0, 0), 2, 2, 5.0, 20.0, [["A", "B"], ["1", "2"]])
                        tbm[opt] = "ok"
                    except Exception as exc:  # noqa: BLE001
                        tbm[opt] = f"error: {str(exc)[:200]}"
                    finally:
                        _del(ents)
                pick_first("table_mode", tbm)

                # 11. leader_mode -------------------------------------------------------
                ldm: dict[str, str] = {}
                for opt in ASSUMPTIONS["leader_mode"]["options"]:
                    ents = []
                    try:
                        ad_l = IcadAdapter(self.connector, lambda: self._app(), replace(base.profile, leader_mode=opt))
                        if opt == "add_leader":
                            mt = ms.AddMText(ad_l.point((20, 20, 0)), 30.0, "N")
                            ents = [mt]
                            ld = ms.AddLeader(ad_l.points([(0, 0, 0), (10, 20, 0), (20, 20, 0)]), mt, 2)
                            ents.append(ld)
                        else:
                            ents, _ = ad_l.add_leader(ms, [(0, 0, 0), (10, 20, 0), (20, 20, 0)], "N")
                        ldm[opt] = "ok"
                    except Exception as exc:  # noqa: BLE001
                        ldm[opt] = f"error: {str(exc)[:200]}"
                    finally:
                        _del(ents)
                pick_first("leader_mode", ldm)

                # 12. gradient_mode -----------------------------------------------------
                grm: dict[str, str] = {}
                for opt in ASSUMPTIONS["gradient_mode"]["options"]:
                    pl = h = None
                    try:
                        pl = ms.AddLightWeightPolyline(base.points([(0, 0, 0), (10, 0, 0), (10, 5, 0), (0, 5, 0)]))
                        pl.Closed = True
                        h = ms.AddHatch(VIC_HATCH_PREDEFINED, "SOLID", True)
                        base.hatch_boundary(doc, h, [pl], (5, 2.5, 0))
                        ad_g = IcadAdapter(self.connector, lambda: self._app(), replace(base.profile, gradient_mode=opt))
                        if opt == "gradient_props":
                            c1 = app.Library.CreateColor(1)
                            c2 = app.Library.CreateColor(5)
                            ad_g.put_ref(h, "GradientColor1", c1)
                            ad_g.put_ref(h, "GradientColor2", c2)
                            h.GradientAngle = ad_g.angle_out(45.0)
                        else:
                            ad_g.set_gradient(h, 1, 5, 45.0)
                        grm[opt] = "ok"
                    except Exception as exc:  # noqa: BLE001
                        grm[opt] = f"error: {str(exc)[:200]}"
                    finally:
                        _del(h, pl)
                pick_first("gradient_mode", grm)

                # 13. inner_loop_mode ---------------------------------------------------
                ilm: dict[str, str] = {}
                for opt in ASSUMPTIONS["inner_loop_mode"]["options"]:
                    p_out = p_in = h = None
                    try:
                        p_out = ms.AddLightWeightPolyline(base.points([(0, 0, 0), (20, 0, 0), (20, 20, 0), (0, 20, 0)]))
                        p_out.Closed = True
                        p_in = ms.AddLightWeightPolyline(base.points([(5, 5, 0), (15, 5, 0), (15, 15, 0), (5, 15, 0)]))
                        p_in.Closed = True
                        h = ms.AddHatch(VIC_HATCH_PREDEFINED, "SOLID", True)
                        base.hatch_boundary(doc, h, [p_out], (2, 2, 0))
                        ad_il = IcadAdapter(self.connector, lambda: self._app(), replace(base.profile, inner_loop_mode=opt))
                        if opt == "append_inner_loop":
                            h.AppendInnerLoop(ad_il.object_array([p_in]))
                        elif opt == "apply_hatch_islands":
                            ss = ad_il.selection_set(doc, [p_out, p_in], "PCMCP_PROBE_IL")
                            try:
                                h.ApplyHatch(ss, ad_il.points([(2, 2, 0)]))
                            finally:
                                _del(ss)
                        ilm[opt] = "ok"
                    except Exception as exc:  # noqa: BLE001
                        ilm[opt] = f"error: {str(exc)[:200]}"
                    finally:
                        _del(h, p_in, p_out)
                pick_first("inner_loop_mode", ilm)

                # 14. wipeout_mode ------------------------------------------------------
                wom: dict[str, str] = {}
                for opt in ASSUMPTIONS["wipeout_mode"]["options"]:
                    ents = []
                    try:
                        ad_w = IcadAdapter(self.connector, lambda: self._app(), replace(base.profile, wipeout_mode=opt))
                        pts = [(0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (10.0, 10.0, 0.0), (0.0, 10.0, 0.0)]
                        if opt == "add_wipeout":
                            ents = [ms.AddWipeout(ad_w.points(pts))]
                        elif opt == "command":
                            if not self.settings.advanced_mode:
                                wom[opt] = "skipped (advanced mode off)"
                                continue
                            before = int(ms.Count)
                            ad_w.send_command(doc, "_WIPEOUT 0,0 10,0 10,10 0,10 \n")
                            if int(ms.Count) <= before:
                                raise RuntimeError("no wipeout created")
                            ents = [ms.Item(int(ms.Count) - 1)]
                        else:
                            ents, _ = ad_w.add_wipeout(doc, ms, pts, allow_advanced=False)
                        wom[opt] = "ok"
                    except Exception as exc:  # noqa: BLE001
                        wom[opt] = f"error: {str(exc)[:200]}"
                    finally:
                        _del(ents)
                pick_first("wipeout_mode", wom)

                # 15. xline_mode --------------------------------------------------------
                xlm: dict[str, str] = {}
                for opt in ASSUMPTIONS["xline_mode"]["options"]:
                    ent = None
                    try:
                        ad_x = IcadAdapter(self.connector, lambda: self._app(), replace(base.profile, xline_mode=opt))
                        if opt == "add_infinite_line":
                            ent = ms.AddInfiniteLine(ad_x.point((0, 0, 0)), ad_x.point((10, 0, 0)))
                        else:
                            ent, _ = ad_x.add_xline(ms, (0, 0, 0), (10, 0, 0))
                        xlm[opt] = "ok"
                    except Exception as exc:  # noqa: BLE001
                        xlm[opt] = f"error: {str(exc)[:200]}"
                    finally:
                        _del(ent)
                pick_first("xline_mode", xlm)

                # 16. xdata_mode --------------------------------------------------------
                xdm: dict[str, str] = {}
                for opt in ASSUMPTIONS["xdata_mode"]["options"]:
                    ln = None
                    try:
                        ln = ms.AddLine(base.point((0, 0, 0)), base.point((1, 0, 0)))
                        ad_xd = IcadAdapter(self.connector, lambda: self._app(), replace(base.profile, xdata_mode=opt))
                        if opt == "variant_arrays":
                            ln.SetXData(self.connector.int16_array([1001, 1000]), self.connector.variant_array(["PCMCP", "probe"]))
                        else:
                            ln.SetXData((1001, 1000), ("PCMCP", "probe"))
                        got = ad_xd.get_xdata(ln, "PCMCP")
                        xdm[opt] = "ok" if any(str(d.get("value")) == "probe" for d in got) else f"read back {got}"
                    except Exception as exc:  # noqa: BLE001
                        xdm[opt] = f"error: {str(exc)[:200]}"
                    finally:
                        _del(ln)
                pick_first("xdata_mode", xdm)

                # 17. copy_objects_mode -------------------------------------------------
                cpm: dict[str, str] = {}
                for opt in ASSUMPTIONS["copy_objects_mode"]["options"]:
                    ln = None
                    copied: list[Any] = []
                    try:
                        ln = ms.AddLine(base.point((0, 0, 0)), base.point((5, 0, 0)))
                        ps = doc.PaperSpace
                        ad_cp = IcadAdapter(self.connector, lambda: self._app(), replace(base.profile, copy_objects_mode=opt))
                        if opt == "copy_objects":
                            res = doc.CopyObjects(ad_cp.object_array([ln]), ps)
                            if isinstance(res, tuple) and len(res) == 2 and (res[1] is None or isinstance(res[0], tuple)):
                                res = res[0]
                            copied = [ad_cp.wrap_dispatch(x) for x in ad_cp.items(res)]
                            cpm[opt] = "ok" if len(copied) == 1 else f"count={len(copied)}"
                        else:
                            copied, _ = ad_cp.copy_objects(doc, [ln], ps)
                            cpm[opt] = "ok" if len(copied) == 1 else f"count={len(copied)}"
                    except Exception as exc:  # noqa: BLE001
                        cpm[opt] = f"error: {str(exc)[:200]}"
                    finally:
                        _del(copied, ln)
                pick_first("copy_objects_mode", cpm)

                # 18. screenshot_mode ---------------------------------------------------
                scm: dict[str, str] = {}
                try:
                    hwnd = int(getattr(doc, "HWND", 0) or 0)
                except Exception:
                    hwnd = 0
                if hwnd:
                    for opt in ASSUMPTIONS["screenshot_mode"]["options"]:
                        try:
                            data, w, h = self.connector.capture_window(hwnd, opt)
                            scm[opt] = "ok" if data.startswith(b"\x89PNG") and w > 0 and h > 0 else "invalid png"
                        except Exception as exc:  # noqa: BLE001
                            scm[opt] = f"error: {str(exc)[:200]}"
                else:
                    for opt in ASSUMPTIONS["screenshot_mode"]["options"]:
                        scm[opt] = "no HWND on scratch document"
                pick_first("screenshot_mode", scm)

                # 19 & 20. command_mode & lisp_result_mode (advanced mode only) ---------
                cmdm: dict[str, str] = {}
                lispm: dict[str, str] = {}
                if self.settings.advanced_mode:
                    for opt in ASSUMPTIONS["command_mode"]["options"]:
                        try:
                            if opt == "send_command":
                                doc.SendCommand('(setvar "USERS1" "pcmcp_cmd_ok")\n')
                            else:
                                app.RunCommand('(setvar "USERS1" "pcmcp_cmd_ok")\n')
                            cmdm[opt] = "ok"
                        except Exception as exc:  # noqa: BLE001
                            cmdm[opt] = f"error: {str(exc)[:200]}"
                    pick_first("command_mode", cmdm)
                    ad_cmd = IcadAdapter(self.connector, lambda: self._app(), replace(base.profile, command_mode=rec["command_mode"]))
                    for opt in ASSUMPTIONS["lisp_result_mode"]["options"]:
                        try:
                            if opt == "get_lisp_variable":
                                ad_cmd.send_command(doc, '(setq _pcmcp_probe (+ 2 3))\n')
                                v = doc.GetLispVariable("_pcmcp_probe")
                                lispm[opt] = "ok" if str(v) == "5" else f"got {v!r}"
                            else:
                                ad_cmd.send_command(doc, '(setvar "USERS1" (vl-princ-to-string (+ 2 3)))\n')
                                v = doc.GetVariable("USERS1")
                                lispm[opt] = "ok" if str(v) == "5" else f"got {v!r}"
                        except Exception as exc:  # noqa: BLE001
                            lispm[opt] = f"error: {str(exc)[:200]}"
                    pick_first("lisp_result_mode", lispm)
                else:
                    results["command_mode"] = {"skipped": "advanced mode off"}
                    results["lisp_result_mode"] = {"skipped": "advanced mode off"}

                # 21. exports (files only under <work folder>/drawings/_probe) -------------------
                if include_exports:
                    pdir = self.paths.root / "_probe"
                    pdir.mkdir(parents=True, exist_ok=True)
                    ms.AddLine(base.point((0, 0, 0)), base.point((100, 50, 0)))
                    em: dict[str, str] = {}
                    stamp = time.strftime("%H%M%S")
                    for opt in ASSUMPTIONS["export_name_mode"]["options"]:
                        target = pdir / f"probe_{stamp}_{opt}.dxf"
                        try:
                            ad_ex = IcadAdapter(self.connector, lambda: self._app(), replace(base.profile, export_name_mode=opt))
                            ad_ex._export_once(doc, target, "dxf")
                            em[opt] = "ok" if target.exists() else "no file"
                            if target.exists():
                                self.paths.record_produced(target)
                        except Exception as exc:  # noqa: BLE001
                            em[opt] = f"error: {str(exc)[:200]}"
                    pick_first("export_name_mode", em)
                    pm2: dict[str, str] = {}
                    from .ops_layout import _rank_pdf_devices

                    for opt in ASSUMPTIONS["pdf_mode"]["options"]:
                        if opt == "export" and pm2.get("plot_manager") == "ok":
                            # Avoid progeCAD's modal 'Esporta in PDF' dialog when PlotManager already works silently
                            pm2[opt] = "skipped (plot_manager ok; Export PDF opens modal dialog on progeCAD ITA)"
                            continue
                        target = pdir / f"probe_{stamp}_{opt}.pdf"
                        try:
                            ad_p = IcadAdapter(self.connector, lambda: self._app(),
                                               replace(base.profile, pdf_mode=opt, export_name_mode=rec["export_name_mode"]))
                            dev = None
                            if opt == "plot_manager":
                                lay = doc.ActiveLayout
                                try:
                                    lay.RefreshPlotDeviceInfo()
                                except Exception:
                                    pass
                                devs = [str(d) for d in (lay.GetPlotDeviceNames() or ())]
                                pdfs = _rank_pdf_devices(devs)
                                if not pdfs:
                                    pm2[opt] = f"no PDF device among {devs[:20]}"
                                    continue
                                dev = pdfs[0]
                            ad_p._plot_pdf_once(doc, target, dev, None)
                            pm2[opt] = "ok" if target.exists() else "no file"
                            if target.exists():
                                self.paths.record_produced(target)
                        except Exception as exc:  # noqa: BLE001
                            pm2[opt] = f"error: {str(exc)[:200]}"
                    pick_first("pdf_mode", pm2)
            finally:
                try:
                    doc.Close(False)
                except Exception:
                    pass
            undetermined = [k for k, v in (("point_mode", results.get("point_mode", {}).get(rec["point_mode"])),
                                           ("color_mode", results.get("color_mode", {}).get(rec["color_mode"])))
                            if v != "ok"]
            if "verdict" in results.get("angle_unit", {}) and not results["angle_unit"]["verdict"].startswith(("radians", "degrees")):
                undetermined.append("angle_unit")
            hatch_ok = any(v == "ok" for v in results.get("hatch_mode+object_array_mode", {}).values())
            if not hatch_ok:
                undetermined.append("hatch_mode/object_array_mode")
            rec["verified"] = not undetermined
            rec["source"] = "adapter_probe " + time.strftime("%Y-%m-%d %H:%M:%S")
            return {"results": results, "recommended": rec, "undetermined": undetermined, "app_version": self.app_info.get("version")}

        out = self.call(run, "adapter_probe", timeout=max(self.settings.call_timeout_s, 240))
        if apply:
            changes = {k: v for k, v in out["recommended"].items() if k not in ("verified", "source")}
            changes["source"] = out["recommended"]["source"]
            out["applied"] = self.adapter_set_profile(changes, persist=persist, verified=out["recommended"]["verified"])
        return out
