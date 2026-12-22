"""Viewport zoom, bound-window screenshots, interactive UI prompts, and opt-in advanced mode.

Safeguards preserved:
* ``view_screenshot`` / ``view_zoom_and_screenshot`` capture ONLY the bound drawing's
  window via ``Document.HWND`` (PrintWindow -> BitBlt fallback), encode PNG via stdlib
  zlib (no PIL) and write strictly inside the server's work folder.
* ``system_run_command`` and ``system_run_lisp`` are gated behind ``PROGECAD_MCP_ADVANCED=1``
  (off by default; refused with ``advanced_disabled`` otherwise). Italian command names
  are automatically mapped to international ``_NAME`` commands.
"""

from __future__ import annotations

import threading
import time
from typing import Any

from .common import Binding, num, positive, pt, text_value
from .errors import CadError
from .registry import tool

PNG_SUFFIX = {".png"}

# Italian -> international progeCAD/AutoCAD command mapping
ITALIAN_COMMANDS: dict[str, str] = {
    "LINEA": "_LINE",
    "CERCHIO": "_CIRCLE",
    "ARCO": "_ARC",
    "POLILINEA": "_PLINE",
    "PLINEA": "_PLINE",
    "RETTANGOLO": "_RECTANG",
    "TAGLIA": "_TRIM",
    "ESTENDI": "_EXTEND",
    "RACCORDO": "_FILLET",
    "CIMATURA": "_CHAMFER",
    "CONTORNO": "_BOUNDARY",
    "NUVOLAREV": "_REVCLOUD",
    "COPRI": "_WIPEOUT",
    "ANNULLA": "_U",
    "RIPRISTINA": "_REDO",
    "SPOSTA": "_MOVE",
    "COPIA": "_COPY",
    "RUOTA": "_ROTATE",
    "SCALA": "_SCALE",
    "SPECCHIO": "_MIRROR",
    "TRATTEGGIO": "_HATCH",
    "BLOCCO": "_BLOCK",
    "INSERISCI": "_INSERT",
    "ESPLODI": "_EXPLODE",
    "ELIMINA": "_ERASE",
    "PULISCI": "_PURGE",
    "VERIFICA": "_AUDIT",
    "ZOOM": "_ZOOM",
}


def translate_command_to_international(command: str) -> str:
    """Ensure the leading command token uses international underscore syntax (e.g. LINEA -> _LINE)."""
    s = command.strip()
    if not s:
        return s
    if s.startswith("("):  # AutoLISP expression
        return s
    parts = s.split(None, 1)
    head = parts[0]
    rest = (" " + parts[1]) if len(parts) > 1 else ""
    upper = head.upper().lstrip("_")
    if upper in ITALIAN_COMMANDS:
        return ITALIAN_COMMANDS[upper] + rest
    if not head.startswith("_") and head[0].isalpha():
        return "_" + head + rest
    return s


