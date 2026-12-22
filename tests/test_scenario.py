"""Runs the shared validation scenario (progecad_mcp.scenario) through the MCP
layer against the MOCK. Every tool must be covered, and every step must pass
here; on the licensed seat scripts/validate_live.py runs the very same steps."""

import asyncio
import json

from conftest import SEAT_REGISTRY, make_settings
from fake_icad import FakeConnector
from test_server import EXPECTED

from progecad_mcp import scenario
from progecad_mcp.backend import ProgeCadBackend
from progecad_mcp.jobs import JobLog
from progecad_mcp.server import build_server


def _call(mcp, name, args):
    res = asyncio.run(mcp.call_tool(name, args))
    content = res[0] if isinstance(res, tuple) else res
    return json.loads(content[0].text)


def _seed_lin(s, stamp: str) -> str:
    s.drawings_dir.mkdir(parents=True, exist_ok=True)
    p = s.drawings_dir / f"mcp_validation_{stamp}.lin"
    p.write_text("*MCP_DASH,MCP Dashed __ __ __\nA,5,-2.5\n", encoding="utf-8")
    return p.name


def test_scenario_covers_every_tool():
    assert EXPECTED - scenario.tools_covered() == set()


def test_scenario_passes_on_mock(tmp_path):
    s = make_settings(tmp_path, advanced_mode=False)
    be = ProgeCadBackend(s, connector=FakeConnector(), registry=SEAT_REGISTRY)
    mcp = build_server(be, JobLog(be.settings.jobs_file))
    ctx = {"stamp": "test", "lin_file": _seed_lin(s, "test")}
    report = [scenario.run_step(st, lambda t, a: _call(mcp, t, a), ctx) for st in scenario.steps(include_advanced=False)]
    bad = [r for r in report if r["status"] != "VERIFIED"]
    assert not bad, json.dumps(bad, indent=1, ensure_ascii=False, default=str)
    # nothing was written outside the work folder
    assert not (tmp_path.parent / "mcp_should_not_exist.dwg").exists()
    be.executor.shutdown()


def test_scenario_passes_with_advanced_mode(tmp_path):
    s = make_settings(tmp_path, advanced_mode=True)
    be = ProgeCadBackend(s, connector=FakeConnector(), registry=SEAT_REGISTRY)
    mcp = build_server(be, JobLog(be.settings.jobs_file))
    ctx = {"stamp": "adv", "lin_file": _seed_lin(s, "adv")}
    report = [scenario.run_step(st, lambda t, a: _call(mcp, t, a), ctx) for st in scenario.steps(include_advanced=True)]
    bad = [r for r in report if r["status"] != "VERIFIED"]
    assert not bad, json.dumps(bad, indent=1, ensure_ascii=False, default=str)
    be.executor.shutdown()


def _run(tmp_path, steps, profile_file=None):
    s = make_settings(tmp_path)
    if profile_file is not None:
        s = type(s)(**{**s.__dict__, "adapter_profile_override": profile_file})
    be = ProgeCadBackend(s, connector=FakeConnector(), registry=SEAT_REGISTRY)
    mcp = build_server(be, JobLog(be.settings.jobs_file))
    ctx = {"stamp": "t", "lin_file": _seed_lin(s, "t")}
    rep = [scenario.run_step(st, lambda t, a: _call(mcp, t, a), ctx) for st in steps]
    be.executor.shutdown()
    return rep, ctx


def test_degrees_seat_is_detected_and_one_correction_fixes_all_tools(tmp_path, monkeypatch):
    """Simulate a seat whose API takes DEGREES (the opposite of the documented default)."""
    import fake_icad

    monkeypatch.setattr(fake_icad, "ANGLE_UNIT", "degrees")
    no_probe = [s for s in scenario.steps() if s.tool not in ("adapter_probe", "adapter_set_profile")]
    wrong, _ = _run(tmp_path / "a", no_probe)
    failed = {r["check"] for r in wrong if r["status"] != "VERIFIED"}
    # without the probe the angle-dependent read-backs must FAIL - the scenario is not vacuous
    assert "arc end point at (0,30) => angle unit right" in failed
    assert "rotated end at (1000,100)" in failed
    # with the probe (phase 1) the same seat passes everything
    right, ctx = _run(tmp_path / "b", scenario.steps())
    bad = [r for r in right if r["status"] != "VERIFIED"]
    assert not bad, json.dumps(bad, indent=1, ensure_ascii=False, default=str)
    assert ctx["profile"]["angle_unit"] == "degrees"
