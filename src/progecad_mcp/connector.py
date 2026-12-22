"""Raw COM primitives (late binding only) and the launch watcher.

Everything here is a thin wrapper over pywin32; policy about *how* progeCAD
wants its arguments lives in adapter.py.
"""

from __future__ import annotations

import struct
import sys
import threading
import zlib
from typing import Any

from . import procs


def encode_png_rgb(width: int, height: int, rgb_rows: list[bytes]) -> bytes:
    """Encode an RGB image as a standard PNG using only stdlib zlib/struct (no PIL)."""
    def chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    raw = b"".join(b"\x00" + row for row in rgb_rows)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b"")

# --------------------------------------------------------------------------
# COM connector (real) - swapped for a fake in the offline tests
# --------------------------------------------------------------------------
class ComConnector:
    """Creates late-bound (dynamic) dispatch wrappers only.

    ``win32com.client.dynamic`` never generates makepy wrappers, so nothing is
    written into the gen_py cache (a global, per-user location).
    """

    def available(self) -> bool:
        if sys.platform != "win32":
            return False
        try:
            import pythoncom  # noqa: F401
            import win32com.client.dynamic  # noqa: F401
        except ImportError:
            return False
        return True

    def get_active(self, clsid: str) -> Any:
        import pythoncom
        from win32com.client import dynamic

        unk = pythoncom.GetActiveObject(clsid)
        disp = unk.QueryInterface(pythoncom.IID_IDispatch)
        return dynamic.Dispatch(disp)

    def launch(self, clsid: str) -> Any:
        import pythoncom
        from win32com.client import dynamic

        disp = pythoncom.CoCreateInstance(clsid, None, pythoncom.CLSCTX_LOCAL_SERVER, pythoncom.IID_IDispatch)
        return dynamic.Dispatch(disp)

    def put_ref(self, obj: Any, name: str, value: Any) -> None:
        """Assign an object-valued property, falling back to PROPERTYPUTREF."""
        try:
            setattr(obj, name, value)
            return
        except Exception:
            import pythoncom

            dispid = obj._oleobj_.GetIDsOfNames(name)
            obj._oleobj_.Invoke(dispid, 0, pythoncom.DISPATCH_PROPERTYPUTREF, 0, value)

    def pcad_pids(self) -> set[int]:
        return procs.pcad_pids()

    def dialog_texts(self, pid: int) -> list[str]:
        return procs.dialog_texts(pid)

    def terminate(self, pid: int) -> bool:
        return procs.terminate(pid)

    def double_array(self, values: list[float]) -> Any:
        import pythoncom
        from win32com.client import VARIANT

        return VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, [float(v) for v in values])

    def object_array(self, objs: list[Any], mode: str) -> Any:
        import pythoncom
        from win32com.client import VARIANT

        if mode == "tuple":
            return tuple(objs)
        vt = pythoncom.VT_DISPATCH if mode == "variant_dispatch" else pythoncom.VT_VARIANT
        return VARIANT(pythoncom.VT_ARRAY | vt, list(objs))

    def string_array(self, values: list[str]) -> Any:
        import pythoncom
        from win32com.client import VARIANT

        return VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_BSTR, [str(v) for v in values])

    def int16_array(self, values: list[int]) -> Any:
        import pythoncom
        from win32com.client import VARIANT

        return VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_I2, [int(v) for v in values])

    def variant_array(self, values: list[Any]) -> Any:
        import pythoncom
        from win32com.client import VARIANT

        return VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_VARIANT, list(values))

    def post_escape(self, hwnd: int) -> bool:
        """Post an Escape key press to the given window handle and its root window (no focus steal)."""
        if sys.platform != "win32" or not hwnd:
            return False
        try:
            import ctypes

            WM_KEYDOWN, WM_KEYUP, WM_CHAR, VK_ESCAPE = 0x0100, 0x0101, 0x0102, 0x1B
            GA_ROOT = 2
            user32 = ctypes.windll.user32
            targets = [int(hwnd)]
            root = user32.GetAncestor(int(hwnd), GA_ROOT)
            if root and int(root) not in targets:
                targets.append(int(root))
            for h in targets:
                user32.PostMessageW(h, WM_KEYDOWN, VK_ESCAPE, 0)
                user32.PostMessageW(h, WM_CHAR, VK_ESCAPE, 0)
                user32.PostMessageW(h, WM_KEYUP, VK_ESCAPE, 0)
            return True
        except Exception:
            return False

    def cancel_document_prompt(self, clsid: str, doc_name: str, hwnd: int = 0) -> bool:
        """Cancel an active interactive prompt (GetPoint / SelectOnScreen) on *doc_name*.

        In progeCAD 2026, Win32 PostMessage(VK_ESCAPE) alone does not cancel an active
        COM Utility.GetPoint / SelectionSet.SelectOnScreen modal prompt; calling
        ``doc.SendCommand("^C\\n")`` from a short-lived COM helper connection cancels it
        cleanly without stealing window focus.
        """
        ok = False
        if sys.platform == "win32" and clsid and doc_name:
            try:
                import pythoncom
                from win32com.client import dynamic

                pythoncom.CoInitialize()
                try:
                    unk = pythoncom.GetActiveObject(clsid)
                    app2 = dynamic.Dispatch(unk.QueryInterface(pythoncom.IID_IDispatch))
                    for i in range(int(app2.Documents.Count)):
                        d2 = app2.Documents.Item(i)
                        if str(getattr(d2, "Name", "")) == doc_name:
                            d2.SendCommand("^C\n")
                            ok = True
                            break
                finally:
                    pythoncom.CoUninitialize()
            except Exception:
                pass
        if not ok and hwnd:
            ok = self.post_escape(hwnd)
        return ok

    def dismiss_plot_done_dialog(self, pid: int) -> bool:
        """Click 'No' on progeCAD's 'File generato' / 'File generated' post-plot prompt (scoped to pid only)."""
        if sys.platform != "win32" or not pid:
            return False
        try:
            import ctypes

            user32 = ctypes.windll.user32
            WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
            BM_CLICK = 0x00F5
            clicked = [False]

            def cb(hwnd, _):
                p = ctypes.c_ulong()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
                if p.value == int(pid) and user32.IsWindowVisible(hwnd):
                    cls = ctypes.create_unicode_buffer(128)
                    txt = ctypes.create_unicode_buffer(256)
                    user32.GetClassNameW(hwnd, cls, 128)
                    user32.GetWindowTextW(hwnd, txt, 256)
                    if cls.value == "#32770" and txt.value.strip().lower() in ("file generato", "file generated"):
                        def child_cb(ch, _2):
                            ct = ctypes.create_unicode_buffer(128)
                            user32.GetWindowTextW(ch, ct, 128)
                            if ct.value.replace("&", "").strip().lower() in ("no", "annulla", "cancel"):
                                user32.PostMessageW(ch, BM_CLICK, 0, 0)
                                clicked[0] = True
                            return True

                        user32.EnumChildWindows(hwnd, WNDENUMPROC(child_cb), 0)
                return True

            user32.EnumWindows(WNDENUMPROC(cb), 0)
            return clicked[0]
        except Exception:
            return False

    def dismiss_open_dialogs(self, pid: int) -> bool:
        """Click 'Ignora...' / 'Ignore...' on progeCAD unresolved-image or xref dialogs during Open (scoped to pid)."""
        if sys.platform != "win32" or not pid:
            return False
        try:
            import ctypes

            user32 = ctypes.windll.user32
            WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
            BM_CLICK = 0x00F5
            clicked = [False]

            def cb(hwnd, _):
                p = ctypes.c_ulong()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
                if p.value == int(pid) and user32.IsWindowVisible(hwnd):
                    cls = ctypes.create_unicode_buffer(128)
                    txt = ctypes.create_unicode_buffer(256)
                    user32.GetClassNameW(hwnd, cls, 128)
                    user32.GetWindowTextW(hwnd, txt, 256)
                    tl = txt.value.strip().lower()
                    if cls.value == "#32770" and (
                        "immagini" in tl or "image" in tl or "riferimenti" in tl or "reference" in tl or "xref" in tl
                    ):
                        def child_cb(ch, _2):
                            ct = ctypes.create_unicode_buffer(256)
                            user32.GetWindowTextW(ch, ct, 256)
                            cl = ct.value.replace("&", "").strip().lower()
                            if "ignora" in cl or "ignore" in cl or cl in ("ok", "continua", "continue"):
                                user32.PostMessageW(ch, BM_CLICK, 0, 0)
                                clicked[0] = True
                                return False
                            return True

                        user32.EnumChildWindows(hwnd, WNDENUMPROC(child_cb), 0)
                        if clicked[0]:
                            return False
                return True

            user32.EnumWindows(WNDENUMPROC(cb), 0)
            return clicked[0]
        except Exception:
            return False

    def capture_window(self, hwnd: int, mode: str = "print_window") -> tuple[bytes, int, int]:
        """Capture ONLY the bound drawing's window (by HWND) and return (png_bytes, width, height)."""
        if sys.platform != "win32" or not hwnd:
            raise RuntimeError("capture_window requires Windows and a valid window HWND")
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        target_hwnd = int(hwnd)
        rect = wintypes.RECT()
        if not user32.GetClientRect(target_hwnd, ctypes.byref(rect)):
            if not user32.GetWindowRect(target_hwnd, ctypes.byref(rect)):
                raise RuntimeError(f"cannot read rectangle of HWND {hwnd}")
        w = max(0, rect.right - rect.left)
        h = max(0, rect.bottom - rect.top)
        if w < 64 or h < 64:
            # When the MDI child/main frame is minimized, doc.HWND may have tiny client dims;
            # fall back to the largest visible drawing child window inside the same progeCAD root.
            WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
            best = [0, 0, 0, target_hwnd]

            def _scan(ch, _):
                cr = wintypes.RECT()
                if user32.IsWindowVisible(ch) and user32.GetClientRect(ch, ctypes.byref(cr)):
                    cw, chh = cr.right - cr.left, cr.bottom - cr.top
                    if cw * chh > best[0] and cw >= 64 and chh >= 64:
                        cls = ctypes.create_unicode_buffer(128)
                        user32.GetClassNameW(ch, cls, 128)
                        if any(k in cls.value.lower() for k in ("tabwnd", "view", "icad", "mdi", "opengl")):
                            best[:] = [cw * chh, cw, chh, int(ch)]
                return True

            user32.EnumChildWindows(target_hwnd, WNDENUMPROC(_scan), 0)
            if best[0] == 0:
                root = user32.GetAncestor(target_hwnd, 2)  # GA_ROOT
                if root:
                    user32.EnumChildWindows(int(root), WNDENUMPROC(_scan), 0)
            if best[0] > 0:
                target_hwnd, w, h = best[3], best[1], best[2]
            else:
                w, h = max(1, w), max(1, h)
        hdc_win = user32.GetDC(target_hwnd)
        if not hdc_win:
            raise RuntimeError(f"GetDC failed for HWND {target_hwnd}")
        hdc_mem = gdi32.CreateCompatibleDC(hdc_win)
        hbmp = gdi32.CreateCompatibleBitmap(hdc_win, w, h)
        old = gdi32.SelectObject(hdc_mem, hbmp)
        try:
            if mode == "print_window":
                PW_RENDERFULLCONTENT = 0x00000002
                ok = user32.PrintWindow(target_hwnd, hdc_mem, PW_RENDERFULLCONTENT)
                if not ok:
                    ok = user32.PrintWindow(target_hwnd, hdc_mem, 0)
                if not ok:
                    raise RuntimeError("PrintWindow failed")
            else:
                SRCCOPY = 0x00CC0020
                if not gdi32.BitBlt(hdc_mem, 0, 0, w, h, hdc_win, 0, 0, SRCCOPY):
                    raise RuntimeError("BitBlt failed")

            class BITMAPINFOHEADER(ctypes.Structure):
                _fields_ = [
                    ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                    ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                    ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                    ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD),
                ]

            bmi = BITMAPINFOHEADER()
            bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            bmi.biWidth = w
            bmi.biHeight = -h  # top-down DIB
            bmi.biPlanes = 1
            bmi.biBitCount = 24
            bmi.biCompression = 0  # BI_RGB
            stride = ((w * 3 + 3) // 4) * 4
            buf = ctypes.create_string_buffer(stride * h)
            lines = gdi32.GetDIBits(hdc_mem, hbmp, 0, h, buf, ctypes.byref(bmi), 0)
            if lines != h:
                raise RuntimeError(f"GetDIBits returned {lines} != {h}")
            raw = buf.raw
            rows: list[bytes] = []
            for y in range(h):
                row_bgr = raw[y * stride:y * stride + w * 3]
                # BGR -> RGB
                ba = bytearray(w * 3)
                ba[0::3] = row_bgr[2::3]
                ba[1::3] = row_bgr[1::3]
                ba[2::3] = row_bgr[0::3]
                rows.append(bytes(ba))
            return encode_png_rgb(w, h, rows), w, h
        finally:
            gdi32.SelectObject(hdc_mem, old)
            gdi32.DeleteObject(hbmp)
            gdi32.DeleteDC(hdc_mem)
            user32.ReleaseDC(target_hwnd, hdc_win)

    def same_object(self, a: Any, b: Any) -> bool:
        try:
            import pythoncom

            ua = a._oleobj_.QueryInterface(pythoncom.IID_IUnknown)
            ub = b._oleobj_.QueryInterface(pythoncom.IID_IUnknown)
            return ua == ub
        except Exception:
            return a is b


class _LaunchWatcher:
    """Samples dialog texts of pcad.exe processes that appear during a launch.

    Runs on a plain (non-COM) thread because CoCreateInstance blocks the STA
    worker for up to ~120 s, and progeCAD exits by itself when COM gives up -
    so the text must be read while the launch is still pending.
    """

    def __init__(self, connector: Any, before: set[int], interval: float = 2.0) -> None:
        self.connector = connector
        self.before = before
        self.interval = interval
        self.seen: set[int] = set()
        self.texts: list[str] = []
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def sample(self, pid: int) -> None:
        self.seen.add(pid)
        try:
            for t in self.connector.dialog_texts(pid):
                if t not in self.texts:
                    self.texts.append(t)
        except Exception:
            pass

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                for pid in self.connector.pcad_pids() - self.before:
                    self.sample(pid)
            except Exception:
                pass

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="progecad-launch-watch", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

