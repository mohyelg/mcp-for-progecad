import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from fake_icad import Application, FakeConnector  # noqa: E402

from progecad_mcp.backend import ProgeCadBackend  # noqa: E402
from progecad_mcp.config import Settings  # noqa: E402
from progecad_mcp.discovery import StaticRegistry  # noqa: E402

CLSID = "{314AC707-0C11-4B4C-8CB1-564B3EE6BE5F}"
ACAD_CLSID = "{AAAAAAAA-0000-0000-0000-000000000000}"
PCAD_EXE = r"C:\Program Files\PSOFT\progeCAD 2026 Professional ITA\pcad.exe"

# A typical seat with AutoCAD and progeCAD both installed.
SEAT_REGISTRY = StaticRegistry(
    {
        "Icad.Application": {"curver": "Icad.Application.26.0.x64"},
        "Icad.Application.26.0.x64": {"clsid": CLSID},
        "progeCAD.dwg.drawing.26.PRO.ITA.x64": {},
        "AutoCAD.Application": {"clsid": ACAD_CLSID},
    },
    {CLSID: PCAD_EXE, ACAD_CLSID: r"C:\Program Files\Autodesk\AutoCAD 2026\acad.exe"},
)


def make_settings(tmp_path: Path, allow_launch=False, progid=None, advanced_mode=False) -> Settings:
    return Settings(workdir=tmp_path / "work", allow_launch=allow_launch, progid=progid,
                    call_timeout_s=10, launch_timeout_s=5, launch_visible=True, advanced_mode=advanced_mode)


@pytest.fixture
def app():
    return Application()


@pytest.fixture
def connector(app):
    return FakeConnector(app)


@pytest.fixture
def backend(tmp_path, connector):
    be = ProgeCadBackend(make_settings(tmp_path), connector=connector, registry=SEAT_REGISTRY)
    yield be
    be.executor.shutdown()
