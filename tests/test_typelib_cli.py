"""MOCK tests for the consent-gated type library commands, the doctor and the CLI.

No registry write and no real progeCAD: the oleaut32 calls are replaced by FakeApi."""

import json

import pytest
from conftest import CLSID

from progecad_mcp import cli, config, doctor, typelib
from progecad_mcp.adapter import AdapterProfile
from progecad_mcp.backend import _initial_profile
from progecad_mcp.discovery import StaticRegistry, discover
from progecad_mcp.errors import TYPE_E_LIBNOTREGISTERED, CadError, from_com_error


class FakeApi:
    def __init__(self, user=None, machine=None, fail=False):
        self.paths = {"user": user, "machine": machine}
        self.fail = fail
        self.calls = []

    def read(self, dll):
        return typelib.LibInfo(typelib.KNOWN_LIBID, 1, 0, 0, 3)

    def registered_path(self, info, scope):
        return self.paths[scope]

    def register(self, dll):
        self.calls.append("register")
        if self.fail:
            raise OSError("denied")
        self.paths["user"] = str(dll)

    def unregister(self, info):
        self.calls.append("unregister")
        assert info.syskind == 3
        if self.fail:
            raise OSError("denied")
        self.paths["user"] = None


def seat(folder, edition="PRO"):
    exe = folder / "pcad.exe"
    return StaticRegistry({"Icad.Application.26.0.x64": {"clsid": CLSID}, f"progeCAD.dwg.drawing.26.{edition}.ITA.x64": {}},
                          {CLSID: str(exe)})


@pytest.fixture
def folder(tmp_path):
    d = tmp_path / "progeCAD 2026"
    d.mkdir()
    (d / "pcad.exe").touch()
    (d / typelib.DLL_NAME).touch()
    return d


@pytest.fixture
def report(folder):
    return discover(seat(folder))


def test_register_then_unregister_round_trip(report, folder):
    api = FakeApi()
    assert typelib.status(report, api)["registered"] is False
    done = typelib.register(report, api)
    assert done["changed"] and done["registered"] and done["user_path"] == str(folder / typelib.DLL_NAME)
    gone = typelib.unregister(report, api)
    assert gone["changed"] and not gone["registered"]
    assert api.calls == ["register", "unregister"]


def test_both_are_no_ops_when_there_is_nothing_to_do(report, folder):
    api = FakeApi(machine=str(folder / typelib.DLL_NAME))
    assert typelib.register(report, api)["changed"] is False
    assert typelib.unregister(report, api)["changed"] is False  # machine-wide entry is never touched
    assert api.calls == []


def test_another_programs_registration_is_left_alone(report):
    api = FakeApi(user=r"C:\OtherCAD\IcadAuto.dll")
    for action in (typelib.register, typelib.unregister):
        with pytest.raises(typelib.TypeLibError, match="another program"):
            action(report, api)
    assert api.calls == []


def test_stale_progecad_registration_is_replaced(report, folder):
    api = FakeApi(user=r"C:\old progeCAD 2025\IcadAuto.dll")
    assert typelib.status(report, api)["registered"] is False
    assert typelib.register(report, api)["user_path"] == str(folder / typelib.DLL_NAME)


def test_windows_failure_is_reported(report):
    with pytest.raises(typelib.TypeLibError, match="RegisterTypeLibForUser failed"):
        typelib.register(report, FakeApi(fail=True))


def test_missing_dll_and_missing_progecad(folder):
    (folder / typelib.DLL_NAME).unlink()
    with pytest.raises(typelib.TypeLibError, match="not found in the progeCAD folder"):
        typelib.find_dll(discover(seat(folder)))
    with pytest.raises(typelib.TypeLibError, match="not found in the registry"):
        typelib.find_dll(discover(StaticRegistry({}, {})))


# ------------------------------------------------------------------ consent
class _NoTty:
    def isatty(self):
        return False


def test_cli_never_changes_anything_without_consent(report, monkeypatch, capsys):
    api = FakeApi()
    monkeypatch.setattr("sys.stdin", _NoTty())
    assert cli._typelib("register", False, False, report=report, api=api) == cli.EXIT_NOT_CONFIRMED
    assert cli._typelib("register", True, True, report=report, api=api) == 0  # dry run wins over --yes
    assert api.calls == []
    assert "Ask the user" in capsys.readouterr().out
    assert cli._typelib("register", True, False, report=report, api=api) == 0
    assert cli._typelib("unregister", False, False, report=report, api=api) == cli.EXIT_NOT_CONFIRMED
    assert api.calls == ["register"]


def test_cli_interactive_answer(report, monkeypatch):
    class Tty:
        def isatty(self):
            return True

    api = FakeApi()
    monkeypatch.setattr("sys.stdin", Tty())
    monkeypatch.setattr("builtins.input", lambda _q: "n")
    assert cli._typelib("register", False, False, report=report, api=api) == cli.EXIT_NOT_CONFIRMED

    def eof(_q):
        raise EOFError

    monkeypatch.setattr("builtins.input", eof)  # stdin is the Windows NUL device
    assert cli._typelib("register", False, False, report=report, api=api) == cli.EXIT_NOT_CONFIRMED
    monkeypatch.setattr("builtins.input", lambda _q: "sì")
    assert cli._typelib("register", False, False, report=report, api=api) == 0
    assert api.calls == ["register"]


