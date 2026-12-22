"""Process helpers for a failed launch (Windows, ctypes, read-only except terminate).

Measured on progeCAD 2026 Professional ITA with a
USB-key licence and no key plugged in. ``CoCreateInstance`` started
``pcad.exe``, which showed a modal dialog "Per favore inserisci la chiave USB"
and never registered its class object; COM gave up after 120 s with
CO_E_SERVER_EXEC_FAILURE (0x80080005); the dialog process was alive while the
launch was pending and gone after the failure. The backend therefore
snapshots pcad.exe PIDs before launching, samples the dialog text of new
pcad.exe processes while the launch is pending (``_LaunchWatcher``), and on
failure terminates only processes that appeared during its own launch and
are still alive (no drawing can be open in them).
"""

from __future__ import annotations

import ctypes
import sys


def pcad_pids() -> set[int]:
    if sys.platform != "win32":
        return set()
    import subprocess

    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq pcad.exe", "/FO", "CSV", "/NH"],
                             capture_output=True, text=True, timeout=15, creationflags=0x08000000).stdout
    except Exception:
        return set()
    pids = set()
    for line in out.splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) > 1 and parts[0].lower().strip('"') == "pcad.exe" and parts[1].isdigit():
            pids.add(int(parts[1]))
    return pids


def dialog_texts(pid: int) -> list[str]:
    """Texts of visible top-level windows of ``pid`` and their child controls."""
    if sys.platform != "win32":
        return []
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    texts: list[str] = []

    def text_of(h) -> str:
        buf = ctypes.create_unicode_buffer(1024)
        user32.SendMessageTimeoutW(h, 0x000D, 1024, buf, 0x0002, 500, None)  # WM_GETTEXT, SMTO_ABORTIFHUNG
        return buf.value

    def child(h, _l):
        t = text_of(h)
        if t and t not in ("OK", "Annulla", "Cancel"):
            texts.append(t)
        return True

    def top(h, _l):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(h, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(h):
            t = text_of(h)
            if t:
                texts.append(t)
            user32.EnumChildWindows(h, proc(child), 0)
        return True

    user32.EnumWindows(proc(top), 0)
    return texts


def terminate(pid: int) -> bool:
    if sys.platform != "win32":
        return False
    k32 = ctypes.windll.kernel32
    h = k32.OpenProcess(0x0001, False, pid)  # PROCESS_TERMINATE
    if not h:
        return False
    try:
        return bool(k32.TerminateProcess(h, 1))
    finally:
        k32.CloseHandle(h)
