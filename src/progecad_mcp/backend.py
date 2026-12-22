"""progeCAD backend: discovery, guarded binding, and drawing operations.

Everything that touches COM runs on the STA worker (``StaExecutor``). Public
methods are synchronous and are called through :meth:`CoreBackend.call`,
which submits them to the worker with a timeout and converts COM errors into
:class:`CadError`.

Every unverified assumption about the ActiveX API (point objects, angle
unit, colour assignment, VARIANT arrays, hatch boundaries, PDF/Export) is
routed through ``self.ad`` (:class:`~progecad_mcp.adapter.IcadAdapter`); no
other code decides those details. Facts used directly here:

* ``Document.Close(SaveChanges=True, File="")`` saves by default, so every
  close passes ``SaveChanges=False`` explicitly;
* ``Document.SaveAs(file, FileVersions)`` with vicVersionR2018 = 12.

No command strings (``RunCommand``/``SendCommand``) are used, so the server
does not depend on progeCAD's Italian command names.
"""

from __future__ import annotations

import re
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from .adapter import AdapterProfile, IcadAdapter
from .common import Binding, color_index, handle, validate_layer_name
from .config import SHIPPED_PROFILE, Settings
from .connector import ComConnector, _LaunchWatcher
from .discovery import Candidate, DiscoveryReport, discover
from .errors import CO_E_CLASSSTRING, CO_E_SERVER_EXEC_FAILURE, MK_E_UNAVAILABLE, CadError, from_com_error
from .ops_arch import ArchOps
from .ops_blocks import BlockOps
from .ops_drawing import DrawingExtOps
from .ops_entities import EntityExtOps
from .ops_layout import LayoutOps
from .ops_mech import MechOps
from .ops_modify import ModifyOps
from .ops_pid import PidOps
from .ops_sheet import SheetOps
from .ops_view_adv import ViewAndAdvancedOps
from .ops_workflow import WorkflowOps
from .parsing import parse
from .probe import ProbeOps
from .paths import PathPolicy
from .sta import StaExecutor
from .transactions import TransactionOps

FILE_VERSIONS = {"2000": 7, "2004": 8, "2007": 9, "2010": 10, "2013": 11, "2018": 12}


def _initial_profile(settings: Settings) -> AdapterProfile:
    """This PC's own profile if there is one, else the shipped default, else the built-in defaults."""
    path = settings.adapter_profile_path
    if settings.use_shipped_profile and not path.exists():
        path = SHIPPED_PROFILE
    return AdapterProfile.load(path)


