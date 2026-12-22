"""MCP stdio smoke test: start the real server as a subprocess and talk MCP to it.

    python scripts/smoke_mcp.py            # protocol + discovery only (safe anywhere)
    python scripts/smoke_mcp.py --draw     # also drawing_new + a line + close (needs running progeCAD)

Uses the real COM discovery on the current PC. It never launches progeCAD (launch stays
disabled unless the caller's environment sets PROGECAD_MCP_ALLOW_LAUNCH=1) and it
uses a throw-away work folder, so it writes nothing into the project or any drawing.
Exit code 0 = all checks passed.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]


def payload(res) -> dict:
    return json.loads(res.content[0].text)


async def main(draw: bool) -> int:
    work = tempfile.mkdtemp(prefix="progecad_mcp_smoke_")
    env = dict(os.environ, PROGECAD_MCP_WORKDIR=work, PYTHONPATH=str(ROOT / "src"))
    params = StdioServerParameters(command=sys.executable, args=["-m", "progecad_mcp"], env=env, cwd=str(ROOT))
    failures: list[str] = []
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            init = await s.initialize()
            print(f"server: {init.serverInfo.name} {init.serverInfo.version}")
            tools = (await s.list_tools()).tools
            print(f"tools: {len(tools)}")
            if len(tools) < 30:
                failures.append("expected >= 30 tools")
            st = payload(await s.call_tool("system_status", {}))
            res = st.get("result") or {}
            sel = (res.get("discovery") or {}).get("selected")
            print("selected:", json.dumps(sel))
            print("edition:", json.dumps((res.get("discovery") or {}).get("edition")))
            print("running:", res.get("running"), "| application:", json.dumps(res.get("application")))
            print("job:", json.dumps(st.get("job"), ensure_ascii=False))
            if not st.get("ok"):
                failures.append(f"system_status failed: {st.get('error')}")
            if res.get("autocad_fallback") is not False:
                failures.append("autocad_fallback must be False")
            bad = payload(await s.call_tool("entity_create_line", {"start": [0, 0], "end": [1, 1]}))
            print("write without binding ->", bad.get("error", {}).get("kind"))
            if bad.get("ok") or bad["error"]["kind"] not in {"no_bound_document", "cad_not_running", "cad_not_installed"}:
                failures.append("unbound write was not refused")
            if draw:
                if not res.get("running"):
                    failures.append("--draw needs progeCAD running")
                else:
                    n = payload(await s.call_tool("drawing_new", {}))
                    print("drawing_new:", n.get("ok"), n.get("result", n.get("error")))
                    l = payload(await s.call_tool("entity_create_line", {"start": [0, 0], "end": [100, 50], "layer": "MCP_Smoke"}))
                    print("line:", l.get("ok"), l.get("result", l.get("error")))
                    c = payload(await s.call_tool("drawing_close", {}))
                    print("close (no save):", c.get("ok"), c.get("result", c.get("error")))
                    if not (n.get("ok") and l.get("ok") and c.get("ok")):
                        failures.append("draw round failed")
            jobs = payload(await s.call_tool("jobs_recent", {"limit": 10}))
            print("jobs recorded:", len(jobs["result"]["jobs"]), "->", jobs["result"]["jobs_file"])
    print("RESULT:", "PASS" if not failures else "FAIL " + "; ".join(failures))
    return 0 if not failures else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--draw", action="store_true")
    sys.exit(asyncio.run(main(ap.parse_args().draw)))
