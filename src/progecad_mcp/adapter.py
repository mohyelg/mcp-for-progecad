"""The single place for every UNVERIFIED assumption about progeCAD's ActiveX API.

No other module creates points, converts angles, assigns colours, builds
object arrays, or reads points back from progeCAD. Each assumption has a
named setting in :class:`AdapterProfile`; ``adapter_probe`` (and phase 1 of
``scripts/validate_live.py``) measures every one of them on a real seat and
recommends a profile. One corrected value in ``adapter_profile.json`` (or one
``adapter_set_profile`` call) then fixes every tool at once.

Defaults follow the COM reference installed with progeCAD; see :data:`ASSUMPTIONS` for the source of each.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any, Callable, Iterable

from .errors import CadError

# enum values
VIC_COLOR_BY_ACI = 195            # IcColorMethod
VIC_EXTEND_NONE = 0               # IntersectOptions
VIC_EXTEND_THIS = 1
VIC_EXTEND_BOTH = 3
VIC_HATCH_PREDEFINED = 1          # HatchType
VIC_HATCH_USER = 0

ASSUMPTIONS: dict[str, dict] = {
    "point_mode": {
        "default": "library",
        "options": ["library", "convert", "app_interface"],
        "what": "How geometry Point arguments are made: Library.CreatePoint(x,y,z) | Library.ConvertArrayToPoint(array, True) | Application.CreatePointInterface(x,y,z)",
        "source": "Reference: ModelSpace.AddLine takes 'Point' objects; Library~CreatePoint example.",
    },
    "point_read_mode": {
        "default": "object",
        "options": ["object", "variant"],
        "what": "How a Point property read back (Line.StartPoint, Circle.Center ...) is decoded: object with .x/.y/.z | VARIANT array of doubles",
        "source": "Reference: properties typed 'As Point'.",
    },
    "angle_unit": {
        "default": "radians",
        "options": ["radians", "degrees"],
        "what": "Unit progeCAD expects for AddArc angles, Rotate, Text/Block rotation, hatch angle, polar arrays, AddDimRotated",
        "source": "Unit not documented; AutoCAD/IntelliCAD convention is radians.",
    },
    "color_mode": {
        "default": "object_put",
        "options": ["object_put", "object_inplace", "truecolor_put"],
        "what": "How an ACI colour is assigned: get .color object, set ColorMethod/ColorIndex, assign it back | set .color.ColorIndex in place | same via .TrueColor",
        "source": "Reference: Layer~color example (get, set ColorMethod/ColorIndex, assign back).",
    },
    "object_array_mode": {
        "default": "variant_dispatch",
        "options": ["variant_dispatch", "variant_variant", "tuple"],
        "what": "How arrays of entities are passed (Hatch.AppendOuterLoop, SelectionSet.AddItems, SetLayoutsToPlot uses strings): VARIANT(VT_ARRAY|VT_DISPATCH) | VARIANT(VT_ARRAY|VT_VARIANT) | plain Python tuple",
        "source": "The reference types them 'As Variant' without detail.",
    },
    "hatch_mode": {
        "default": "append_outer_loop",
        "options": ["append_outer_loop", "apply_hatch"],
        "what": "How a hatch gets its boundary: Hatch.AppendOuterLoop(objects) | Hatch.ApplyHatch(SelectionSet, Points)",
        "source": "Both members exist in the reference.",
    },
    "pdf_mode": {
        "default": "plot_manager",
        "options": ["plot_manager", "export"],
        "what": "How a PDF is produced: Application.PlotManager (Printer=<PDF device>, PlotToFile) | Document.Export(name, 'PDF')",
        "source": "PlotManager.PlotToFile and Document.Export both exist; which formats Export accepts is not listed.",
    },
    "export_name_mode": {
        "default": "without_extension",
        "options": ["without_extension", "with_extension"],
        "what": "Whether Document.Export's FileName argument carries the extension (Extension is passed separately)",
        "source": "Export takes a file name and a separate extension; whether the name must repeat the extension is unclear, so it is measured.",
    },
    # ---- added for the full tool set; each has an automatic fallback route ----
    "intersect_mode": {
        "default": "intersect_with",
        "options": ["intersect_with", "geometry"],
        "what": "Intersections for trim/extend/boundary/snaps: Entity.IntersectWith | own geometry from read-back shapes (line/arc/circle/polyline)",
        "source": "Reference: Entity~IntersectWith returns 'Points'.",
    },
    "bulge_mode": {
        "default": "set_bulge",
        "options": ["set_bulge", "segments"],
        "what": "Arc segments in LWPolylines (revcloud, polyline fillet, walls): LWPolyline.SetBulge(i, b) | approximate arcs with short straight segments",
        "source": "Reference: LWPolyline~SetBulge.",
    },
    "coordinates_mode": {
        "default": "put_coordinates",
        "options": ["put_coordinates", "recreate"],
        "what": "Changing polyline vertices: assign LWPolyline.Coordinates | delete and recreate the polyline (new handle) with the same layer/colour",
        "source": "Reference: LWPolyline~Coordinates is read/write 'As Points'.",
    },
    "spline_mode": {
        "default": "add_spline",
        "options": ["add_spline", "polyline_approx"],
        "what": "Splines: ModelSpace.AddSpline(Points, StartTangent, EndTangent) | Catmull-Rom approximation as an LWPolyline",
        "source": "Reference: ModelSpace~AddSpline.",
    },
    "ellipse_mode": {
        "default": "add_ellipse",
        "options": ["add_ellipse", "polyline_approx"],
        "what": "Ellipses: ModelSpace.AddEllipse(Center, MajorAxis, RadiusRatio) | closed LWPolyline approximation",
        "source": "Reference: ModelSpace~AddEllipse. MajorAxis is a vector Point.",
    },
    "table_mode": {
        "default": "add_table",
        "options": ["add_table", "lines_text"],
        "what": "Tables (schedules, BOM, revisions): ModelSpace.AddTable(Point, rows, cols, rowH, colW) + SetText | native lines and TEXT entities",
        "source": "Reference: ModelSpace~AddTable; Table cell API not exercised.",
    },
    "leader_mode": {
        "default": "add_leader",
        "options": ["add_leader", "lines_arrow"],
        "what": "Leaders/multileaders: ModelSpace.AddLeader(Points, Annotation, Type) | polyline + solid-hatch arrowhead + MTEXT",
        "source": "Reference: ModelSpace~AddLeader (no AddMLeader).",
    },
    "gradient_mode": {
        "default": "gradient_props",
        "options": ["gradient_props", "solid_fallback"],
        "what": "Gradient fills: AddHatch(gradient type) + GradientColor1/2, GradientAngle | SOLID hatch in colour 1 (reported as degraded)",
        "source": "Reference: Hatch~GradientColor1/2/GradientAngle; no creation example.",
    },
    "inner_loop_mode": {
        "default": "append_inner_loop",
        "options": ["append_inner_loop", "apply_hatch_islands", "outer_only"],
        "what": "Hatch islands: Hatch.AppendInnerLoop (undocumented, tried dynamically) | ApplyHatch with all loops (island detection) | outer loop only (islands reported as not applied)",
        "source": "The reference lists only AppendOuterLoop and ApplyHatch.",
    },
    "wipeout_mode": {
        "default": "add_wipeout",
        "options": ["add_wipeout", "command", "solid_mask"],
        "what": "Wipeouts: ModelSpace.AddWipeout (undocumented, tried dynamically) | _WIPEOUT command (advanced mode only) | SOLID hatch in background colour + frame polyline",
        "source": "No AddWipeout in the reference.",
    },
    "xline_mode": {
        "default": "add_infinite_line",
        "options": ["add_infinite_line", "long_line"],
        "what": "Construction lines: ModelSpace.AddInfiniteLine(Point, Point) | a 1e6-unit LINE on layer MCP_COSTRUZIONE",
        "source": "Reference: ModelSpace~AddInfiniteLine.",
    },
    "xdata_mode": {
        "default": "variant_arrays",
        "options": ["variant_arrays", "tuples"],
        "what": "Entity.SetXData(types, values): VARIANT(VT_ARRAY|VT_I2) + VARIANT(VT_ARRAY|VT_VARIANT) | plain tuples",
        "source": "Reference: Entity~SetXData 'As Variant'.",
    },
    "copy_objects_mode": {
        "default": "copy_objects",
        "options": ["copy_objects", "recreate"],
        "what": "Moving entities between model and paper space: Document.CopyObjects(objects, owner) | recreate from read-back geometry (lines, arcs, circles, polylines, text)",
        "source": "Reference: Document~CopyObjects.",
    },
    "screenshot_mode": {
        "default": "print_window",
        "options": ["print_window", "bitblt"],
        "what": "Screenshot of the bound drawing's window only: PrintWindow(PW_RENDERFULLCONTENT) | BitBlt from the window DC",
        "source": "Win32; Document.HWND.",
    },
    "command_mode": {
        "default": "send_command",
        "options": ["send_command", "run_command"],
        "what": "Advanced mode only: Document.SendCommand(string) | Application.RunCommand(string)",
        "source": "Reference: Document~SendCommand, Application~RunCommand.",
    },
    "lisp_result_mode": {
        "default": "get_lisp_variable",
        "options": ["get_lisp_variable", "users1"],
        "what": "Advanced mode only: read a LISP result via Document.GetLispVariable | via (setvar \"USERS1\" ...) + GetVariable",
        "source": "Reference: Document~GetLispVariable.",
    },
}


@dataclass
class AdapterProfile:
    point_mode: str = "library"
    point_read_mode: str = "object"
    angle_unit: str = "radians"
    color_mode: str = "object_put"
    object_array_mode: str = "variant_dispatch"
    hatch_mode: str = "append_outer_loop"
    pdf_mode: str = "plot_manager"
    export_name_mode: str = "without_extension"
    intersect_mode: str = "intersect_with"
    bulge_mode: str = "set_bulge"
    coordinates_mode: str = "put_coordinates"
    spline_mode: str = "add_spline"
    ellipse_mode: str = "add_ellipse"
    table_mode: str = "add_table"
    leader_mode: str = "add_leader"
    gradient_mode: str = "gradient_props"
    inner_loop_mode: str = "append_inner_loop"
    wipeout_mode: str = "add_wipeout"
    xline_mode: str = "add_infinite_line"
    xdata_mode: str = "variant_arrays"
    copy_objects_mode: str = "copy_objects"
    screenshot_mode: str = "print_window"
    command_mode: str = "send_command"
    lisp_result_mode: str = "get_lisp_variable"
    verified: bool = False  # True only when written from a live probe
    source: str = "built-in defaults, not verified on this PC"

    def validate(self) -> "AdapterProfile":
        for f in fields(self):
            if f.name in ASSUMPTIONS:
                val = getattr(self, f.name)
                if val not in ASSUMPTIONS[f.name]["options"]:
                    raise CadError("invalid_argument", f"adapter profile {f.name}={val!r}; options {ASSUMPTIONS[f.name]['options']}")
        return self

    @classmethod
    def from_dict(cls, data: dict) -> "AdapterProfile":
        known = {f.name for f in fields(cls)}
        unknown = set(data) - known
        if unknown:
            raise CadError("invalid_argument", f"unknown adapter profile keys {sorted(unknown)}")
        return cls(**data).validate()

    @classmethod
    def load(cls, path: Path | None) -> "AdapterProfile":
        if path is None or not path.exists():
            return cls()
        try:
            return cls.from_dict(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError) as exc:
            raise CadError("invalid_argument", f"cannot read adapter profile {path}: {exc}") from None

    def to_dict(self) -> dict:
        return asdict(self)


class IcadAdapter:
    """Applies an :class:`AdapterProfile`. ``lib`` and ``app`` are callables so
    that the adapter never holds proxies across STA worker resets."""

    def __init__(self, connector: Any, app: Callable[[], Any], profile: AdapterProfile | None = None) -> None:
        self.connector = connector
        self._app = app
        self.profile = profile or AdapterProfile()
        self.switches: list[dict] = []  # automatic route changes made this session

    # ------------------------------------------------------------------ automatic fallback routes
    # CadError kinds that mean "the caller asked for something wrong", not "this route failed"
    _NOT_ROUTE_ERRORS = {"invalid_argument", "not_found", "document_not_writable", "path_outside_workdir", "file_exists",
                         "transaction_open", "no_bound_document", "advanced_disabled"}

    def fallback(self, key: str, attempt: Callable[[], Any], check: Callable[[Any], bool] | None = None,
                 options: list[str] | None = None) -> Any:
        """Run ``attempt`` under the profile's value for ``key``; if it raises (or ``check`` rejects
        the result) try every other documented option. A route that works is kept in the in-memory
        profile and recorded in ``self.switches``, so the next call goes straight to it - a failing
        assumption on the live seat corrects itself without another development round."""
        opts = options or ASSUMPTIONS[key]["options"]
        original = getattr(self.profile, key)
        order = [original] + [o for o in opts if o != original]
        errors: dict[str, str] = {}
        for opt in order:
            setattr(self.profile, key, opt)
            try:
                res = attempt()
                if check is not None and not check(res):
                    raise RuntimeError("route ran but the read-back check failed")
            except CadError as exc:
                if exc.kind in self._NOT_ROUTE_ERRORS:
                    setattr(self.profile, key, original)
                    raise
                errors[opt] = f"{exc.kind}: {exc}"[:240]
                continue
            except Exception as exc:  # noqa: BLE001 - every route failure is recorded, then the next is tried
                errors[opt] = f"{type(exc).__name__}: {exc}"[:240]
                continue
            if opt != original:
                self.switches.append({"assumption": key, "from": original, "to": opt, "errors": errors})
                self.profile.verified = False
                self.profile.source = f"auto-fallback {key}: {original} -> {opt}"
            return res
        setattr(self.profile, key, original)
        raise CadError("unsupported", f"every route for {key} failed", routes=errors)

    # ------------------------------------------------------------------ angles
    def angle_out(self, degrees: float) -> float:
        return math.radians(degrees) if self.profile.angle_unit == "radians" else float(degrees)

    def angle_in(self, value: Any) -> float:
        v = float(value)
        return math.degrees(v) if self.profile.angle_unit == "radians" else v

    # ------------------------------------------------------------------ points
    def point(self, p: tuple[float, float, float]) -> Any:
        x, y, z = (float(p[0]), float(p[1]), float(p[2]) if len(p) > 2 else 0.0)
        mode = self.profile.point_mode
        app = self._app()
        if mode == "library":
            return app.Library.CreatePoint(x, y, z)
        if mode == "convert":
            return app.Library.ConvertArrayToPoint(self.connector.double_array([x, y, z]), True)
        return app.CreatePointInterface(x, y, z)

    def points(self, pts: Iterable[tuple[float, float, float]]) -> Any:
        coll = self._app().Library.CreatePoints()
        for p in pts:
            coll.Add(float(p[0]), float(p[1]), float(p[2]) if len(p) > 2 else 0.0)
        return coll

    def vector(self, v: tuple[float, float, float]) -> Any:
        """Create an IntelliCAD Vector (Library.CreateVector), falling back to Point on mocks."""
        x, y, z = (float(v[0]), float(v[1]), float(v[2]) if len(v) > 2 else 0.0)
        lib = self._app().Library
        fn = getattr(lib, "CreateVector", None)
        if callable(fn):
            return fn(x, y, z)
        return self.point((x, y, z))

    @staticmethod
    def wrap_dispatch(obj: Any) -> Any:
        """Ensure a raw PyIDispatch returned inside a COM tuple is wrapped for late-bound attribute access."""
        if obj is None or hasattr(obj, "EntityName") or hasattr(obj, "Handle"):
            return obj
        try:
            from win32com.client import dynamic

            return dynamic.Dispatch(obj)
        except Exception:
            return obj

    def to_region(self, space: Any, ent: Any) -> tuple[Any, Any | None]:
        """Return (region_entity, temp_region_to_delete_or_None) for AddExtrudedSolid/AddRevolvedSolid."""
        if "region" in str(getattr(ent, "EntityName", "")).lower():
            return ent, None

        def make_region() -> list[Any]:
            res = space.AddRegion(self.object_array([ent]))
            return [self.wrap_dispatch(r) for r in self.items(res)]

        regs = self.fallback("object_array_mode", make_region)
        if not regs:
            raise CadError("invalid_argument", "could not create a planar Region from the profile entity")
        return regs[0], regs[0]

    def read_point(self, value: Any) -> list[float]:
        def as_variant() -> list[float]:
            vals = list(value) + [0.0] * (3 - len(value))
            return [float(vals[0]), float(vals[1]), float(vals[2])]

        def as_object() -> list[float]:
            return [float(value.x), float(value.y), float(getattr(value, "z", 0.0) or 0.0)]

        first, second = (as_variant, as_object) if (self.profile.point_read_mode == "variant" or isinstance(value, (tuple, list))) else (as_object, as_variant)
        try:
            return first()
        except Exception:  # automatic fallback: the other decoding
            return second()

    def read_points(self, coll: Any) -> list[list[float]]:
        if isinstance(coll, (tuple, list)):
            flat = [float(v) for v in coll]
            return [[flat[i], flat[i + 1], 0.0] for i in range(0, len(flat) - 1, 2)]
        return [self.read_point(p) for p in self.items(coll)]

    def set_point_property(self, obj: Any, name: str, p: tuple[float, float, float]) -> None:
        self.connector.put_ref(obj, name, self.point(p))

    # ------------------------------------------------------------------ colours
    def set_color(self, obj: Any, index: int) -> None:
        """Assign an ACI colour; the read-back decides, and a failing route switches automatically."""
        self.fallback("color_mode", lambda: self._set_color_once(obj, index), check=lambda _: self.get_color(obj) == int(index))

    def _set_color_once(self, obj: Any, index: int) -> None:
        mode = self.profile.color_mode
        prop = "TrueColor" if mode == "truecolor_put" else "color"
        col = getattr(obj, prop)
        try:
            col.ColorMethod = VIC_COLOR_BY_ACI
        except Exception:
            pass
        col.ColorIndex = int(index)
        if mode != "object_inplace":
            self.connector.put_ref(obj, prop, col)

    def get_color(self, obj: Any) -> int | None:
        try:
            return int(obj.color.ColorIndex)
        except Exception:
            try:
                return int(obj.TrueColor.ColorIndex)
            except Exception:
                return None

    # ------------------------------------------------------------------ collections / arrays
    def object_array(self, objs: list[Any]) -> Any:
        return self.connector.object_array(list(objs), self.profile.object_array_mode)

    def string_array(self, values: list[str]) -> Any:
        return self.connector.string_array(list(values))

    @staticmethod
    def items(coll: Any) -> list[Any]:
        if coll is None:
            return []
        if isinstance(coll, (list, tuple)):
            return list(coll)
        n = int(coll.Count)
        return [coll.Item(i) for i in range(n)]

    def shape(self, ent: Any) -> dict:
        """Read back an entity's 2D shape for pure-geometry fallbacks (intersections, snaps, boundaries)."""
        try:
            name = str(ent.EntityName).lower()
        except Exception:
            return {"kind": "unknown"}
        if name in ("acdbline", "line"):
            return {"kind": "line", "start": self.read_point(ent.StartPoint), "end": self.read_point(ent.EndPoint)}
        if name in ("acdbcircle", "circle"):
            return {"kind": "circle", "center": self.read_point(ent.Center), "radius": float(ent.Radius)}
        if name in ("acdbarc", "arc"):
            return {
                "kind": "arc",
                "center": self.read_point(ent.Center),
                "radius": float(ent.Radius),
                "start_angle": math.radians(self.angle_in(ent.StartAngle)),
                "end_angle": math.radians(self.angle_in(ent.EndAngle)),
            }
        if "polyline" in name:
            verts = self.read_points(ent.Coordinates)
            try:
                closed = bool(ent.Closed)
            except Exception:
                closed = False
            return {"kind": "polyline", "vertices": verts, "closed": closed}
        return {"kind": name}

    def intersect(self, a: Any, b: Any, option: int = VIC_EXTEND_NONE) -> list[list[float]]:
        return self.fallback("intersect_mode", lambda: self._intersect_once(a, b, option))

    def _intersect_once(self, a: Any, b: Any, option: int) -> list[list[float]]:
        if self.profile.intersect_mode == "geometry":
            from . import geom2

            return [[x, y, 0.0] for x, y in geom2.intersect_shapes(
                self.shape(a), self.shape(b),
                extend_a=option in (1, 3), extend_b=option in (2, 3),
            )]
        res = a.IntersectWith(b, option)
        if res is None:
            return []
        if isinstance(res, (tuple, list)):
            flat = [float(v) for v in res]
            return [flat[i:i + 3] for i in range(0, len(flat) - 2, 3)]
        return [self.read_point(p) for p in self.items(res)]

    def bounding_box(self, ent: Any) -> tuple[list[float], list[float]]:
        lo, hi = self.point((0, 0, 0)), self.point((0, 0, 0))
        res = ent.GetBoundingBox(lo, hi)
        # late binding returns ByRef outputs as a tuple; in-process/mocks fill the objects
        if isinstance(res, tuple) and len(res) == 2:
            lo, hi = res
        return self.read_point(lo), self.read_point(hi)

    def selection_set(self, doc: Any, objs: list[Any], name: str) -> Any:
        sets = doc.SelectionSets
        try:
            sets.Item(name).Delete()
        except Exception:
            pass
        ss = sets.Add(name)
        if objs:
            ss.AddItems(self.object_array(objs))
        return ss

    # ------------------------------------------------------------------ hatch / export
    def hatch_boundary(self, doc: Any, hatch: Any, boundary: list[Any], seed: tuple[float, float, float] | None) -> None:
        def arrays() -> None:
            self.fallback("object_array_mode", lambda: self._hatch_boundary_once(doc, hatch, boundary, seed))

        self.fallback("hatch_mode", arrays)

    def _hatch_boundary_once(self, doc: Any, hatch: Any, boundary: list[Any], seed: tuple[float, float, float] | None) -> None:
        if self.profile.hatch_mode == "append_outer_loop":
            hatch.AppendOuterLoop(self.object_array(boundary))
        else:
            ss = self.selection_set(doc, boundary, "PCMCP_HATCH")
            seeds = self.points([seed] if seed else [])
            try:
                hatch.ApplyHatch(ss, seeds)
            finally:
                try:
                    ss.Delete()
                except Exception:
                    pass

    def export(self, doc: Any, target: Path, fmt: str) -> None:
        before = target.stat().st_mtime if target.exists() else None

        def produced(_: Any) -> bool:
            return target.exists() and (before is None or target.stat().st_mtime > before)

        self.fallback("export_name_mode", lambda: self._export_once(doc, target, fmt), check=produced)

    def _export_once(self, doc: Any, target: Path, fmt: str) -> None:
        name = str(target.with_suffix("")) if self.profile.export_name_mode == "without_extension" else str(target)
        ents = self.items(doc.ModelSpace)
        ss = self.selection_set(doc, ents, "PCMCP_EXP")
        try:
            try:
                doc.Export(name, fmt.upper(), ss)
            except TypeError:
                doc.Export(name, fmt.upper())
        finally:
            try:
                ss.Delete()
            except Exception:
                pass

    def plot_pdf(self, doc: Any, target: Path, device: str | None, layout: str | None) -> dict:
        before = target.stat().st_mtime if target.exists() else None

        def produced(_: Any) -> bool:
            return target.exists() and (before is None or target.stat().st_mtime > before)

        return self.fallback("pdf_mode", lambda: self._plot_pdf_once(doc, target, device, layout), check=produced)

    def _plot_pdf_once(self, doc: Any, target: Path, device: str | None, layout: str | None) -> dict:
        if self.profile.pdf_mode == "export":
            self._export_once(doc, target, "pdf")
            return {"method": "Document.Export"}
        import threading
        import time as _time

        app = self._app()
        pm = app.PlotManager
        try:
            pm.QuietErrorMode = True
        except Exception:
            pass
        # Configure the target layout's ConfigName so UseSettingsFromLayout=True uses the chosen PDF PC3 device
        lay_obj = None
        if layout:
            for l in self.items(doc.Layouts):
                if str(l.Name).lower() == str(layout).lower():
                    lay_obj = l
                    break
        if lay_obj is None:
            lay_obj = doc.ActiveLayout
        if device:
            try:
                lay_obj.ConfigName = device
            except Exception:
                pass
            try:
                lay_obj.RefreshPlotDeviceInfo()
            except Exception:
                pass
            try:
                if not getattr(lay_obj, "CanonicalMediaName", ""):
                    media = list(lay_obj.GetCanonicalMediaNames() or ())
                    if media:
                        lay_obj.CanonicalMediaName = str(media[0])
            except Exception:
                pass
            try:
                pm.Printer = device
            except Exception:
                pass
        try:
            pm.SetLayoutsToPlot(self.string_array([str(lay_obj.Name)]))
        except Exception:
            pass
        try:
            pm.UseSettingsFromLayout = True
        except Exception:
            pass

        # Dismiss progeCAD's post-plot 'File generato' (open PDF?) prompt without touching other windows
        stop_watch = threading.Event()
        pid = 0
        try:
            pid = int(getattr(app, "ProcessID", 0) or 0)
        except Exception:
            pid = 0

        def _watch_done() -> None:
            fn = getattr(self.connector, "dismiss_plot_done_dialog", None)
            if not callable(fn) or not pid:
                return
            while not stop_watch.wait(0.2):
                try:
                    if fn(pid):
                        return
                except Exception:
                    pass

        wt = threading.Thread(target=_watch_done, name="progecad-plot-watch", daemon=True)
        wt.start()
        try:
            pm.PlotToFile(str(target))
        finally:
            stop_watch.set()
            wt.join(timeout=0.5)
        return {"method": "PlotManager.PlotToFile", "printer": device, "layout": str(lay_obj.Name)}

    def put_ref(self, obj: Any, name: str, value: Any) -> None:
        self.connector.put_ref(obj, name, value)

    # ------------------------------------------------------------------ extended fallback routes
    def add_bulged_polyline(self, space: Any, verts: list[tuple[float, float]], bulges: dict[int, float],
                            closed: bool = False) -> tuple[Any, str]:
        """Create an LWPolyline with optional per-vertex bulges, falling back to segment approximation."""
        from . import geom2

        def attempt() -> tuple[Any, str]:
            if self.profile.bulge_mode == "set_bulge":
                pl = space.AddLightWeightPolyline(self.points([(v[0], v[1], 0.0) for v in verts]))
                try:
                    if closed:
                        pl.Closed = True
                    for idx, bval in bulges.items():
                        pl.SetBulge(int(idx), float(bval))
                except Exception:
                    try:
                        pl.Delete()
                    except Exception:
                        pass
                    raise
                return pl, "set_bulge"
            pts = geom2.expand_bulges_to_points(verts, bulges, closed=closed)
            pl = space.AddLightWeightPolyline(self.points(pts))
            if closed:
                pl.Closed = True
            return pl, "segments"

        return self.fallback("bulge_mode", attempt)

    def set_polyline_coordinates(self, space: Any, ent: Any, verts: list[tuple[float, float]],
                                 closed: bool | None = None, bulges: dict[int, float] | None = None) -> tuple[Any, bool]:
        """Update LWPolyline vertices (put_coordinates | recreate). Returns (entity, recreated)."""
        def attempt() -> tuple[Any, bool]:
            if self.profile.coordinates_mode == "put_coordinates":
                pts = self.points([(v[0], v[1], 0.0) for v in verts])
                self.put_ref(ent, "Coordinates", pts)
                if closed is not None:
                    ent.Closed = bool(closed)
                if bulges:
                    for idx, bval in bulges.items():
                        ent.SetBulge(int(idx), float(bval))
                got = self.read_points(ent.Coordinates)
                if len(got) != len(verts):
                    raise RuntimeError(f"Coordinates read-back length {len(got)} != {len(verts)}")
                return ent, False
            layer = str(getattr(ent, "Layer", "0"))
            col = self.get_color(ent)
            cl = bool(getattr(ent, "Closed", False)) if closed is None else bool(closed)
            if bulges:
                new_ent, _ = self.add_bulged_polyline(space, verts, bulges, closed=cl)
            else:
                new_ent = space.AddLightWeightPolyline(self.points([(v[0], v[1], 0.0) for v in verts]))
                if cl:
                    new_ent.Closed = True
            new_ent.Layer = layer
            if col is not None:
                try:
                    self.set_color(new_ent, col)
                except Exception:
                    pass
            return new_ent, True

        return self.fallback("coordinates_mode", attempt)

    def add_spline(self, space: Any, pts: list[tuple[float, float, float]],
                   start_tangent: tuple[float, float, float] | None = None,
                   end_tangent: tuple[float, float, float] | None = None) -> tuple[Any, str]:
        from . import geom2

        st = start_tangent or (pts[1][0] - pts[0][0], pts[1][1] - pts[0][1], 0.0)
        et = end_tangent or (pts[-1][0] - pts[-2][0], pts[-1][1] - pts[-2][1], 0.0)

        def attempt() -> tuple[Any, str]:
            if self.profile.spline_mode == "add_spline":
                return space.AddSpline(self.points(pts), self.vector(st), self.vector(et)), "add_spline"
            approx = geom2.catmull_rom_points(pts)
            return space.AddLightWeightPolyline(self.points(approx)), "polyline_approx"

        return self.fallback("spline_mode", attempt)

    def add_ellipse(self, space: Any, center: tuple[float, float, float],
                    major_axis: tuple[float, float, float], radius_ratio: float) -> tuple[Any, str]:
        from . import geom2

        def attempt() -> tuple[Any, str]:
            if self.profile.ellipse_mode == "add_ellipse":
                return space.AddEllipse(self.point(center), self.vector(major_axis), float(radius_ratio)), "add_ellipse"
            pts = geom2.ellipse_points(center, major_axis, radius_ratio)
            pl = space.AddLightWeightPolyline(self.points(pts))
            pl.Closed = True
            return pl, "polyline_approx"

        return self.fallback("ellipse_mode", attempt)

    def add_table(self, space: Any, insertion: tuple[float, float, float], rows: int, cols: int,
                  row_height: float, col_width: float, data: list[list[str]] | None = None,
                  text_height: float | None = None) -> tuple[list[Any], str]:
        """Create a native Table, or fall back to grid lines + TEXT entities."""
        th = text_height or max(1.0, row_height * 0.45)

        def attempt() -> tuple[list[Any], str]:
            if self.profile.table_mode == "add_table":
                tbl = space.AddTable(self.point(insertion), int(rows), int(cols), float(row_height), float(col_width))
                try:
                    if data:
                        for r_i, row in enumerate(data[:rows]):
                            for c_i, val in enumerate(row[:cols]):
                                tbl.SetText(r_i, c_i, str(val))
                except Exception:
                    try:
                        tbl.Delete()
                    except Exception:
                        pass
                    raise
                return [tbl], "add_table"
            # lines_text fallback: clean CAD table from lines + text
            ox, oy, oz = insertion
            total_w = cols * col_width
            total_h = rows * row_height
            created: list[Any] = []
            for r_i in range(rows + 1):
                y = oy - r_i * row_height
                created.append(space.AddLine(self.point((ox, y, oz)), self.point((ox + total_w, y, oz))))
            for c_i in range(cols + 1):
                x = ox + c_i * col_width
                created.append(space.AddLine(self.point((x, oy, oz)), self.point((x, oy - total_h, oz))))
            if data:
                for r_i, row in enumerate(data[:rows]):
                    for c_i, val in enumerate(row[:cols]):
                        txt = str(val)
                        if txt:
                            tx = ox + c_i * col_width + col_width * 0.08
                            ty = oy - (r_i + 0.72) * row_height
                            created.append(space.AddText(txt, self.point((tx, ty, oz)), th))
            return created, "lines_text"

        return self.fallback("table_mode", attempt)

    def add_leader(self, space: Any, pts: list[tuple[float, float, float]], text: str,
                   text_height: float = 2.5, text_width: float = 50.0, arrow_size: float | None = None) -> tuple[list[Any], str]:
        """Create a leader + annotation (AddLeader | polyline + arrowhead + MTEXT)."""
        asz = arrow_size or max(1.0, text_height * 0.8)

        def attempt() -> tuple[list[Any], str]:
            if self.profile.leader_mode == "add_leader":
                mt = space.AddMText(self.point(pts[-1]), float(text_width), text)
                mt.Height = float(text_height)
                try:
                    ldr = space.AddLeader(self.points(pts), mt, 2)  # 2 = line with arrow
                except Exception:
                    try:
                        mt.Delete()
                    except Exception:
                        pass
                    raise
                return [ldr, mt], "add_leader"
            created: list[Any] = []
            pl = space.AddLightWeightPolyline(self.points(pts))
            created.append(pl)
            # arrowhead at pts[0] pointing from pts[1] -> pts[0]
            dx, dy = pts[0][0] - pts[1][0], pts[0][1] - pts[1][1]
            ln = math.hypot(dx, dy) or 1.0
            ux, uy = dx / ln, dy / ln
            px, py = -uy, ux
            b1 = (pts[0][0] - ux * asz + px * asz * 0.3, pts[0][1] - uy * asz + py * asz * 0.3, 0.0)
            b2 = (pts[0][0] - ux * asz - px * asz * 0.3, pts[0][1] - uy * asz - py * asz * 0.3, 0.0)
            arrow = space.AddLightWeightPolyline(self.points([pts[0], b1, b2]))
            arrow.Closed = True
            created.append(arrow)
            mt = space.AddMText(self.point(pts[-1]), float(text_width), text)
            mt.Height = float(text_height)
            created.append(mt)
            return created, "lines_arrow"

        return self.fallback("leader_mode", attempt)

    def set_gradient(self, hatch: Any, color1: int, color2: int, angle_deg: float = 0.0,
                     gradient_name: str = "LINEAR") -> dict:
        """Apply a two-colour gradient to a Hatch, falling back to a SOLID fill in color1."""
        def attempt() -> dict:
            if self.profile.gradient_mode == "gradient_props":
                app = self._app()
                c1 = app.Library.CreateColor(int(color1))
                c2 = app.Library.CreateColor(int(color2))
                try:
                    c1.ColorMethod = VIC_COLOR_BY_ACI
                    c2.ColorMethod = VIC_COLOR_BY_ACI
                except Exception:
                    pass
                self.put_ref(hatch, "GradientColor1", c1)
                self.put_ref(hatch, "GradientColor2", c2)
                hatch.GradientAngle = self.angle_out(angle_deg)
                try:
                    hatch.GradientName = str(gradient_name).upper()
                except Exception:
                    pass
                return {"route": "gradient_props", "degraded": False, "color1": int(color1), "color2": int(color2)}
            hatch.SetPattern(VIC_HATCH_PREDEFINED, "SOLID")
            self.set_color(hatch, int(color1))
            return {"route": "solid_fallback", "degraded": True, "color1": int(color1), "color2": int(color2),
                    "note": "gradient properties unavailable; applied SOLID hatch in color1"}

        return self.fallback("gradient_mode", attempt)

    def hatch_inner_loop(self, doc: Any, hatch: Any, inner_objs: list[Any],
                         outer_objs: list[Any] | None = None, seed: tuple[float, float, float] | None = None) -> dict:
        """Add an island (inner loop) to a Hatch with automatic fallback."""
        def attempt() -> dict:
            mode = self.profile.inner_loop_mode
            if mode == "append_inner_loop":
                def try_arr() -> None:
                    hatch.AppendInnerLoop(self.object_array(inner_objs))

                self.fallback("object_array_mode", try_arr)
                return {"route": "append_inner_loop", "islands_applied": True}
            if mode == "apply_hatch_islands":
                all_objs = list(outer_objs or []) + list(inner_objs)
                ss = self.selection_set(doc, all_objs, "PCMCP_ISLAND")
                seeds = self.points([seed] if seed else [])
                try:
                    hatch.ApplyHatch(ss, seeds)
                finally:
                    try:
                        ss.Delete()
                    except Exception:
                        pass
                return {"route": "apply_hatch_islands", "islands_applied": True}
            return {"route": "outer_only", "islands_applied": False,
                    "note": "inner loop API unavailable; outer hatch kept without island"}

        return self.fallback("inner_loop_mode", attempt)

    def add_wipeout(self, doc: Any, space: Any, pts: list[tuple[float, float, float]],
                    allow_advanced: bool = False) -> tuple[list[Any], str]:
        """Create a wipeout mask: AddWipeout | _WIPEOUT command (advanced only) | SOLID mask + frame."""
        def attempt() -> tuple[list[Any], str]:
            mode = self.profile.wipeout_mode
            if mode == "add_wipeout":
                w = space.AddWipeout(self.points(pts))
                return [w], "add_wipeout"
            if mode == "command":
                if not allow_advanced:
                    raise RuntimeError("wipeout command route requires advanced mode")
                coords = " ".join(f"{p[0]},{p[1]}" for p in pts)
                before = int(space.Count)
                self.send_command(doc, f"_WIPEOUT {coords} \n")
                after = int(space.Count)
                if after <= before:
                    raise RuntimeError("_WIPEOUT command created no entity")
                return [space.Item(after - 1)], "command"
            # solid_mask fallback
            frame = space.AddLightWeightPolyline(self.points(pts))
            frame.Closed = True
            hatch = space.AddHatch(VIC_HATCH_PREDEFINED, "SOLID", True)
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            seed = (sum(xs) / len(xs), sum(ys) / len(ys), 0.0)
            self.hatch_boundary(doc, hatch, [frame], seed)
            try:
                self.set_color(hatch, 255)  # background-like white/mask ACI
            except Exception:
                pass
            return [hatch, frame], "solid_mask"

        return self.fallback("wipeout_mode", attempt)

    def add_xline(self, space: Any, p1: tuple[float, float, float], p2: tuple[float, float, float],
                  ray: bool = False) -> tuple[Any, str]:
        """Create an infinite construction line or ray, falling back to a long LINE."""
        def attempt() -> tuple[Any, str]:
            if self.profile.xline_mode == "add_infinite_line":
                if ray:
                    return space.AddRay(self.point(p1), self.point(p2)), "add_infinite_line"
                return space.AddInfiniteLine(self.point(p1), self.point(p2)), "add_infinite_line"
            dx, dy = p2[0] - p1[0], p2[1] - p1[1]
            ln = math.hypot(dx, dy) or 1.0
            ux, uy = dx / ln, dy / ln
            span = 1e6
            s = p1 if ray else (p1[0] - ux * span, p1[1] - uy * span, 0.0)
            e = (p1[0] + ux * span, p1[1] + uy * span, 0.0)
            return space.AddLine(self.point(s), self.point(e)), "long_line"

        return self.fallback("xline_mode", attempt)

    def set_xdata(self, ent: Any, app_name: str, items: list[tuple[int, Any]]) -> str:
        """Attach XData (app_name + (dxf_code, value) pairs) with variant_arrays | tuples fallback."""
        codes = [1001] + [int(c) for c, _ in items]
        vals = [str(app_name)] + [v for _, v in items]

        def attempt() -> str:
            if self.profile.xdata_mode == "variant_arrays":
                ent.SetXData(self.connector.int16_array(codes), self.connector.variant_array(vals))
                return "variant_arrays"
            ent.SetXData(tuple(codes), tuple(vals))
            return "tuples"

        return self.fallback("xdata_mode", attempt)

    def get_xdata(self, ent: Any, app_name: str = "") -> list[dict]:
        """Read XData back as a list of {code, value} dicts."""
        res = ent.GetXData(str(app_name))
        if res is None:
            return []
        if isinstance(res, tuple) and len(res) == 2:
            codes, vals = res
            if codes is None or vals is None:
                return []
            return [{"code": int(c), "value": v} for c, v in zip(codes, vals)]
        return []

    def copy_objects(self, doc: Any, objs: list[Any], target_space: Any) -> tuple[list[Any], str]:
        """Copy entities into ``target_space`` using Document.CopyObjects, falling back to shape recreation."""
        def attempt() -> tuple[list[Any], str]:
            if self.profile.copy_objects_mode == "copy_objects":
                def try_arr() -> list[Any]:
                    res = doc.CopyObjects(self.object_array(objs), target_space)
                    # IntelliCAD CopyObjects has ByRef IdPairs -> pywin32 returns (copied_tuple, id_pairs)
                    if isinstance(res, tuple) and len(res) == 2 and (res[1] is None or isinstance(res[0], tuple)):
                        res = res[0]
                    return [self.wrap_dispatch(x) for x in self.items(res)]

                out = self.fallback("object_array_mode", try_arr)
                if len(out) != len(objs):
                    raise RuntimeError(f"CopyObjects returned {len(out)} != {len(objs)}")
                return out, "copy_objects"
            created: list[Any] = []
            for e in objs:
                sh = self.shape(e)
                k = sh.get("kind")
                if k == "line":
                    ne = target_space.AddLine(self.point(tuple(sh["start"])), self.point(tuple(sh["end"])))
                elif k == "circle":
                    ne = target_space.AddCircle(self.point(tuple(sh["center"])), sh["radius"])
                elif k == "arc":
                    ne = target_space.AddArc(self.point(tuple(sh["center"])), sh["radius"],
                                             self.angle_out(math.degrees(sh["start_angle"])),
                                             self.angle_out(math.degrees(sh["end_angle"])))
                elif k == "polyline":
                    ne = target_space.AddLightWeightPolyline(self.points([tuple(v) for v in sh["vertices"]]))
                    if sh.get("closed"):
                        ne.Closed = True
                else:
                    try:
                        txt = str(e.TextString)
                        ins = self.read_point(e.InsertionPoint)
                        hgt = float(getattr(e, "Height", 2.5))
                        ne = target_space.AddText(txt, self.point(tuple(ins)), hgt)
                    except Exception:
                        raise CadError("unsupported", f"cannot recreate entity type {k} across spaces") from None
                try:
                    ne.Layer = str(e.Layer)
                except Exception:
                    pass
                col = self.get_color(e)
                if col is not None:
                    try:
                        self.set_color(ne, col)
                    except Exception:
                        pass
                created.append(ne)
            return created, "recreate"

        return self.fallback("copy_objects_mode", attempt)

    def capture_window(self, doc: Any) -> tuple[bytes, int, int, str]:
        """Capture PNG of ONLY the bound document's window (Document.HWND)."""
        try:
            hwnd = int(doc.HWND)
        except Exception:
            hwnd = 0
        if not hwnd:
            raise CadError("unsupported", "bound document does not expose a window HWND")

        def attempt() -> tuple[bytes, int, int, str]:
            mode = self.profile.screenshot_mode
            data, w, h = self.connector.capture_window(hwnd, mode)
            if not data or not data.startswith(b"\x89PNG"):
                raise RuntimeError("capture_window did not produce PNG bytes")
            return data, w, h, mode

        return self.fallback("screenshot_mode", attempt)

    def send_command(self, doc: Any, cmd: str) -> str:
        """Send a command string (advanced mode only; caller enforces advanced_mode)."""
        def attempt() -> str:
            if self.profile.command_mode == "send_command":
                doc.SendCommand(cmd)
                return "send_command"
            self._app().RunCommand(cmd)
            return "run_command"

        return self.fallback("command_mode", attempt)

    def lisp_eval(self, doc: Any, expr: str) -> tuple[Any, str]:
        """Evaluate a LISP expression and read back its result (advanced mode only)."""
        def attempt() -> tuple[Any, str]:
            if self.profile.lisp_result_mode == "get_lisp_variable":
                self.send_command(doc, f'(setq _pcmcp_res {expr})\n')
                val = doc.GetLispVariable("_pcmcp_res")
                return val, "get_lisp_variable"
            self.send_command(doc, f'(setvar "USERS1" (vl-princ-to-string {expr}))\n')
            val = doc.GetVariable("USERS1")
            return val, "users1"

        return self.fallback("lisp_result_mode", attempt)
