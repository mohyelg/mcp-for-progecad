"""docs/COVERAGE.md must account for every U-C4N tool and reference only real tools here."""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_coverage_map_is_complete_and_consistent(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("coverage_map", ROOT / "scripts" / "coverage_map.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "ROOT", tmp_path)  # write the doc into tmp, read sources from the repo
    (tmp_path / "docs").mkdir()
    (tmp_path / "src" / "progecad_mcp").mkdir(parents=True)
    (tmp_path / "src" / "progecad_mcp" / "server.py").write_text(
        (ROOT / "src" / "progecad_mcp" / "server.py").read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["x", str(ROOT / "docs" / "ucan_tools.txt")])
    assert mod.main() == 0
    out = (tmp_path / "docs" / "COVERAGE.md").read_text(encoding="utf-8")
    assert out == (ROOT / "docs" / "COVERAGE.md").read_text(encoding="utf-8"), "docs/COVERAGE.md is stale: rerun scripts/coverage_map.py"