class ViewAndAdvancedOps:
    # ------------------------------------------------------------------ zoom
    @tool(category="view")
    def view_zoom_extents(self) -> dict:
        """Zoom the bound drawing to its full extents (Application.ZoomExtents)."""
        def run() -> dict:
            b = self._require_binding(write=False)
            try:
                b.doc.Activate()
            except Exception:
                pass
            self._app().ZoomExtents()
            return {"zoom": "extents", "document": b.name}

        return self.call(run, "ZoomExtents")

    @tool(category="view")
    def view_zoom_window(self, corner1: list[float], corner2: list[float]) -> dict:
        """Zoom the bound drawing to the rectangle defined by corner1 and corner2 (Application.ZoomWindow)."""
        c1, c2 = pt(corner1, "corner1"), pt(corner2, "corner2")
        if c1[:2] == c2[:2]:
            raise CadError("invalid_argument", "zoom window corners must differ")

        def run() -> dict:
            b = self._require_binding(write=False)
            try:
                b.doc.Activate()
            except Exception:
                pass
            self.ad.fallback("point_mode", lambda: self._app().ZoomWindow(self.ad.point(c1), self.ad.point(c2)))
            return {"zoom": "window", "corner1": list(c1), "corner2": list(c2), "document": b.name}

        return self.call(run, "ZoomWindow")

    # ------------------------------------------------------------------ bound-window screenshots
    @tool(category="view")
    def view_screenshot(self, name: str, overwrite: bool = False) -> dict:
        """Capture a PNG screenshot of ONLY the bound drawing's window (Document.HWND) inside the work folder."""
        target = self.paths.resolve_target(name, for_write=True, overwrite=overwrite, suffixes=PNG_SUFFIX)
        target.parent.mkdir(parents=True, exist_ok=True)

        def run() -> dict:
            b = self._require_binding(write=False)
            data, w, h, route = self.ad.capture_window(b.doc)
            target.write_bytes(data)
            self.paths.record_produced(target)
            return {"path": str(target), "bytes": len(data), "width": w, "height": h, "route": route, "document": b.name}

        return self.call(run, "view_screenshot")

    @tool(category="view")
    def view_zoom_and_screenshot(self, name: str, corner1: list[float] | None = None,
                                 corner2: list[float] | None = None, overwrite: bool = False) -> dict:
        """Zoom (extents, or window when corner1 & corner2 are given) and save a bound-window PNG inside the work folder."""
        if corner1 is not None and corner2 is not None:
            z = self.view_zoom_window(corner1, corner2)
        else:
            z = self.view_zoom_extents()
        shot = self.view_screenshot(name, overwrite=overwrite)
        return {**shot, "zoom": z["zoom"]}

    # ------------------------------------------------------------------ interactive UI helpers
    @tool(category="interactive")
    def system_prompt_message(self, message: str) -> dict:
        """Print a message to progeCAD's command prompt (Document.Utility.Prompt)."""
        text_value(message, "message")

        def run() -> dict:
            b = self._require_binding(write=False)
            b.doc.Utility.Prompt(message + "\n")
            return {"prompted": message}

        return self.call(run, "Utility.Prompt")

    @tool(category="interactive")
    def user_pick_point(self, prompt: str = "Pick a point:", timeout_s: float = 10.0) -> dict:
        """Ask the user to pick a point in progeCAD (Utility.GetPoint); cancels with ESC on timeout."""
        tout = positive(timeout_s, "timeout_s")

        def run() -> dict:
            b = self._require_binding(write=False)
            hwnd = int(getattr(b.doc, "HWND", 0) or 0)
            clsid = self.candidate.clsid if self.candidate else ""
            doc_name = b.name
            timed_out = threading.Event()
            done = threading.Event()

            def _cancel() -> None:
                timed_out.set()
                cancel_fn = getattr(self.connector, "cancel_document_prompt", None)
                if callable(cancel_fn):
                    cancel_fn(clsid, doc_name, hwnd)
                else:
                    self.connector.post_escape(hwnd)

            timer = threading.Timer(tout, _cancel)
            timer.daemon = True
            timer.start()
            try:
                raw = b.doc.Utility.GetPoint(None, prompt)
            except TimeoutError:
                _cancel()
                raise CadError("timeout", "user_pick_point timed out waiting for user click") from None
            except Exception as exc:
                if timed_out.is_set():
                    raise CadError("timeout", "user_pick_point timed out and was cancelled with ESC") from None
                raise exc
            finally:
                done.set()
                timer.cancel()
            if timed_out.is_set() or raw is None:
                raise CadError("timeout", "user_pick_point timed out and was cancelled with ESC")
            return {"point": self.ad.read_point(raw), "prompt": prompt}

        try:
            return self.call(run, "Utility.GetPoint", timeout=tout + 3.0)
        except CadError as exc:
            if exc.kind == "timeout":
                try:
                    hwnd = int(getattr(self.binding.doc, "HWND", 0) or 0) if self.binding else 0
                    self.connector.post_escape(hwnd)
                except Exception:
                    pass
            raise

    @tool(category="interactive")
    def user_select(self, prompt: str = "Select entities:", timeout_s: float = 15.0) -> dict:
        """Ask the user to select entities on screen (SelectionSet.SelectOnScreen); cancels with ESC on timeout."""
        tout = positive(timeout_s, "timeout_s")

        def run() -> dict:
            b = self._require_binding(write=False)
            hwnd = int(getattr(b.doc, "HWND", 0) or 0)
            clsid = self.candidate.clsid if self.candidate else ""
            doc_name = b.name
            ss = self.ad.selection_set(b.doc, [], "PCMCP_USERSEL")
            timed_out = threading.Event()
            done = threading.Event()

            def _cancel() -> None:
                timed_out.set()
                cancel_fn = getattr(self.connector, "cancel_document_prompt", None)
                if callable(cancel_fn):
                    cancel_fn(clsid, doc_name, hwnd)
                else:
                    self.connector.post_escape(hwnd)

            timer = threading.Timer(tout, _cancel)
            timer.daemon = True
            try:
                try:
                    b.doc.Utility.Prompt(prompt + "\n")
                except Exception:
                    pass
                timer.start()
                try:
                    ss.SelectOnScreen()
                except TimeoutError:
                    _cancel()
                    raise CadError("timeout", "user_select timed out waiting for user selection") from None
                except Exception as exc:
                    if timed_out.is_set():
                        raise CadError("timeout", "user_select timed out and was cancelled with ESC") from None
                    raise exc
                if timed_out.is_set():
                    raise CadError("timeout", "user_select timed out and was cancelled with ESC")
                ents = [self.entity_info(e) for e in self.ad.items(ss)]
                return {"count": len(ents), "entities": ents}
            finally:
                done.set()
                timer.cancel()
                try:
                    ss.Delete()
                except Exception:
                    pass

        try:
            return self.call(run, "SelectOnScreen", timeout=tout + 3.0)
        except CadError as exc:
            if exc.kind == "timeout":
                try:
                    hwnd = int(getattr(self.binding.doc, "HWND", 0) or 0) if self.binding else 0
                    self.connector.post_escape(hwnd)
                except Exception:
                    pass
            raise

    # ------------------------------------------------------------------ advanced mode (off by default)
    def _require_advanced(self, tool_name: str) -> None:
        if not self.settings.advanced_mode:
            raise CadError("advanced_disabled", f"{tool_name} requires PROGECAD_MCP_ADVANCED=1 (disabled by default).")

    def _wait_cmd_done(self, doc: Any, timeout_s: float) -> dict:
        deadline = time.monotonic() + timeout_s
        last_count = -1
        stable_ticks = 0
        while time.monotonic() < deadline:
            try:
                active = int(doc.GetVariable("CMDACTIVE"))
            except Exception:
                active = 0
            try:
                cnt = int(doc.ModelSpace.Count)
            except Exception:
                cnt = 0
            if active == 0:
                if cnt == last_count:
                    stable_ticks += 1
                    if stable_ticks >= 2:
                        return {"completed": True, "entity_count": cnt}
                else:
                    last_count = cnt
                    stable_ticks = 1
            time.sleep(0.01)
        hwnd = int(getattr(doc, "HWND", 0) or 0)
        self.connector.post_escape(hwnd)
        raise CadError("timeout", f"command did not finish within {timeout_s}s; sent ESC")

    @tool(advanced=True, category="advanced")
    def system_run_command(self, command: str, timeout_s: float = 15.0) -> dict:
        """[Advanced mode: PROGECAD_MCP_ADVANCED=1] Send a CAD command (Italian names auto-mapped to international _NAME) and wait for CMDACTIVE=0."""
        self._require_advanced("system_run_command")
        text_value(command, "command")
        tout = positive(timeout_s, "timeout_s")
        intl = translate_command_to_international(command)
        payload = intl if intl.endswith(("\n", "\r")) else (intl + "\n")

        def go(b: Binding) -> dict:
            route = self.ad.send_command(b.doc, payload)
            st = self._wait_cmd_done(b.doc, tout)
            return {"sent": intl, "original": command, "route": route, **st}

        return self._write(go, "system_run_command")

    @tool(advanced=True, category="advanced")
    def system_run_lisp(self, expression: str, timeout_s: float = 15.0) -> dict:
        """[Advanced mode: PROGECAD_MCP_ADVANCED=1] Evaluate an AutoLISP expression and return its result (GetLispVariable -> USERS1 fallback)."""
        self._require_advanced("system_run_lisp")
        text_value(expression, "expression")
        tout = positive(timeout_s, "timeout_s")

        def go(b: Binding) -> dict:
            val, route = self.ad.lisp_eval(b.doc, expression.strip())
            self._wait_cmd_done(b.doc, tout)
            return {"expression": expression.strip(), "value": val, "route": route}

        return self._write(go, "system_run_lisp")
