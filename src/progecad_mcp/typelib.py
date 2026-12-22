"""Per-user registration of progeCAD's automation type library.

On some PCs progeCAD's COM class is registered but its type library is not, and
every automation call fails with TYPE_E_LIBNOTREGISTERED (0x8002801D, "Libreria
non registrata"). ``register`` points Windows at the ``IcadAuto.dll`` that is
already in the user's own progeCAD folder, for the current user only (HKCU, no
administrator rights). ``unregister`` removes those entries again.

Nothing here runs by itself: the MCP server never calls ``register`` or
``unregister``, only the command line does, after the user has agreed.
No progeCAD file is shipped with, copied by, or changed by this project.
"""

from __future__ import annotations

import ctypes
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .discovery import DiscoveryReport, discover

DLL_NAME = "IcadAuto.dll"
#: Library id used by progeCAD 2026. The id actually registered is always read from the DLL.
KNOWN_LIBID = "{77E49E57-976B-11CF-8CCB-00A0245B09EB}"


class TypeLibError(RuntimeError):
    """A readable reason why nothing was changed, or why the change failed."""


@dataclass(frozen=True)
class LibInfo:
    libid: str
    major: int
    minor: int
    lcid: int = 0
    syskind: int = 1  # SYS_WIN32 = 1, SYS_WIN64 = 3


class _TLIBATTR(ctypes.Structure):
    _fields_ = [("guid", ctypes.c_ubyte * 16), ("lcid", ctypes.c_uint32), ("syskind", ctypes.c_int),
                ("major", ctypes.c_ushort), ("minor", ctypes.c_ushort), ("flags", ctypes.c_ushort)]


class WinTypeLibApi:
    """The oleaut32 calls and registry reads. Replaced by a fake in the tests."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise TypeLibError("The type library step needs Windows.")
        self._ole = ctypes.OleDLL("oleaut32")

    # -- type library file ---------------------------------------------------
    def _load(self, dll: Path) -> ctypes.c_void_p:
        ptr = ctypes.c_void_p()
        # REGKIND_NONE (2): load only, never register as a side effect
        self._ole.LoadTypeLibEx(ctypes.c_wchar_p(str(dll)), 2, ctypes.byref(ptr))
        return ptr

    @staticmethod
    def _method(ptr: ctypes.c_void_p, index: int, restype: Any, *argtypes: Any) -> Any:
        vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        fn = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtbl[index])
        return lambda *args: fn(ptr, *args)

    def _release(self, ptr: ctypes.c_void_p) -> None:
        self._method(ptr, 2, ctypes.c_ulong)()

    def read(self, dll: Path) -> LibInfo:
        ptr = self._load(dll)
        try:
            attr = ctypes.POINTER(_TLIBATTR)()
            # ITypeLib vtable: 7 = GetLibAttr, 12 = ReleaseTLibAttr
            self._method(ptr, 7, ctypes.HRESULT, ctypes.c_void_p)(ctypes.byref(attr))
            try:
                a = attr.contents
                return LibInfo("{" + str(uuid.UUID(bytes_le=bytes(a.guid))).upper() + "}",
                               a.major, a.minor, a.lcid, a.syskind)
            finally:
                self._method(ptr, 12, None, ctypes.c_void_p)(attr)
        finally:
            self._release(ptr)

    def register(self, dll: Path) -> None:
        ptr = self._load(dll)
        try:
            self._ole.RegisterTypeLibForUser(ptr, ctypes.c_wchar_p(str(dll)), ctypes.c_wchar_p(str(dll.parent)))
        finally:
            self._release(ptr)

    def unregister(self, info: LibInfo) -> None:
        guid = (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID(info.libid).bytes_le)
        self._ole.UnRegisterTypeLibForUser(ctypes.byref(guid), ctypes.c_ushort(info.major), ctypes.c_ushort(info.minor),
                                           ctypes.c_uint32(info.lcid), ctypes.c_int(info.syskind))

    # -- registry (read only) --------------------------------------------------
    def registered_path(self, info: LibInfo, scope: str) -> str | None:
        """Path registered for this library in 'user' (HKCU) or 'machine' (HKLM), or None."""
        import winreg

        hive = winreg.HKEY_CURRENT_USER if scope == "user" else winreg.HKEY_LOCAL_MACHINE
        base = rf"Software\Classes\TypeLib\{info.libid}\{info.major:x}.{info.minor:x}\{info.lcid:x}"
        for arch in ("win64", "win32"):
            try:
                with winreg.OpenKey(hive, rf"{base}\{arch}") as key:
                    value = winreg.QueryValueEx(key, "")[0]
                    if value:
                        return str(value)
            except OSError:
                continue
        return None


def find_dll(report: DiscoveryReport | None = None) -> Path:
    """IcadAuto.dll next to the pcad.exe that progeCAD registered on this PC."""
    best = (report or discover()).best()
    if best is None or not best.server_exe:
        raise TypeLibError("progeCAD was not found in the registry (no Icad.Application served by pcad.exe).")
    dll = Path(best.server_exe).parent / DLL_NAME
    if not dll.is_file():
        raise TypeLibError(f"{DLL_NAME} was not found in the progeCAD folder: {dll.parent}")
    return dll


def _is_progecad(path: str) -> bool:
    return "progecad" in path.lower()


def status(report: DiscoveryReport | None = None, api: Any = None) -> dict:
    """Read-only: is the library registered, where, and does the registered file exist?"""
    dll = find_dll(report)
    api = api or WinTypeLibApi()
    info = _read(api, dll)
    user, machine = api.registered_path(info, "user"), api.registered_path(info, "machine")
    effective = user or machine  # HKCU wins over HKLM in HKEY_CLASSES_ROOT
    return {"dll": str(dll), "libid": info.libid, "version": f"{info.major}.{info.minor}", "user_path": user,
            "machine_path": machine, "registered": bool(effective) and Path(effective).is_file()}


def _read(api: Any, dll: Path) -> LibInfo:
    try:
        return api.read(dll)
    except OSError as exc:
        raise TypeLibError(f"Cannot read the type library in {dll}: {exc}") from None


def register(report: DiscoveryReport | None = None, api: Any = None) -> dict:
    """Register for the current user. Does nothing when a working registration exists."""
    dll = find_dll(report)
    api = api or WinTypeLibApi()
    before = status(report, api)
    if before["registered"]:
        return {**before, "changed": False}
    if before["user_path"] and not _is_progecad(before["user_path"]):
        raise TypeLibError(f"This library is registered by another program ({before['user_path']}); nothing was changed.")
    try:
        api.register(dll)
    except OSError as exc:
        raise TypeLibError(f"RegisterTypeLibForUser failed: {exc}") from None
    after = status(report, api)
    if not after["registered"]:
        raise TypeLibError("Windows reported success but the registration is not visible.")
    return {**after, "changed": True}


def unregister(report: DiscoveryReport | None = None, api: Any = None) -> dict:
    """Remove the current user's registration. A machine-wide one is never touched."""
    dll = find_dll(report)
    api = api or WinTypeLibApi()
    info = _read(api, dll)
    before = status(report, api)
    if not before["user_path"]:
        return {**before, "changed": False}
    if not _is_progecad(before["user_path"]):
        raise TypeLibError(f"This library is registered by another program ({before['user_path']}); nothing was changed.")
    try:
        api.unregister(info)
    except OSError as exc:
        raise TypeLibError(f"UnRegisterTypeLibForUser failed: {exc}") from None
    after = status(report, api)
    if after["user_path"]:
        raise TypeLibError("Windows reported success but the registration is still there.")
    return {**after, "changed": True}
