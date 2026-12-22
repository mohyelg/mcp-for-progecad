"""stdio MCP server backed by the MOCK (tests/fake_icad.py) - for self-testing
scripts/validate_live.py offline (``--mock-server``). Never touches COM."""

import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from conftest import SEAT_REGISTRY  # noqa: E402
from fake_icad import FakeConnector  # noqa: E402

from progecad_mcp import config  # noqa: E402
from progecad_mcp.backend import ProgeCadBackend  # noqa: E402
from progecad_mcp.jobs import JobLog  # noqa: E402
from progecad_mcp.server import build_server  # noqa: E402

if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    be = ProgeCadBackend(config.load(), connector=FakeConnector(), registry=SEAT_REGISTRY)
    build_server(be, JobLog(be.settings.jobs_file)).run("stdio")