class CoreBackend:
    def __init__(self, settings: Settings, connector: Any | None = None, registry: Any | None = None,
                 executor: StaExecutor | None = None) -> None:
        self.settings = settings
        self.connector = connector or ComConnector()
        self.registry = registry
        self.executor = executor or StaExecutor(com_init=connector is None)
        self.paths = PathPolicy(settings.drawings_dir)
        self.app: Any = None
        self.app_generation = -1
        self.app_info: dict = {}
        self.launched_by_us = False
        self.candidate: Candidate | None = None
        self.binding: Binding | None = None
        self.owned: dict[str, Binding] = {}
        self._last_saved_binding: tuple[str, bool] | None = None  # (full_path, writable) for rebind after restart
        self._last_owned_name: tuple[str, bool] | None = None  # (doc_name, writable) for rebind after STA reset
        self._discovery: DiscoveryReport | None = None
        self.ad = IcadAdapter(self.connector, lambda: self._app(), _initial_profile(settings))
        self.tx: dict | None = None

    def _reset_dead_connection(self) -> None:
        if self.binding is not None:
            if self.binding.full_name and self.paths.inside(Path(self.binding.full_name)):
                self._last_saved_binding = (self.binding.full_name, self.binding.writable)
            elif self.binding.origin != "inspected" and self.binding.name:
                self._last_owned_name = (self.binding.name, self.binding.writable)
        self.app = None
        self.binding = None
        self.owned.clear()
        self.tx = None

    # ------------------------------------------------------------------ plumbing
    def call(self, fn: Callable[[], Any], action: str, timeout: float | None = None) -> Any:
        def job() -> Any:
            if self.app is not None and self.app_generation != self.executor.generation:
                # the worker was reset after a timeout: old proxies belong to a dead apartment
                self._reset_dead_connection()
            if self.settings.call_delay_ms > 0:
                time.sleep(self.settings.call_delay_ms / 1000.0)
            try:
                return fn()
            except CadError as exc:
                if exc.kind == "document_gone" and exc.details.get("progecad_disconnected"):
                    self._reset_dead_connection()
                raise
            except Exception as exc:  # COM errors, AttributeError for missing members
                err = from_com_error(exc, action)
                if err.kind == "document_gone":
                    self._reset_dead_connection()
                raise err from None

        return self.executor.run(job, timeout or self.settings.call_timeout_s)

    def discovery(self, refresh: bool = False) -> DiscoveryReport:
        if self._discovery is None or refresh:
            self._discovery = discover(self.registry)
        return self._discovery

    def _select_candidate(self) -> Candidate:
        report = self.discovery()
        if self.settings.progid:
            for c in report.candidates:
                if c.progid.lower() == self.settings.progid.lower():
                    if not c.is_progecad:
                        raise CadError("target_mismatch", f"PROGECAD_MCP_PROGID={c.progid}: {c.reason}")
                    return c
            raise CadError("cad_not_installed", f"PROGECAD_MCP_PROGID={self.settings.progid} is not registered")
        best = report.best()
        if best is None:
            raise CadError("cad_not_installed", details_candidates=[c.reason for c in report.candidates] or None)
        return best

    def _verify_identity(self, app: Any) -> dict:
        info: dict[str, Any] = {}
        for attr in ("Name", "FullName", "Version", "ProcessID", "LocaleID", "Path"):
            try:
                info[attr.lower()] = getattr(app, attr)
            except Exception:
                info[attr.lower()] = None
        full = str(info.get("fullname") or "")
        name = str(info.get("name") or "")
        exe = Path(full).name.lower() if full else ""
        ok = exe == "pcad.exe" or (not exe and ("progecad" in name.lower()))
        if exe in {"acad.exe", "accoreconsole.exe"} or "autocad" in name.lower():
            ok = False
        if not ok:
            raise CadError("target_mismatch", details_name=name, details_fullname=full)
        return info

    def _app(self, launch: bool = False) -> Any:
        """Return a verified progeCAD Application proxy (STA thread only)."""
        if self.app is not None:
            try:
                _ = self.app.Documents.Count  # liveness probe
                old_pid = self.app_info.get("processid")
                cur_pid = getattr(self.app, "ProcessID", old_pid)
                if old_pid and cur_pid and cur_pid != old_pid:
                    raise RuntimeError(f"progeCAD restarted (PID {old_pid} -> {cur_pid})")
                return self.app
            except Exception:
                self._reset_dead_connection()
        if not self.connector.available():
            raise CadError("unsupported_platform")
        cand = self._select_candidate()
        self.candidate = cand
        app = None
        try:
            app = self.connector.get_active(cand.clsid)
        except Exception as exc:
            args = getattr(exc, "args", ())
            hr = args[0] if args and isinstance(args[0], int) else None
            if hr != MK_E_UNAVAILABLE:
                raise from_com_error(exc, "GetActiveObject") from None
        if app is None:
            if not launch:
                raise CadError("cad_not_running", progid=cand.progid)
            if not self.settings.allow_launch:
                raise CadError("launch_disabled")
            before = self.connector.pcad_pids()
            watcher = _LaunchWatcher(self.connector, before)
            watcher.start()
            try:
                app = self.connector.launch(cand.clsid)
            except Exception as exc:
                watcher.stop()
                args = getattr(exc, "args", ())
                hr = args[0] if args and isinstance(args[0], int) else None
                if hr == CO_E_CLASSSTRING:
                    raise CadError("cad_not_installed") from None
                err = from_com_error(exc, "launch progeCAD")
                stuck = sorted(self.connector.pcad_pids() - before)
                for pid in stuck:
                    watcher.sample(pid)
                killed = [pid for pid in stuck if self.connector.terminate(pid)]
                text = "; ".join(watcher.texts)
                if stuck or watcher.seen or hr == CO_E_SERVER_EXEC_FAILURE:
                    raise CadError(
                        "cad_not_running",
                        "progeCAD was started but never accepted automation"
                        + (f" - it showed: \"{text}\"" if text else "")
                        + ". Typical cause: a licence / USB-key dialog (e.g. 'Per favore inserisci la chiave USB')."
                        + (" The stuck process this server started was terminated." if killed else ""),
                        hresult=err.details.get("hresult"), dialog_text=text or None,
                        started_pids=sorted(watcher.seen), terminated_pids=killed,
                    ) from None
                raise err from None
            finally:
                watcher.stop()
            self.launched_by_us = True
            deadline = time.monotonic() + self.settings.launch_timeout_s
            while True:  # wait for the instance to accept calls
                try:
                    _ = app.Documents.Count
                    break
                except Exception:
                    if time.monotonic() > deadline:
                        raise CadError("timeout", "progeCAD started but never accepted calls (licence dialog?)") from None
                    time.sleep(0.5)
            if self.settings.launch_visible:
                try:
                    app.Visible = True
                except Exception:
                    pass
        self.app_info = self._verify_identity(app)
        self.app = app
        self.app_generation = self.executor.generation
        return app

    # ------------------------------------------------------------------ documents
    def _documents(self) -> list[Any]:
        docs = self._app().Documents
        out: list[Any] = []
        try:
            for d in docs:
                out.append(d)
            return out
        except TypeError:
            pass
        n = int(docs.Count)
        for i in range(n):
            out.append(docs.Item(i))
        return out

    @staticmethod
    def _doc_names(doc: Any) -> tuple[str, str]:
        try:
            name = str(doc.Name)
        except Exception:
            name = ""
        try:
            full = str(doc.FullName or "")
        except Exception:
            full = ""
        return name, full

    def _open_doc_safely(self, app: Any, full_path: str, read_only: bool) -> Any:
        """Open a DWG while auto-dismissing progeCAD's unresolved-image/xref modal prompts."""
        import threading

        pid = int(getattr(app, "ProcessID", 0) or 0)
        dismiss_fn = getattr(self.connector, "dismiss_open_dialogs", None)
        stop = threading.Event()
        watcher = None
        if pid and callable(dismiss_fn):
            def _watch() -> None:
                # Wait briefly so any modal dialog finishes WM_INITDIALOG before clicking
                if stop.wait(0.8):
                    return
                while not stop.is_set():
                    if dismiss_fn(pid):
                        stop.wait(0.8)
                    else:
                        stop.wait(0.4)

            watcher = threading.Thread(target=_watch, name="progecad-open-dlg", daemon=True)
            watcher.start()
        try:
            return app.Documents.Open(full_path, bool(read_only))
        except Exception:
            # progeCAD occasionally returns RPC_E_SERVERFAULT after an unresolved-image
            # dialog is dismissed even though it finished opening the document.
            try:
                time.sleep(0.4)
                target = Path(full_path).resolve()
                for d in self._documents():
                    _, fn = self._doc_names(d)
                    if fn and Path(fn).resolve() == target:
                        return d
            except Exception:
                pass
            raise
        finally:
            stop.set()
            if watcher is not None:
                watcher.join(timeout=1.0)

    def _require_binding(self, write: bool) -> Binding:
        b = self.binding
        if b is None and self._last_saved_binding is not None:
            # Auto-rebind to our last saved work-folder drawing if progeCAD restarted cleanly
            saved_path, was_writable = self._last_saved_binding
            p = Path(saved_path)
            if p.exists() and self.paths.inside(p):
                try:
                    app = self._app(launch=False)
                    # Check if already open in the new instance; otherwise open it
                    doc = None
                    for d in self._documents():
                        _, fn = self._doc_names(d)
                        if fn and Path(fn).resolve() == p.resolve():
                            doc = d
                            break
                    if doc is None:
                        doc = self._open_doc_safely(app, str(p), not was_writable)
                    b = self._bind(doc, "reopened", writable=was_writable)
                    self._last_saved_binding = None
                    self._last_owned_name = None
                except Exception:
                    b = None
        if b is None and self._last_owned_name is not None:
            # Auto-rebind to our still-open unsaved drawing if only the STA worker reset
            owned_name, was_writable = self._last_owned_name
            try:
                self._app(launch=False)
                for d in self._documents():
                    nm, fn = self._doc_names(d)
                    if nm == owned_name and not fn:
                        b = self._bind(d, "created", writable=was_writable)
                        self._last_owned_name = None
                        break
            except Exception:
                b = None
        if b is None:
            raise CadError("no_bound_document")
        self._app()
        still_open = False
        for d in self._documents():
            if self.connector.same_object(d, b.doc):
                still_open = True
                break
        if not still_open:
            self.owned.pop(b.doc_id, None)
            self.binding = None
            raise CadError("document_gone", document_id=b.doc_id, name=b.name)
        if write:
            if not b.writable:
                raise CadError("document_not_writable", name=b.name)
            try:
                if bool(b.doc.ReadOnly):
                    raise CadError("document_not_writable", "The drawing was opened read-only in progeCAD.")
            except CadError:
                raise
            except Exception:
                pass
        return b

    def _bind(self, doc: Any, origin: str, writable: bool) -> Binding:
        name, full = self._doc_names(doc)
        b = Binding(doc=doc, doc_id=uuid.uuid4().hex[:12], name=name, full_name=full, origin=origin, writable=writable)
        self.binding = b
        # "owned" = opened/created by this server (closable by it); writability is
        # enforced separately via Binding.writable, so read-only opens are owned too.
        if origin != "inspected":
            self.owned[b.doc_id] = b
        return b


    # ------------------------------------------------------------------ entity plumbing
    def _space(self, b: Binding) -> Any:
        return b.doc.ModelSpace

    def _ensure_layer(self, b: Binding | None, name: str) -> Any:
        assert b is not None
        layers = b.doc.Layers
        try:
            lay = layers.Item(name)
        except Exception:
            lay = None
        if lay is not None:
            return lay
        lay = layers.Add(name)
        self._tx_note("layers_created", name)
        return lay

    def _apply_common(self, ent: Any, layer: str | None = None, color: int | None = None,
                      linetype: str | None = None, lineweight: int | None = None) -> None:
        if layer:
            layer = validate_layer_name(layer)
            self._ensure_layer(self.binding, layer)
            ent.Layer = layer
        if color is not None:
            self.ad.set_color(ent, color_index(color))
        if linetype:
            ent.Linetype = str(linetype)
        if lineweight is not None:
            ent.Lineweight = int(lineweight)

    def entity_info(self, ent: Any) -> dict:
        out: dict[str, Any] = {}
        for key, attr in (("handle", "Handle"), ("type", "EntityName"), ("layer", "Layer")):
            try:
                out[key] = str(getattr(ent, attr))
            except Exception:
                out[key] = None
        out["color"] = self.ad.get_color(ent)
        return out

    def _hidden(self) -> set[str]:
        return self._tx_hidden() if hasattr(self, "_tx_hidden") else set()

    def _model_entities(self, b: Binding) -> list[Any]:
        hidden = self._hidden()
        ents = self.ad.items(b.doc.ModelSpace)
        if not hidden:
            return ents
        return [e for e in ents if str(e.Handle).upper() not in hidden]

    def _by_handle(self, b: Binding, h: str) -> Any:
        h = handle(h)
        if h in self._hidden():
            raise CadError("not_found", f"no object with handle {h}")
        try:
            obj = b.doc.HandleToObject(h)
        except Exception:
            raise CadError("not_found", f"no object with handle {h}") from None
        if obj is None:
            raise CadError("not_found", f"no object with handle {h}")
        return obj

    def _write(self, fn: Callable[[Binding], Any], action: str) -> Any:
        def run() -> Any:
            b = self._require_binding(write=True)
            tx = getattr(self, "tx", None)
            if tx is not None and tx["document_id"] != b.doc_id:
                raise CadError("transaction_open", "A transaction is open on another drawing.", transaction=tx["id"])
            undo = False
            if tx is None:  # inside a transaction the whole transaction is one undo group
                try:
                    b.doc.StartUndoMark()
                    undo = True
                except Exception:
                    pass
            try:
                result = fn(b)
            finally:
                if undo:
                    try:
                        b.doc.EndUndoMark()
                    except Exception:
                        pass
            b.writes += 1
            return result

        return self.call(run, action)

    def _no_tx(self, what: str) -> None:
        tx = getattr(self, "tx", None)
        if tx is not None:
            raise CadError("transaction_open", f"{what} is not allowed while transaction {tx['id']} is open.")

    # transaction hooks (no-ops without an open transaction; see transactions.py)
    def _tx_note(self, key: str, value: Any) -> None:
        tx = getattr(self, "tx", None)
        if tx is not None:
            tx[key].append(value)

    def _tx_created(self, ent: Any) -> None:
        self._tx_note("created", str(ent.Handle).upper())

    def _tx_before_modify(self, ent: Any) -> None:
        tx = getattr(self, "tx", None)
        if tx is None:
            return
        h = str(ent.Handle).upper()
        if h in tx["created"] or h in tx["shadows"]:
            return
        shadow = ent.Copy()
        shadow.Visible = False
        tx["shadows"][h] = str(shadow.Handle).upper()

    def _delete(self, ent: Any) -> str:
        """Delete, or hide until commit inside a transaction. Returns the mode used."""
        tx = getattr(self, "tx", None)
        h = str(ent.Handle).upper()
        if tx is None:
            ent.Delete()
            return "deleted"
        if h in tx["created"]:
            tx["created"].remove(h)
            ent.Delete()
            return "deleted"
        ent.Visible = False
        tx["deleted"].append(h)
        return "hidden_until_commit"

    # ------------------------------------------------------------------ builders
    def _build(self, container: Any, kind: str, a: dict) -> Any:
        """Create one native entity in ``container`` (ModelSpace, PaperSpace or a Block)."""
        P = self.ad.point
        ang = self.ad.angle_out
        fb = self.ad.fallback
        if kind == "line":
            return fb("point_mode", lambda: container.AddLine(P(a["start"]), P(a["end"])))
        if kind == "circle":
            return fb("point_mode", lambda: container.AddCircle(P(a["center"]), a["radius"]))
        if kind == "arc":
            return fb("point_mode", lambda: container.AddArc(P(a["center"]), a["radius"], ang(a["start_angle_deg"]), ang(a["end_angle_deg"])))
        if kind in ("polyline", "rectangle"):
            pl = container.AddLightWeightPolyline(self.ad.points(a["points"]))
            if a["closed"]:
                pl.Closed = True
            return pl
        if kind == "point":
            return fb("point_mode", lambda: container.AddPointEntity(P(a["location"])))
        if kind == "text":
            t = fb("point_mode", lambda: container.AddText(a["text"], P(a["insertion"]), a["height"]))
            if a["rotation_deg"]:
                t.Rotation = ang(a["rotation_deg"])
            return t
        if kind == "mtext":
            t = fb("point_mode", lambda: container.AddMText(P(a["insertion"]), a["width"], a["text"]))
            if a["height"]:
                t.Height = a["height"]
            return t
        if kind == "dim_aligned":
            return fb("point_mode", lambda: container.AddDimAligned(P(a["p1"]), P(a["p2"]), P(a["text_location"])))
        if kind == "dim_linear":
            return fb("point_mode", lambda: container.AddDimRotated(P(a["p1"]), P(a["p2"]), P(a["dim_line_location"]), ang(a["rotation_deg"])))
        if kind == "dim_radial":
            return fb("point_mode", lambda: container.AddDimRadial(P(a["center"]), P(a["chord_point"]), a["leader_length"]))
        if kind == "dim_diametric":
            return fb("point_mode", lambda: container.AddDimDiametric(P(a["chord_point"]), P(a["far_chord_point"]), a["leader_length"]))
        if kind == "dim_angular":
            return fb("point_mode", lambda: container.AddDimAngular(P(a["vertex"]), P(a["first_point"]), P(a["second_point"]), P(a["text_location"])))
        if kind == "attribute":
            return fb("point_mode", lambda: container.AddAttributeDef(a["height"], a["mode"], a["prompt"], P(a["insertion"]), a["tag"], a["default"]))
        raise CadError("invalid_argument", f"unknown entity kind {kind!r}")

    def _extra(self, kind: str, ent: Any, a: dict) -> dict:
        if kind in ("text", "mtext"):
            try:
                return {"text": str(ent.TextString)}
            except Exception:
                return {"text": None}
        if kind.startswith("dim_"):
            try:
                return {"measurement": float(ent.Measurement)}
            except Exception:
                return {"measurement": None}
        if kind in ("polyline", "rectangle"):
            return {"vertices": len(a["points"]), "closed": a["closed"]}
        return {}

    def _create(self, kind: str, raw: dict, layer=None, color=None) -> dict:
        a = parse(kind, raw)
        if layer is not None:
            validate_layer_name(layer)
        if color is not None:
            color_index(color)

        def go(b: Binding) -> dict:
            ent = self._build(self._space(b), kind, a)
            self._tx_created(ent)
            self._apply_common(ent, layer, color)
            try:
                ent.Update()
            except Exception:
                pass
            info = self.entity_info(ent)
            info.update(self._extra(kind, ent, a))
            return info

        return self._write(go, f"create {kind}")

    # ================================================================== public ops
    def status(self, probe: bool = True) -> dict:
        report = self.discovery(refresh=True)
        out: dict[str, Any] = {
            "discovery": report.to_dict(),
            "settings": {
                "workdir": str(self.settings.workdir),
                "drawings_dir": str(self.settings.drawings_dir),
                "allow_launch": self.settings.allow_launch,
                "advanced_mode": self.settings.advanced_mode,
                "progid_override": self.settings.progid,
            },
            "adapter_profile": self.ad.profile.to_dict(),
            "running": None,
            "application": None,
            "documents": None,
            "bound": self.binding.describe() if self.binding else None,
            "transaction": self.tx_describe() if hasattr(self, "tx_describe") else None,
            "launched_by_us": self.launched_by_us,
            "autocad_fallback": False,
        }
        if not probe or report.best() is None:
            out["running"] = False if report.best() is None else None
            return out

        def run() -> dict:
            try:
                self._app(launch=False)
            except CadError as e:
                if e.kind == "cad_not_running":
                    return {"running": False}
                raise
            docs = []
            for d in self._documents():
                name, full = self._doc_names(d)
                owned = any(self.connector.same_object(d, b.doc) for b in self.owned.values())
                docs.append({"name": name, "owned_by_session": owned, "in_workdir": bool(full) and self.paths.inside(Path(full))})
            info = dict(self.app_info)
            info["message_filter"] = self.executor.filter_installed
            return {"running": True, "application": info, "documents": docs}

        out.update(self.call(run, "status"))
        if self.binding is not None and out.get("running"):
            out["bound"] = self.binding.describe()
        return out

    def launch(self) -> dict:
        def run() -> dict:
            self._app(launch=True)
            return {"application": self.app_info, "launched_by_us": self.launched_by_us}

        return self.call(run, "launch", timeout=self.settings.launch_timeout_s + 15)

    # -- adapter profile -------------------------------------------------------
    def adapter_get_profile(self) -> dict:
        from .adapter import ASSUMPTIONS

        return {"profile": self.ad.profile.to_dict(), "path": str(self.settings.adapter_profile_path),
                "file_exists": self.settings.adapter_profile_path.exists(), "assumptions": ASSUMPTIONS,
                "switches": list(self.ad.switches)}

    def adapter_set_profile(self, changes: dict, persist: bool = False, verified: bool = False) -> dict:
        if not isinstance(changes, dict) or not changes:
            raise CadError("invalid_argument", "changes must be a non-empty object")
        data = self.ad.profile.to_dict()
        data.update(changes)
        data["verified"] = bool(verified)
        data["source"] = changes.get("source") or ("live probe" if verified else "set by client")
        data.pop("source_", None)
        prof = AdapterProfile.from_dict(data)
        self.ad.profile = prof
        path = None
        if persist:
            path = self.settings.adapter_profile_path
            if self.settings.adapter_profile_override is None:
                try:
                    path.resolve().relative_to(Path(self.settings.workdir).resolve())
                except ValueError:
                    raise CadError("path_outside_workdir") from None
            path.parent.mkdir(parents=True, exist_ok=True)
            import json

            path.write_text(json.dumps(prof.to_dict(), indent=2), encoding="utf-8")
        return {"profile": prof.to_dict(), "persisted_to": str(path) if path else None}

    # -- drawings ------------------------------------------------------------
    def drawing_new(self) -> dict:
        self._no_tx("drawing_new")

        def run() -> dict:
            app = self._app()
            doc = app.Documents.Add()
            try:
                doc.Activate()
            except Exception:
                pass
            b = self._bind(doc, "created", writable=True)
            return {"bound": b.describe(), "units": self._units(doc)}

        return self.call(run, "Documents.Add")

    def _units(self, doc: Any) -> dict:
        out = {}
        for var in ("INSUNITS", "MEASUREMENT", "LUNITS", "DWGCODEPAGE", "ANGBASE", "ANGDIR", "AUNITS"):
            try:
                v = doc.GetVariable(var)
                out[var] = v if isinstance(v, (int, float, str)) else str(v)
            except Exception:
                out[var] = None
        return out

    def drawing_open(self, path: str, read_only: bool = False) -> dict:
        self._no_tx("drawing_open")
        target = self.paths.resolve_target(path, for_write=False)

        def run() -> dict:
            app = self._app()
            doc = self._open_doc_safely(app, str(target), read_only)
            try:
                doc.Activate()
            except Exception:
                pass
            b = self._bind(doc, "opened", writable=not read_only)
            return {"bound": b.describe(), "path": str(target)}

        return self.call(run, "Documents.Open")

    def drawing_inspect_active(self) -> dict:
        """Read-only look at whatever drawing the user has active. Never writable."""
        self._no_tx("drawing_inspect_active")

        def run() -> dict:
            app = self._app()
            if int(app.Documents.Count) == 0:
                raise CadError("no_bound_document", "progeCAD has no open drawing.")
            doc = app.ActiveDocument
            owned = next((b for b in self.owned.values() if self.connector.same_object(doc, b.doc)), None)
            if owned is not None:
                self.binding = owned
            else:
                self._bind(doc, "inspected", writable=False)
            return {"bound": self.binding.describe(), "summary": self._summary(self.binding)}

        return self.call(run, "inspect ActiveDocument")

    def drawing_bind(self, document_id: str) -> dict:
        self._no_tx("drawing_bind")

        def run() -> dict:
            b = self.owned.get(document_id)
            if b is None:
                raise CadError("not_found", f"No session-owned drawing with id {document_id}", owned=list(self.owned))
            self.binding = b
            self._require_binding(write=False)
            return {"bound": b.describe()}

        return self.call(run, "bind")

    def drawing_info(self) -> dict:
        def run() -> dict:
            b = self._require_binding(write=False)
            return {"bound": b.describe(), "summary": self._summary(b), "units": self._units(b.doc)}

        return self.call(run, "drawing_info")

    @staticmethod
    def _is_saved(doc: Any) -> bool | None:
        """Check whether *doc* has no unsaved changes.

        In progeCAD 2026, ``Document.Saved`` returns ``False`` even right after
        ``SaveAs`` / ``Save`` / ``Open``, whereas ``GetVariable("DBMOD") == 0``
        accurately reflects clean state. Falls back to ``doc.Saved`` when
        ``DBMOD`` is unavailable (e.g. offline mocks).
        """
        try:
            dbmod = doc.GetVariable("DBMOD")
            if dbmod is not None:
                return int(dbmod) == 0
        except Exception:
            pass
        try:
            return bool(doc.Saved)
        except Exception:
            return None

    def _summary(self, b: Binding) -> dict:
        doc = b.doc
        by_type: dict[str, int] = {}
        by_layer: dict[str, int] = {}
        ents = self._model_entities(b)
        for e in ents:
            t = str(e.EntityName)
            lay = str(e.Layer)
            by_type[t] = by_type.get(t, 0) + 1
            by_layer[lay] = by_layer.get(lay, 0) + 1
        layers = [str(l.Name) for l in self.ad.items(doc.Layers)]
        saved = self._is_saved(doc)
        return {"entity_count": len(ents), "by_type": by_type, "by_layer": by_layer, "layers": sorted(layers), "saved": saved}

    def drawing_save_as(self, name: str, dwg_version: str = "2018", overwrite: bool = False) -> dict:
        self._no_tx("drawing_save_as")
        if not str(name).lower().endswith(".dwg"):
            raise CadError("invalid_argument", "drawing_save_as writes .dwg only; use drawing_export_dxf for DXF.")
        if str(dwg_version) not in FILE_VERSIONS:
            raise CadError("invalid_argument", f"dwg_version must be one of {sorted(FILE_VERSIONS)}")
        target = self.paths.resolve_target(name, for_write=True, overwrite=overwrite)
        target.parent.mkdir(parents=True, exist_ok=True)

        def run() -> dict:
            b = self._require_binding(write=True)
            b.doc.SaveAs(str(target), FILE_VERSIONS[str(dwg_version)])
            self.paths.record_produced(target)
            b.name, b.full_name = self._doc_names(b.doc)
            if not target.exists():
                raise CadError("export_failed", "SaveAs returned but the file does not exist", path=str(target))
            return {"path": str(target), "bytes": target.stat().st_size, "bound": b.describe()}

        return self.call(run, "Document.SaveAs")

    def drawing_save(self) -> dict:
        self._no_tx("drawing_save")

        def run() -> dict:
            b = self._require_binding(write=True)
            full = Path(b.full_name) if b.full_name else None
            if full is None or not full.is_absolute() or not self.paths.inside(full) or not self.paths.produced_by_us(full):
                raise CadError("path_outside_workdir", "drawing_save only re-saves files this server produced in its work folder; use drawing_save_as.",
                               full_name=b.full_name)
            b.doc.Save()
            try:
                if self._is_saved(b.doc) is False:
                    b.doc.SaveAs(str(full), FILE_VERSIONS["2018"])
            except Exception:
                pass
            return {"path": str(full), "bytes": full.stat().st_size}

        return self.call(run, "Document.Save")

    def drawing_close(self, document_id: str | None = None) -> dict:
        """Close a session-owned drawing WITHOUT saving (Close defaults to saving!)."""
        self._no_tx("drawing_close")

        def run() -> dict:
            b = self.owned.get(document_id) if document_id else self.binding
            if b is None or b.doc_id not in self.owned:
                raise CadError("document_not_writable", "Only drawings created/opened by this server can be closed by it.",
                               name=b.name if b else None)
            name = b.name
            b.doc.Close(False)
            self.owned.pop(b.doc_id, None)
            if self.binding is b:
                self.binding = None
            return {"closed": name, "saved_changes": False}

        return self.call(run, "Document.Close")

    def drawing_reopen_verify(self) -> dict:
        """Save state, close (no save), reopen from disk and compare summaries."""
        self._no_tx("drawing_reopen_verify")

        def run() -> dict:
            b = self._require_binding(write=True)
            full = Path(b.full_name) if b.full_name else None
            if full is None or not self.paths.inside(full) or not full.exists():
                raise CadError("invalid_argument", "Save the drawing with drawing_save_as first.")
            if self._is_saved(b.doc) is False:
                raise CadError("invalid_argument", "The drawing has unsaved changes; save first so the reopen compares like with like.")
            before = self._summary(b)
            b.doc.Close(False)
            self.owned.pop(b.doc_id, None)
            self.binding = None
            doc = self._open_doc_safely(self._app(), str(full), False)
            nb = self._bind(doc, "reopened", writable=True)
            after = self._summary(nb)
            diffs = {}
            for key in ("entity_count", "by_type", "by_layer"):
                if before[key] != after[key]:
                    diffs[key] = {"before": before[key], "after": after[key]}
            missing_layers = sorted(set(before["layers"]) - set(after["layers"]))
            if missing_layers:
                diffs["missing_layers"] = missing_layers
            return {"path": str(full), "match": not diffs, "differences": diffs, "before": before, "after": after, "bound": nb.describe()}

        return self.call(run, "reopen verify")

    def drawing_purge(self) -> dict:
        self._no_tx("drawing_purge")

        def go(b: Binding) -> dict:
            before = len(self.ad.items(b.doc.Layers)), len(self.ad.items(b.doc.Blocks))
            b.doc.PurgeAll()
            after = len(self.ad.items(b.doc.Layers)), len(self.ad.items(b.doc.Blocks))
            return {"layers_removed": before[0] - after[0], "blocks_removed": before[1] - after[1]}

        return self._write(go, "PurgeAll")

    def system_get_variable(self, name: str) -> dict:
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$]{0,63}", name):
            raise CadError("invalid_argument", "variable name must be a system variable identifier")

        def run() -> dict:
            b = self._require_binding(write=False)
            v = b.doc.GetVariable(name.upper())
            return {"name": name.upper(), "value": v if isinstance(v, (int, float, str, bool)) or v is None else list(v) if isinstance(v, tuple) else str(v)}

        return self.call(run, "GetVariable")

    # -- layers ----------------------------------------------------------------
    def layer_list(self) -> dict:
        def run() -> dict:
            b = self._require_binding(write=False)
            out = []
            for lay in self.ad.items(b.doc.Layers):
                rec = {"name": str(lay.Name)}
                for key, attr in (("on", "LayerOn"), ("frozen", "Freeze"), ("locked", "Lock")):
                    try:
                        rec[key] = bool(getattr(lay, attr))
                    except Exception:
                        rec[key] = None
                rec["color"] = self.ad.get_color(lay)
                try:
                    rec["linetype"] = str(lay.Linetype)
                except Exception:
                    rec["linetype"] = None
                out.append(rec)
            try:
                active = str(b.doc.ActiveLayer.Name)
            except Exception:
                active = None
            return {"layers": out, "active": active}

        return self.call(run, "layer_list")

    def layer_create(self, name: str, color: int | None = None, make_current: bool = False, linetype: str | None = None) -> dict:
        name = validate_layer_name(name)
        ci = color_index(color) if color is not None else None

        def go(b: Binding) -> dict:
            lc = b.doc.Layers
            try:
                lay = lc.Item(name)
            except Exception:
                lay = None
            existed = lay is not None
            if not existed:
                lay = lc.Add(name)
                self._tx_note("layers_created", name)
            if ci is not None:
                self.ad.set_color(lay, ci)
            if linetype:
                lay.Linetype = str(linetype)
            if make_current:
                self.ad.put_ref(b.doc, "ActiveLayer", lay)
            return {"name": str(lay.Name), "existed": existed, "color": ci, "current": make_current}

        return self._write(go, "layer_create")

    def _layer(self, b: Binding, name: str) -> Any:
        try:
            lay = b.doc.Layers.Item(name)
        except Exception:
            lay = None
        if lay is None:
            raise CadError("not_found", f"layer {name!r} not found")
        return lay

    def layer_set_properties(self, name: str, on: bool | None = None, frozen: bool | None = None,
                             locked: bool | None = None, color: int | None = None, linetype: str | None = None) -> dict:
        name = validate_layer_name(name)
        ci = color_index(color) if color is not None else None

        def go(b: Binding) -> dict:
            lay = self._layer(b, name)
            if on is not None:
                lay.LayerOn = bool(on)
            if frozen is not None:
                lay.Freeze = bool(frozen)
            if locked is not None:
                lay.Lock = bool(locked)
            if ci is not None:
                self.ad.set_color(lay, ci)
            if linetype:
                lay.Linetype = str(linetype)
            return {"name": name, "on": on, "frozen": frozen, "locked": locked, "color": ci, "linetype": linetype}

        return self._write(go, "layer_set_properties")

    def layer_set_current(self, name: str) -> dict:
        name = validate_layer_name(name)

        def go(b: Binding) -> dict:
            lay = self._layer(b, name)
            self.ad.put_ref(b.doc, "ActiveLayer", lay)
            return {"current": str(b.doc.ActiveLayer.Name)}

        return self._write(go, "layer_set_current")

    def layer_rename(self, name: str, new_name: str) -> dict:
        name, new_name = validate_layer_name(name), validate_layer_name(new_name)
        if name == "0":
            raise CadError("invalid_argument", "layer 0 cannot be renamed")

        def go(b: Binding) -> dict:
            lay = self._layer(b, name)
            try:
                existing = b.doc.Layers.Item(new_name)
            except Exception:
                existing = None
            if existing is not None:
                raise CadError("invalid_argument", f"layer {new_name!r} already exists")
            lay.Name = new_name
            return {"renamed": name, "to": str(lay.Name)}

        return self._write(go, "layer_rename")

    def layer_delete(self, name: str) -> dict:
        name = validate_layer_name(name)
        if name in ("0", "Defpoints"):
            raise CadError("invalid_argument", f"layer {name} cannot be deleted")

        def go(b: Binding) -> dict:
            lay = self._layer(b, name)
            if str(b.doc.ActiveLayer.Name).lower() == name.lower():
                raise CadError("invalid_argument", "cannot delete the current layer")
            used = sum(1 for e in self.ad.items(b.doc.ModelSpace) if str(e.Layer).lower() == name.lower())
            if used:
                raise CadError("invalid_argument", f"layer {name!r} still holds {used} model-space entities")
            lay.Delete()
            return {"deleted": name}

        return self._write(go, "layer_delete")

    def linetype_list(self) -> dict:
        def run() -> dict:
            b = self._require_binding(write=False)
            return {"linetypes": [str(l.Name) for l in self.ad.items(b.doc.Linetypes)]}

        return self.call(run, "linetype_list")

    # -- entities (create) -------------------------------------------------------
    def create_line(self, start, end, layer=None, color=None) -> dict:
        return self._create("line", {"start": start, "end": end}, layer, color)

    def create_circle(self, center, radius, layer=None, color=None) -> dict:
        return self._create("circle", {"center": center, "radius": radius}, layer, color)

    def create_arc(self, center, radius, start_angle_deg, end_angle_deg, layer=None, color=None) -> dict:
        return self._create("arc", {"center": center, "radius": radius, "start_angle_deg": start_angle_deg,
                                    "end_angle_deg": end_angle_deg}, layer, color)

    def create_polyline(self, points, closed=False, layer=None, color=None) -> dict:
        return self._create("polyline", {"points": points, "closed": closed}, layer, color)

    def create_rectangle(self, corner1, corner2, layer=None, color=None) -> dict:
        return self._create("rectangle", {"corner1": corner1, "corner2": corner2}, layer, color)

    def create_point(self, location, layer=None, color=None) -> dict:
        return self._create("point", {"location": location}, layer, color)

    def create_text(self, text, insertion, height, rotation_deg=0.0, layer=None, color=None) -> dict:
        return self._create("text", {"text": text, "insertion": insertion, "height": height, "rotation_deg": rotation_deg}, layer, color)

    def create_mtext(self, text, insertion, width, height=None, layer=None, color=None) -> dict:
        return self._create("mtext", {"text": text, "insertion": insertion, "width": width, "height": height}, layer, color)

    def dim_aligned(self, p1, p2, text_location, layer=None, color=None) -> dict:
        return self._create("dim_aligned", {"p1": p1, "p2": p2, "text_location": text_location}, layer, color)

    def dim_linear(self, p1, p2, dim_line_location, rotation_deg=0.0, layer=None, color=None) -> dict:
        return self._create("dim_linear", {"p1": p1, "p2": p2, "dim_line_location": dim_line_location, "rotation_deg": rotation_deg}, layer, color)

    def dim_radial(self, center, chord_point, leader_length=0.0, layer=None, color=None) -> dict:
        return self._create("dim_radial", {"center": center, "chord_point": chord_point, "leader_length": leader_length}, layer, color)

    def dim_diametric(self, chord_point, far_chord_point, leader_length=0.0, layer=None, color=None) -> dict:
        return self._create("dim_diametric", {"chord_point": chord_point, "far_chord_point": far_chord_point, "leader_length": leader_length}, layer, color)

    def dim_angular(self, vertex, first_point, second_point, text_location, layer=None, color=None) -> dict:
        return self._create("dim_angular", {"vertex": vertex, "first_point": first_point, "second_point": second_point,
                                            "text_location": text_location}, layer, color)

    # -- batch -------------------------------------------------------------------
    BATCH_OPS = {
        "line": ("create_line", ("start", "end")),
        "circle": ("create_circle", ("center", "radius")),
        "arc": ("create_arc", ("center", "radius", "start_angle_deg", "end_angle_deg")),
        "polyline": ("create_polyline", ("points",)),
        "rectangle": ("create_rectangle", ("corner1", "corner2")),
        "point": ("create_point", ("location",)),
        "text": ("create_text", ("text", "insertion", "height")),
        "mtext": ("create_mtext", ("text", "insertion", "width")),
        "dim_aligned": ("dim_aligned", ("p1", "p2", "text_location")),
        "dim_linear": ("dim_linear", ("p1", "p2", "dim_line_location")),
        "dim_radial": ("dim_radial", ("center", "chord_point")),
        "dim_diametric": ("dim_diametric", ("chord_point", "far_chord_point")),
        "dim_angular": ("dim_angular", ("vertex", "first_point", "second_point", "text_location")),
        "layer": ("layer_create", ("name",)),
        "hatch": ("hatch_create", ()),
        "block_insert": ("block_insert", ("name", "insertion")),
        "move": ("entity_move", ("handles", "from_point", "to_point")),
        "copy": ("entity_copy", ("handles", "from_point", "to_point")),
        "rotate": ("entity_rotate", ("handles", "base_point", "angle_deg")),
        "offset": ("entity_offset", ("handle", "distance")),
        "delete": ("entity_delete_many", ("handles",)),
    }

    def batch(self, operations: list[dict], stop_on_error: bool = True, dry_run: bool = False) -> dict:
        """Validate every operation's shape first, then run them in order.

        Each operation is its own guarded write (own undo group, or part of an
        open transaction), so a failure part-way leaves the earlier operations
        in place and reports exactly which ones ran. Wrap the batch in
        transaction_begin / transaction_rollback for all-or-nothing.
        """
        if not isinstance(operations, list) or not operations:
            raise CadError("invalid_argument", "operations must be a non-empty list")
        if len(operations) > 500:
            raise CadError("invalid_argument", "at most 500 operations per batch")
        plan = []
        for i, op in enumerate(operations):
            if not isinstance(op, dict) or op.get("op") not in self.BATCH_OPS:
                raise CadError("invalid_argument", f"operations[{i}].op must be one of {sorted(self.BATCH_OPS)}")
            meth, required = self.BATCH_OPS[op["op"]]
            missing = [r for r in required if r not in op]
            if missing:
                raise CadError("invalid_argument", f"operations[{i}] ({op['op']}) is missing {missing}")
            fn = getattr(self, meth)
            import inspect

            params = inspect.signature(fn).parameters
            kwargs = {}
            for k, v in op.items():
                if k == "op":
                    continue
                kwargs[k + "_" if k not in params and k + "_" in params else k] = v
            try:
                inspect.signature(fn).bind(**kwargs)
            except TypeError as exc:
                raise CadError("invalid_argument", f"operations[{i}] ({op['op']}): {exc}") from None
            plan.append((i, op["op"], fn, kwargs))
        if dry_run:
            return {"requested": len(operations), "executed": 0, "dry_run": True, "valid": True}
        results = []
        failed = 0
        for i, name, fn, kwargs in plan:
            try:
                res = fn(**kwargs)
                results.append({"index": i, "op": name, "ok": True, "result": res})
            except CadError as exc:
                failed += 1
                results.append({"index": i, "op": name, "ok": False, "error": exc.to_dict()["error"]})
                if stop_on_error or exc.kind in {"document_gone", "no_bound_document", "cad_not_running", "timeout"}:
                    break
        return {"requested": len(operations), "executed": len(results), "succeeded": len(results) - failed,
                "failed": failed, "results": results}

    def quit_launched(self) -> dict:
        self._no_tx("system_quit_launched")

        def run() -> dict:
            if not self.launched_by_us or self.app is None:
                # Not an error: the seat belongs to the user, so we simply leave it running.
                return {"quit": False, "reason": "progeCAD was not launched by this server; leaving it running."}
            for b in list(self.owned.values()):
                try:
                    b.doc.Close(False)
                except Exception:
                    pass
            self.owned.clear()
            self.binding = None
            remaining = int(self.app.Documents.Count)
            if remaining:
                raise CadError("invalid_argument", f"{remaining} drawing(s) not owned by this server are open; not quitting.")
            self.app.Quit()
            self.app = None
            self.launched_by_us = False
            return {"quit": True}

        return self.call(run, "Application.Quit")


class ProgeCadBackend(
    ProbeOps,
    TransactionOps,
    WorkflowOps,
    ArchOps,
    SheetOps,
    MechOps,
    PidOps,
    ViewAndAdvancedOps,
    DrawingExtOps,
    EntityExtOps,
    ModifyOps,
    BlockOps,
    LayoutOps,
    CoreBackend,
):
    """The complete backend: core + modify + entities + drawing + view/advanced + workflow + arch + sheet + mech + pid."""