def test_cli_routes_commands(monkeypatch):
    seen = []
    monkeypatch.setattr(cli, "_typelib", lambda action, yes, dry, **k: seen.append((action, yes, dry)) or 0)
    monkeypatch.setattr("progecad_mcp.server.main", lambda: seen.append("serve"))
    monkeypatch.setattr("progecad_mcp.doctor.main", lambda as_json=False: seen.append(("doctor", as_json)) or 0)
    for argv in (["register-typelib", "--yes"], ["unregister-typelib", "--dry-run"], [], ["--doctor"], ["doctor", "--json"]):
        assert cli.main(argv) == 0
    assert seen == [("register", True, False), ("unregister", False, True), "serve", ("doctor", False), ("doctor", True)]


def test_library_error_tells_the_ai_to_ask_first():
    msg = from_com_error(OSError(TYPE_E_LIBNOTREGISTERED, "x"), "Documents.Add").message
    assert "register-typelib" in msg and "Ask the user" in msg and "RegCAD.exe" in msg


# ------------------------------------------------------------------ doctor
class _Backend:
    def __init__(self, result):
        self.result = result
        self.executor = type("E", (), {"shutdown": staticmethod(lambda: None)})()

    def status(self):
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def run(folder, tmp_path, monkeypatch, api=None, result=None, dialogs=(), edition="PRO"):
    monkeypatch.delenv("PROGECAD_MCP_ADVANCED", raising=False)
    monkeypatch.setenv("PROGECAD_MCP_WORKDIR", str(tmp_path / "work"))
    monkeypatch.setattr(doctor.procs, "pcad_pids", lambda: {1} if dialogs else set())
    monkeypatch.setattr(doctor.procs, "dialog_texts", lambda _pid: list(dialogs))
    checks = doctor.run_checks(registry=seat(folder, edition), typelib_api=api or FakeApi(machine=str(folder / typelib.DLL_NAME)),
                               backend_factory=lambda _s: _Backend(result or {"running": False}), platform="win32")
    return {c["check"]: c for c in checks}


def test_doctor_healthy_seat(folder, tmp_path, monkeypatch):
    c = run(folder, tmp_path, monkeypatch, result={"running": True, "application": {"version": "26"}},
            dialogs=["progeCAD - [licenza edilizia.dwg]"])
    assert {k: v["status"] for k, v in c.items()} == {
        "windows": "OK", "python": "OK", "com_class": "OK", "edition": "OK", "type_library": "OK", "licence": "OK",
        "work_folder": "OK", "adapter_profile": "WARN", "advanced_mode": "OK"}


def test_doctor_reports_type_library_and_registers_nothing(folder, tmp_path, monkeypatch):
    api = FakeApi()
    c = run(folder, tmp_path, monkeypatch, api=api)
    assert c["type_library"]["status"] == "FAIL" and "Ask the user" in c["type_library"]["fix"]
    assert c["licence"]["status"] == "SKIP" and api.calls == []


@pytest.mark.parametrize("result", [{"running": False}, CadError("cad_busy")])
def test_doctor_sees_the_usb_key_dialog(folder, tmp_path, monkeypatch, result):
    c = run(folder, tmp_path, monkeypatch, result=result, dialogs=["Per favore inserisci la chiave USB"])
    assert c["licence"]["status"] == "FAIL" and "USB" in c["licence"]["detail"]


def test_doctor_rejects_other_editions_and_missing_progecad(folder, tmp_path, monkeypatch):
    assert run(folder, tmp_path, monkeypatch, edition="SMART")["edition"]["status"] == "FAIL"
    checks = doctor.run_checks(registry=StaticRegistry({}, {}), platform="win32")
    assert next(c for c in checks if c["check"] == "com_class")["status"] == "FAIL"
    assert doctor.run_checks(platform="linux")[0]["status"] == "FAIL"


def test_doctor_output_is_shareable(monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", r"C:\Users\mario.rossi\AppData\Local")
    monkeypatch.setenv("USERPROFILE", r"C:\Users\mario.rossi")
    assert doctor.redact(r"c:\users\mario.rossi\appdata\local\progecad-mcp") == r"%LOCALAPPDATA%\progecad-mcp"
    assert "bianchi" not in doctor.redact(r"D:\Users\bianchi\x")


# ------------------------------------------------------------------ defaults
def test_default_work_folder_and_advanced_mode_off(monkeypatch, tmp_path):
    for var in ("PROGECAD_MCP_WORKDIR", "PROGECAD_MCP_ADVANCED", "PROGECAD_MCP_SHIPPED_PROFILE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    s = config.load()
    assert s.workdir == tmp_path / "progecad-mcp" and s.advanced_mode is False and s.use_shipped_profile is True


def test_shipped_profile_is_valid_and_a_local_one_wins(monkeypatch, tmp_path):
    monkeypatch.setenv("PROGECAD_MCP_WORKDIR", str(tmp_path))
    monkeypatch.delenv("PROGECAD_MCP_SHIPPED_PROFILE", raising=False)
    shipped = _initial_profile(config.load())
    assert shipped.export_name_mode == "with_extension" and shipped.verified is False
    local = AdapterProfile(verified=True, source="local")
    (tmp_path / "adapter_profile.json").write_text(json.dumps(local.to_dict()))
    assert _initial_profile(config.load()) == local
