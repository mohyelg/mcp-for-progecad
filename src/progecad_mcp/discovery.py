"""Read-only discovery of the progeCAD COM server.

Only ``Icad.Application*`` ProgIDs are considered, and a candidate is kept
only when its LocalServer32 executable is progeCAD's ``pcad.exe`` under a
folder whose path names progeCAD. ``AutoCAD.Application`` is never looked
up, so the server cannot fall back to AutoCAD even when AutoCAD is running.
The registry is only read (``KEY_READ``); nothing is written.
"""

from __future__ import annotations

import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Iterable

ICAD_PROGID_RE = re.compile(r"^Icad\.Application(\.[0-9][0-9A-Za-z._-]*)?$", re.IGNORECASE)
PROGECAD_EXE = "pcad.exe"
FORBIDDEN_EXES = {"acad.exe", "accoreconsole.exe", "zwcad.exe", "bricscad.exe", "gcad.exe"}


@dataclass
class Candidate:
    progid: str
    clsid: str | None
    server_exe: str | None
    is_progecad: bool
    reason: str
    version_tag: str | None = None


@dataclass
class DiscoveryReport:
    candidates: list[Candidate] = field(default_factory=list)
    document_progids: list[str] = field(default_factory=list)  # e.g. progeCAD.dwg.drawing.26.PRO.ITA.x64

    @property
    def usable(self) -> list[Candidate]:
        return [c for c in self.candidates if c.is_progecad]

    def best(self) -> Candidate | None:
        usable = self.usable
        if not usable:
            return None
        # Prefer the versioned ProgID that the version-independent one points at,
        # then the highest version tag.
        versioned = [c for c in usable if c.version_tag]
        pool = versioned or usable
        return sorted(pool, key=lambda c: _version_key(c.version_tag), reverse=True)[0]

    def edition(self) -> dict:
        """Edition/language parsed from progeCAD's own document ProgIDs."""
        for p in self.document_progids:
            m = re.match(r"progeCAD\.dwg\.drawing\.(\d+)\.([A-Z]+)\.([A-Z]+)\.(x\d+)", p, re.I)
            if m:
                return {"major": m.group(1), "edition": m.group(2), "language": m.group(3), "arch": m.group(4), "progid": p}
        return {}

    def to_dict(self) -> dict:
        return {
            "candidates": [asdict(c) for c in self.candidates],
            "selected": asdict(self.best()) if self.best() else None,
            "edition": self.edition(),
        }


def _version_key(tag: str | None) -> tuple:
    if not tag:
        return ()
    return tuple(int(p) if p.isdigit() else 0 for p in re.split(r"[.]", tag))


def classify(progid: str, clsid: str | None, server_exe: str | None) -> Candidate:
    m = ICAD_PROGID_RE.match(progid)
    tag = m.group(1)[1:] if m and m.group(1) else None
    if not m:
        return Candidate(progid, clsid, server_exe, False, "not an Icad.Application ProgID", tag)
    if not server_exe:
        return Candidate(progid, clsid, server_exe, False, "no LocalServer32 executable registered", tag)
    exe = server_exe.strip().strip('"')
    # LocalServer32 may carry arguments ("...\pcad.exe /Automation")
    exe_match = re.match(r'^(.*?\.exe)\b', exe, re.IGNORECASE)
    exe_path = exe_match.group(1) if exe_match else exe
    base = Path(exe_path).name.lower()
    if base in FORBIDDEN_EXES:
        return Candidate(progid, clsid, exe_path, False, f"server is {base}, not progeCAD", tag)
    if base != PROGECAD_EXE:
        return Candidate(progid, clsid, exe_path, False, f"server {base} is not {PROGECAD_EXE}", tag)
    if "progecad" not in exe_path.lower():
        return Candidate(progid, clsid, exe_path, False, "pcad.exe not inside a progeCAD folder", tag)
    return Candidate(progid, clsid, exe_path, True, "progeCAD COM server", tag)


def discover(registry: "RegistryReader | None" = None) -> DiscoveryReport:
    reg = registry or WinRegistry()
    report = DiscoveryReport()
    for name in reg.progids():
        if name.lower().startswith("progecad.dwg.drawing."):
            report.document_progids.append(name)
        if not ICAD_PROGID_RE.match(name):
            continue
        clsid = reg.clsid_of(name)
        if clsid is None:
            curver = reg.curver_of(name)
            if curver:
                clsid = reg.clsid_of(curver)
        exe = reg.local_server(clsid) if clsid else None
        report.candidates.append(classify(name, clsid, exe))
    return report


class RegistryReader:
    def progids(self) -> Iterable[str]:  # pragma: no cover - interface
        raise NotImplementedError

    def clsid_of(self, progid: str) -> str | None:  # pragma: no cover
        raise NotImplementedError

    def curver_of(self, progid: str) -> str | None:  # pragma: no cover
        raise NotImplementedError

    def local_server(self, clsid: str) -> str | None:  # pragma: no cover
        raise NotImplementedError


class WinRegistry(RegistryReader):
    """HKEY_CLASSES_ROOT, read-only."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            self._wr = None
        else:
            import winreg

            self._wr = winreg

    def _value(self, subkey: str) -> str | None:
        if self._wr is None:
            return None
        try:
            with self._wr.OpenKey(self._wr.HKEY_CLASSES_ROOT, subkey, 0, self._wr.KEY_READ) as k:
                val, _ = self._wr.QueryValueEx(k, "")
                return str(val) if val else None
        except OSError:
            return None

    def progids(self) -> Iterable[str]:
        if self._wr is None:
            return []
        wr = self._wr
        names: list[str] = []
        # Only names starting with "Icad." or "progeCAD." matter; enumerate the
        # root once (fast enough: one pass, no subkey opens for other names).
        with wr.OpenKey(wr.HKEY_CLASSES_ROOT, "", 0, wr.KEY_READ) as root:
            i = 0
            while True:
                try:
                    name = wr.EnumKey(root, i)
                except OSError:
                    break
                i += 1
                low = name.lower()
                if low.startswith("icad.") or low.startswith("progecad."):
                    names.append(name)
        return names

    def clsid_of(self, progid: str) -> str | None:
        return self._value(progid + "\\CLSID")

    def curver_of(self, progid: str) -> str | None:
        return self._value(progid + "\\CurVer")

    def local_server(self, clsid: str) -> str | None:
        return self._value(f"CLSID\\{clsid}\\LocalServer32")


StaticRegistryEntries = dict  # progid -> {"clsid":..., "curver":..., "server":...}


class StaticRegistry(RegistryReader):
    """For tests and for documenting what a seat looked like."""

    def __init__(self, entries: dict[str, dict], servers: dict[str, str]) -> None:
        self.entries = entries
        self.servers = servers

    def progids(self) -> Iterable[str]:
        return list(self.entries)

    def clsid_of(self, progid: str) -> str | None:
        return self.entries.get(progid, {}).get("clsid")

    def curver_of(self, progid: str) -> str | None:
        return self.entries.get(progid, {}).get("curver")

    def local_server(self, clsid: str) -> str | None:
        return self.servers.get(clsid)
