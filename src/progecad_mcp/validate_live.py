"""Disposable-drawing LIVE validation on a licensed progeCAD seat - one run checks
the core API assumptions first, then every MCP tool.

    progecad-mcp validate                    # progeCAD already running
    progecad-mcp validate --launch           # let the server start progeCAD
    progecad-mcp validate --persist-profile  # also keep the measured profile

From a source checkout, ``python scripts/validate_live.py`` does the same.

It talks MCP over stdio to the real server, the same path a client uses.

Phase 0 (preflight): discovery must select progeCAD (never AutoCAD), progeCAD
must be running (or --launch), and the names of drawings the user already
has open are recorded. They are never written to.

Phase 1 ("core"): ``adapter_probe(apply=true)`` measures every unverified
API assumption in its own scratch drawing, closed without saving. The
assumptions are point creation, point read-back, angle unit, colour
assignment, variant array form, hatch boundary call, Export file naming
and the PDF route. The probe applies the measured profile to the server
for the rest of the run.

Phase 2 ("tools"): runs ``progecad_mcp.scenario`` on a NEW drawing. Every
tool is called at least once, and geometry is read back from progeCAD and
compared. The run covers layers, creation, dimensions, hatches, the modify
operations, trim/extend/fillet/chamfer, blocks with attributes, layouts,
viewports, page setup, transactions (rollback and commit), batch, purge,
save/reopen, and DXF and PDF output. It ends with the refusals: overwrite,
outside the work folder, a read-only drawing, and saving inside a
transaction.

The mock test (tests/test_scenario.py) runs the same steps offline.

All files go to ``<work folder>/validation/<timestamp>/drawings``. The output is
``report.json`` and ``report.md`` in ``<work folder>/validation/<timestamp>``.

Each line in the report has one of these statuses:

* VERIFIED: ran on real progeCAD and the read-back matched.
* FAILED: an error, or a read-back mismatch.
* UNSUPPORTED: progeCAD refused the ActiveX member.
* SKIPPED: an earlier step this one depends on failed.

Nothing is mocked here.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import sys
import time
from datetime import datetime
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from . import scenario
from .config import load

PACKAGE_PARENT = Path(__file__).resolve().parents[1]
MOCK_SERVER = PACKAGE_PARENT.parent / "tests" / "mock_server.py"  # only in a source checkout
PROFILE_KEEP = load().adapter_profile_path  # in the work folder; never a global config


class Report:
    def __init__(self) -> None:
        self.checks: list[dict] = []

    def add(self, rec: dict) -> dict:
        rec.setdefault("phase", "preflight")
        self.checks.append(rec)
        d = rec.get("detail")
        tail = "" if d is None else "  " + (d if isinstance(d, str) else json.dumps(d, ensure_ascii=False, default=str))[:300]
        line = f"[{rec['status']:11}] {rec['phase']:9} {rec['check']}{tail}"
        try:
            print(line)
        except UnicodeEncodeError:
            print(line.encode("ascii", errors="replace").decode("ascii"))
        return rec

    def simple(self, name: str, ok: bool, detail=None, phase: str = "preflight") -> bool:
        self.add({"check": name, "tool": None, "status": "VERIFIED" if ok else "FAILED", "detail": detail, "phase": phase})
        return ok


def _file_header(path: str, expect: tuple[bytes, ...]) -> tuple[bool, str]:
    try:
        head = Path(path).read_bytes()[:16]
    except OSError as exc:
        return False, str(exc)
    return any(head.startswith(e) for e in expect), repr(head[:8])


async def run(launch: bool, keep_open: bool, persist_profile: bool, stop_after_core: bool,
              mock: bool = False, advanced: bool = True, interactive: bool = False,
              resume_dir: str | None = None, pace_ms: int | None = None, reconnect_wait_s: float = 8.0) -> int:
    if resume_dir:
        work = Path(resume_dir).expanduser().resolve()
        state_file = work / "state.json"
        if not state_file.exists():
            print(f"Cannot resume: {state_file} not found")
            return 2
        saved_state = json.loads(state_file.read_text(encoding="utf-8"))
        stamp = saved_state["stamp"]
        start_index = int(saved_state["next_index"])
        prior_checks = list(saved_state.get("checks", []))
        prior_crashes = list(saved_state.get("crashes", []))
        ctx: dict = dict(saved_state.get("ctx", {"stamp": stamp}))
    else:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        work = load().workdir / ("validation-MOCK" if mock else "validation") / stamp
        work.mkdir(parents=True, exist_ok=True)
        start_index = 0
        prior_checks = []
        prior_crashes = []
        ctx = {"stamp": stamp}

    drawings = work / "drawings"
    drawings.mkdir(parents=True, exist_ok=True)
    lin_path = drawings / f"mcp_validation_{stamp}.lin"
    if not lin_path.exists():
        lin_path.write_text("*MCP_DASH,MCP Dashed __ __ __\nA,5,-2.5\n", encoding="utf-8")
    ctx["lin_file"] = lin_path.name

    eff_pace = (0 if mock else 30) if pace_ms is None else max(0, int(pace_ms))
    env = dict(os.environ, PROGECAD_MCP_WORKDIR=str(work), PYTHONPATH=str(PACKAGE_PARENT),
               PROGECAD_MCP_SHIPPED_PROFILE="0",
               PROGECAD_MCP_ADVANCED="1" if advanced else "0",
               PROGECAD_MCP_CALL_DELAY_MS=str(eff_pace))
    env.pop("PROGECAD_MCP_ADAPTER_PROFILE", None)  # start from documented defaults; the probe measures the rest
    if launch:
        env["PROGECAD_MCP_ALLOW_LAUNCH"] = "1"
    rep = Report()
    rep.checks.extend(prior_checks)
    plan_steps = scenario.steps(include_advanced=advanced, interactive=interactive)
    meta: dict = {"started": stamp, "MOCK": mock, "advanced_mode": advanced, "interactive": interactive,
                  "pace_ms": eff_pace, "resumed_from_index": start_index if resume_dir else None,
                  "host_os": platform.platform(), "python": sys.version.split()[0], "workdir": str(work),
                  "scenario_steps": len(plan_steps), "tools_covered": sorted(scenario.tools_covered()),
                  "crashes": prior_crashes}

    def save_checkpoint(next_idx: int) -> None:
        (work / "state.json").write_text(
            json.dumps({"stamp": stamp, "next_index": next_idx, "checks": rep.checks,
                        "crashes": meta["crashes"], "ctx": ctx}, indent=2, ensure_ascii=False, default=str),
            encoding="utf-8",
        )

    server_args = [str(MOCK_SERVER)] if mock else ["-m", "progecad_mcp"]
    params = StdioServerParameters(command=sys.executable, args=server_args, env=env, cwd=str(work))
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            tools = {t.name for t in (await s.list_tools()).tools}
            meta["server_tools"] = len(tools)
            uncovered = sorted(tools - scenario.tools_covered())
            rep.simple("scenario covers every server tool", not uncovered, uncovered or f"{len(tools)} tools")

            async def call(tool: str, args: dict | None = None) -> dict:
                res = await s.call_tool(tool, args or {})
                return json.loads(res.content[0].text)

            # ---------------------------------------------------------------- phase 0: preflight
            st = await call("system_status")
            if not st.get("ok"):
                rep.simple("system_status", False, st.get("error"))
                return finish(rep, meta, work)
            res = st["result"]
            sel = res["discovery"].get("selected") or {}
            rep.simple("discovery selects progeCAD (Icad.Application), never AutoCAD", bool(sel.get("is_progecad")), sel)
            if not res.get("running"):
                if not launch:
                    rep.simple("progeCAD running", False, "start progeCAD (dongle inserted) or pass --launch")
                    return finish(rep, meta, work)
                t0 = time.time()
                lr = await call("system_launch")
                meta["launch_seconds"] = round(time.time() - t0, 1)
                if not rep.simple("system_launch started progeCAD", bool(lr.get("ok")), lr.get("result") or lr.get("error")):
                    return finish(rep, meta, work)
                res = (await call("system_status"))["result"]
            meta["application"] = res.get("application")
            meta["documents_open_before"] = [d["name"] for d in res.get("documents") or []]

            # ---------------------------------------------------------------- phases 1 + 2
            core_failed = False
            if resume_dir and start_index > 0:
                # Re-apply persisted/probed profile and ensure a fresh bound drawing if needed
                if "profile" in ctx:
                    ch = {k: v for k, v in ctx["profile"].items() if k not in ("verified", "source")}
                    await call("adapter_set_profile", {"changes": ch, "verified": bool(ctx["profile"].get("verified"))})
                if "doc" in ctx:
                    dn = await call("drawing_new")
                    if dn.get("ok"):
                        ctx["doc"] = dn["result"]["bound"]["document_id"]

            for idx, step in enumerate(plan_steps):
                if idx < start_index:
                    continue
                if step.phase != "core" and stop_after_core and core_failed:
                    break
                args, skipped = scenario.prepare(step, ctx)
                if skipped is not None:
                    rep.add(skipped | {"phase": step.phase})
                    save_checkpoint(idx + 1)
                    continue
                if keep_open and step.tool == "drawing_close":
                    rep.add({"check": step.label, "tool": step.tool, "status": "SKIPPED", "detail": "--keep-open", "phase": step.phase})
                    save_checkpoint(idx + 1)
                    continue
                t0 = time.time()
                env_ = await call(step.tool, args)
                rec = scenario.evaluate(step, env_, ctx)
                rec["ms"] = round((time.time() - t0) * 1000)
                rep.add(rec)
                if step.phase == "core" and rec["status"] != "VERIFIED":
                    core_failed = True
                if step.tool == "adapter_probe" and env_.get("ok"):
                    meta["probe"] = env_["result"]
                # Detect progeCAD crash/disconnect mid-run, record per-tool crash, wait for reconnect and recover
                err_kind = (env_.get("error") or {}).get("kind") if not env_.get("ok") else None
                if err_kind in ("document_gone", "cad_not_running") and not step.expect_error:
                    meta["crashes"].append({"index": idx, "tool": step.tool, "check": step.label,
                                            "error": env_.get("error"), "at": datetime.now().isoformat(timespec="seconds")})
                    save_checkpoint(idx + 1)
                    deadline = time.time() + max(0.0, reconnect_wait_s)
                    reconnected = False
                    while time.time() <= deadline:
                        st_chk = await call("system_status")
                        if st_chk.get("ok") and (st_chk.get("result") or {}).get("running"):
                            reconnected = True
                            break
                        await asyncio.sleep(1.0)
                    if reconnected:
                        dn = await call("drawing_new")
                        if dn.get("ok"):
                            ctx["doc"] = dn["result"]["bound"]["document_id"]
                save_checkpoint(idx + 1)

            # capture any automatic fallback switches that occurred during phase 2
            prof_end = await call("adapter_get_profile")
            if prof_end.get("ok"):
                meta["adapter_switches"] = prof_end["result"].get("switches", [])
                meta["final_profile"] = prof_end["result"].get("profile")

            # ---------------------------------------------------------------- file-level checks
            for key, label, magic in (("dwg", "saved file is a real DWG (AC10xx header)", (b"AC10",)),
                                      ("png", "bound-window screenshot is a real PNG", (b"\x89PNG",))):
                if key in ctx:
                    ok, head = _file_header(ctx[key], magic)
                    rep.simple(label, ok, head, phase="files")
            for suffix, label, magic in ((".dxf", "DXF output is text DXF (0/SECTION)", (b"  0", b"0\r\n", b"0\n", b"AutoCAD Binary DXF")),
                                         (".pdf", "PDF output is a real PDF (%PDF header)", (b"%PDF",))):
                f = drawings / f"mcp_validation_{stamp}{suffix}"
                if f.exists():
                    ok, head = _file_header(str(f), magic)
                    rep.simple(label, ok, head, phase="files")
            stray = [p.name for p in drawings.glob("*") if p.is_file() and not p.name.startswith((f"mcp_validation_{stamp}", "."))]
            meta["files_written"] = sorted(p.name for p in drawings.rglob("*") if p.is_file())
            rep.simple("only expected files written in the work folder", not stray, stray or meta["files_written"], phase="files")

            # ---------------------------------------------------------------- personal drawings untouched
            st2 = (await call("system_status")).get("result") or {}
            after = [d for d in st2.get("documents") or []]
            meta["documents_open_after"] = [d["name"] for d in after]
            if meta["documents_open_before"]:
                still = all(n in meta["documents_open_after"] for n in meta["documents_open_before"])
                rep.simple("user's drawings still open and never bound writable", still,
                           {"before": meta["documents_open_before"], "after": meta["documents_open_after"]}, phase="safety")

            # ---------------------------------------------------------------- optional: keep the measured profile
            probe = meta.get("probe") or {}
            if persist_profile and mock:
                rep.simple("persist adapter profile", False, "refused: a MOCK run never writes the real profile", phase="core")
            elif persist_profile:
                if core_failed or probe.get("undetermined"):
                    rep.simple("persist adapter profile", False, "not persisted: core phase incomplete", phase="core")
                else:
                    PROFILE_KEEP.parent.mkdir(parents=True, exist_ok=True)
                    prof = dict(probe["recommended"], verified=True,
                                source=f"live probe {stamp} on {json.dumps((meta.get('application') or {}).get('version'))}")
                    PROFILE_KEEP.write_text(json.dumps(prof, indent=2), encoding="utf-8")
                    rep.simple("persist adapter profile", True, str(PROFILE_KEEP), phase="core")

            jobs = await call("jobs_recent", {"limit": 500})
            meta["jobs_file"] = (jobs.get("result") or {}).get("jobs_file")
    return finish(rep, meta, work)


def finish(rep: Report, meta: dict, work: Path) -> int:
    counts: dict[str, int] = {}
    by_phase: dict[str, dict[str, int]] = {}
    for c in rep.checks:
        counts[c["status"]] = counts.get(c["status"], 0) + 1
        ph = by_phase.setdefault(c.get("phase", "?"), {})
        ph[c["status"]] = ph.get(c["status"], 0) + 1
    meta["counts"], meta["counts_by_phase"] = counts, by_phase
    tool_status: dict[str, str] = {}
    rank = {"FAILED": 3, "UNSUPPORTED": 2, "SKIPPED": 1, "VERIFIED": 0}
    for c in rep.checks:
        t = c.get("tool")
        if t and rank.get(c["status"], 0) >= rank.get(tool_status.get(t, "VERIFIED"), 0):
            tool_status[t] = c["status"]
    meta["tool_status"] = dict(sorted(tool_status.items()))
    (work / "report.json").write_text(json.dumps({"meta": meta, "checks": rep.checks}, indent=2, ensure_ascii=False, default=str),
                                      encoding="utf-8")
    probe = meta.get("probe") or {}
    title = "MOCK self-test of validate_live.py (NOT a live result)" if meta.get("MOCK") else "progeCAD MCP live validation"
    lines = [f"# {title} {meta['started']}", "",
             f"- progeCAD: {json.dumps(meta.get('application'), ensure_ascii=False)}",
             f"- counts: {counts}", f"- by phase: {by_phase}", "",
             "## Phase 1 - API assumptions (adapter_probe)", ""]
    if probe:
        lines += ["| assumption | measured | default |", "|---|---|---|"]
        from .adapter import ASSUMPTIONS

        for k, spec in ASSUMPTIONS.items():
            got = probe.get("recommended", {}).get(k, "UNDETERMINED")
            lines.append(f"| {k} | {got}{' (differs!)' if got != spec['default'] else ''} | {spec['default']} |")
        if probe.get("undetermined"):
            lines += ["", f"**Undetermined:** {probe['undetermined']} - see report.json `meta.probe.results`."]
    else:
        lines.append("Probe did not run - see the checks below.")
    if meta.get("adapter_switches"):
        lines += ["", "## Automatic fallback switches during phase 2", "", "| assumption | from | to |", "|---|---|---|"]
        lines += [f"| {sw['assumption']} | {sw['from']} | {sw['to']} |" for sw in meta["adapter_switches"]]
    if meta.get("crashes"):
        lines += ["", "## Recorded progeCAD crashes / disconnects", "", "| index | tool | check | at |", "|---|---|---|---|"]
        lines += [f"| {cr['index']} | {cr['tool']} | {cr['check']} | {cr['at']} |" for cr in meta["crashes"]]
    lines += ["", "## Per-tool status (worst outcome)", "", "| tool | status |", "|---|---|"]
    lines += [f"| {t} | {st} |" for t, st in meta["tool_status"].items()]
    lines += ["", "## All checks", "", "| phase | status | check | ms |", "|---|---|---|---|"]
    lines += [f"| {c.get('phase')} | {c['status']} | {c['check']} | {c.get('ms', '')} |" for c in rep.checks]
    (work / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\nreport: {work / 'report.md'}")
    print(f"json:   {work / 'report.json'}")
    print("counts:", counts)
    return 0 if counts.get("FAILED", 0) == 0 and counts.get("VERIFIED", 0) > 0 else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="progecad-mcp validate", description=__doc__.split("\n")[0])
    ap.add_argument("--launch", action="store_true", help="allow the server to start progeCAD")
    ap.add_argument("--keep-open", action="store_true", help="leave the validation drawing open for visual inspection")
    ap.add_argument("--persist-profile", action="store_true",
                    help=f"write the measured adapter profile to {PROFILE_KEEP} (only if phase 1 fully verified)")
    ap.add_argument("--mock-server", action="store_true",
                    help="self-test this script against tests/mock_server.py (results are MOCK, written to validation-MOCK in the work folder)")
    ap.add_argument("--stop-after-core", action="store_true", help="do not run phase 2 if any phase-1 check failed")
    ap.add_argument("--no-advanced", action="store_true", help="disable advanced mode (SendCommand/LISP) during validation")
    ap.add_argument("--interactive", action="store_true", help="prompt for real clicks on user_pick_point/user_select (default checks timeout)")
    ap.add_argument("--resume", metavar="DIR", help="resume an interrupted validation run from DIR/state.json")
    ap.add_argument("--pace-ms", type=int, default=None, help="delay in ms between COM calls (default: 30 live, 0 mock)")
    ap.add_argument("--reconnect-wait", type=float, default=8.0, help="seconds to wait for a restarted progeCAD after a crash")
    a = ap.parse_args(argv)
    if a.mock_server and not MOCK_SERVER.is_file():
        ap.error("--mock-server needs a source checkout (tests/mock_server.py)")
    return asyncio.run(run(a.launch, a.keep_open, a.persist_profile, a.stop_after_core, a.mock_server,
                             advanced=not a.no_advanced, interactive=a.interactive,
                             resume_dir=a.resume, pace_ms=a.pace_ms, reconnect_wait_s=a.reconnect_wait))


if __name__ == "__main__":
    sys.exit(main())
