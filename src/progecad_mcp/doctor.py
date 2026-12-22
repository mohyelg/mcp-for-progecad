"""``progecad-mcp --doctor``: read-only checks of this PC.

Starts nothing, registers nothing, writes nothing except (and only if it does
not exist yet) the work folder. The output is meant to be pasted into a bug
report, so the user's profile path is shortened, and window titles, drawing
names and process ids are left out.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

from . import __version__, procs, typelib
from .config import Settings, load
from .discovery import DiscoveryReport, discover
from .errors import CadError

OK, WARN, FAIL, SKIP = "OK", "WARN", "FAIL", "SKIP"

#: Text seen in progeCAD's licence / USB-key dialogs (Italian and English).
LICENCE_DIALOG_RE = re.compile(r"chiave usb|usb key|dongle|licenza|licen[cs]e|attivazione|activation", re.IGNORECASE)

ASK_FIRST = "Ask the user before running it."


def redact(text: str) -> str:
    """Replace the profile folder and the user name so the output can be shared."""
    for var in ("LOCALAPPDATA", "APPDATA", "USERPROFILE"):
        value = os.environ.get(var)
        if value:
            text = re.sub(re.escape(value), lambda _m, v=var: f"%{v}%", text, flags=re.IGNORECASE)
    return re.sub(r"(?i)([a-z]:\\users\\)[^\\\"']+", r"\1<user>", text)


def _platform_checks(platform: str, version: tuple[int, ...]) -> list[dict]:
    py = ".".join(map(str, version[:3]))
    return [
        {"check": "windows", "status": OK if platform == "win32" else FAIL,
         "detail": "Windows" if platform == "win32" else f"{platform}: progeCAD automation needs Windows"},
        {"check": "python", "status": OK if version[:2] >= (3, 10) else FAIL, "detail": f"Python {py} (3.10 or newer needed)"},
    ]


def _progecad_checks(report: DiscoveryReport) -> list[dict]:
    best = report.best()
    if best is None:
        return [{"check": "com_class", "status": FAIL,
                 "detail": "No Icad.Application COM class served by progeCAD's pcad.exe is registered.",
                 "fix": "Install progeCAD Professional, or repair it with its installer or RegCAD.exe."}]
    out = [{"check": "com_class", "status": OK, "detail": f"{best.progid} -> {best.server_exe}"}]
    if not Path(best.server_exe or "").is_file():
        out[0] = {"check": "com_class", "status": FAIL, "detail": f"{best.progid} points to a missing file: {best.server_exe}",
                  "fix": "Repair the progeCAD installation."}
    ed = report.edition()
    if not ed:
        out.append({"check": "edition", "status": WARN, "detail": "Edition could not be read from the registry.",
                    "fix": "Confirm with the user that this is progeCAD Professional."})
    else:
        pro = ed["edition"].upper() == "PRO"
        rec = {"check": "edition", "status": OK if pro else FAIL,
               "detail": f"progeCAD {ed['major']} {ed['edition']} {ed['language']} {ed['arch']}"}
        if not pro:
            rec["fix"] = "Only progeCAD Professional is supported. ProgeSOFT's licence does not allow its free editions to be driven by other programs."
        out.append(rec)
    return out


def _typelib_check(report: DiscoveryReport, api: Any = None) -> dict:
    try:
        st = typelib.status(report, api)
    except typelib.TypeLibError as exc:
        return {"check": "type_library", "status": FAIL, "detail": str(exc), "fix": "Repair the progeCAD installation."}
    if st["registered"]:
        scope = "current user" if st["user_path"] else "all users"
        return {"check": "type_library", "status": OK, "detail": f"{st['libid']} v{st['version']} registered for {scope}"}
    return {"check": "type_library", "status": FAIL,
            "detail": f"{st['libid']} v{st['version']} is not registered (TYPE_E_LIBNOTREGISTERED, 'Libreria non registrata').",
            "fix": f"progecad-mcp register-typelib (current user only, no administrator rights). {ASK_FIRST} "
                   "Vendor alternative: RegCAD.exe in the progeCAD folder."}


_LICENCE_DIALOG = {"check": "licence", "status": FAIL, "detail": "progeCAD is showing a licence, activation or USB-key dialog.",
                   "fix": "Ask the user to insert the USB key or activate the licence, then restart progeCAD."}


def _licence_dialog_open() -> bool:
    texts = [t for pid in procs.pcad_pids() for t in procs.dialog_texts(pid)]
    # window titles carry drawing names, which may contain the same words
    return any(LICENCE_DIALOG_RE.search(t) for t in texts if ".dwg" not in t.lower())


def _automation_check(settings: Settings, backend_factory: Callable[[Settings], Any] | None = None) -> dict:
    """Licence state can only be seen from a running progeCAD; the doctor never starts one."""
    if backend_factory is None:
        from .backend import ProgeCadBackend as backend_factory  # noqa: N813
    be = backend_factory(settings)
    try:
        st = be.status()
    except CadError as exc:
        if _licence_dialog_open():
            return _LICENCE_DIALOG
        return {"check": "licence", "status": FAIL, "detail": f"progeCAD is running but automation failed: {exc.message}",
                "fix": "Close any open dialog in progeCAD, press Esc, and run the doctor again."}
    finally:
        be.executor.shutdown()
    if not st.get("running"):
        if _licence_dialog_open():
            return _LICENCE_DIALOG
        return {"check": "licence", "status": SKIP, "detail": "progeCAD is not running, so the licence cannot be checked.",
                "fix": "Ask the user to start progeCAD (USB key inserted, or licence active) and run the doctor again."}
    return {"check": "licence", "status": OK, "detail": f"progeCAD {(st.get('application') or {}).get('version')} answers automation calls"}


def _workdir_check(workdir: Path) -> dict:
    try:
        workdir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=workdir):
            pass
    except OSError as exc:
        return {"check": "work_folder", "status": FAIL, "detail": f"{workdir} is not writable: {exc}",
                "fix": "Set PROGECAD_MCP_WORKDIR to a writable folder."}
    return {"check": "work_folder", "status": OK, "detail": str(workdir)}


def _profile_check(settings: Settings) -> dict:
    path = settings.adapter_profile_path
    if path.exists():
        return {"check": "adapter_profile", "status": OK, "detail": f"calibrated on this PC: {path}"}
    return {"check": "adapter_profile", "status": WARN, "detail": "using the shipped default (measured on progeCAD 2026 Professional ITA)",
            "fix": "Optional: progecad-mcp validate --persist-profile, with progeCAD running."}


def run_checks(settings: Settings | None = None, registry: Any = None, typelib_api: Any = None,
               backend_factory: Callable[[Settings], Any] | None = None, platform: str | None = None) -> list[dict]:
    settings = settings or load()
    checks = _platform_checks(platform or sys.platform, tuple(sys.version_info))
    if checks[0]["status"] == OK:
        report = discover(registry)
        checks += _progecad_checks(report)
        if report.best() is not None:
            lib = _typelib_check(report, typelib_api)
            checks.append(lib)
            if lib["status"] == OK:
                checks.append(_automation_check(settings, backend_factory))
            else:
                checks.append({"check": "licence", "status": SKIP, "detail": "needs the type library first"})
    checks.append(_workdir_check(settings.workdir))
    checks.append(_profile_check(settings))
    checks.append({"check": "advanced_mode", "status": OK if not settings.advanced_mode else WARN,
                   "detail": "off (default)" if not settings.advanced_mode else "ON: raw commands and AutoLISP are allowed"})
    return [{k: redact(v) if isinstance(v, str) else v for k, v in c.items()} for c in checks]


def main(as_json: bool = False, **kwargs: Any) -> int:
    checks = run_checks(**kwargs)
    failed = any(c["status"] == FAIL for c in checks)
    if as_json:
        print(json.dumps({"version": __version__, "ok": not failed, "checks": checks}, indent=2))
    else:
        print(f"progecad-mcp {__version__} doctor")
        for c in checks:
            print(f"[{c['status']:4}] {c['check']}: {c['detail']}")
            if c.get("fix") and c["status"] != OK:
                print(f"       -> {c['fix']}")
        print("Result:", "problems found" if failed else "no blocking problem")
    return 1 if failed else 0
