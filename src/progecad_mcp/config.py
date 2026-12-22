"""Runtime configuration from environment variables only.

Nothing here reads or writes a global config file; the server keeps all its
state (saved drawings, job log) under ``PROGECAD_MCP_WORKDIR``.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

SHIPPED_PROFILE = Path(__file__).with_name("default_adapter_profile.json")


def default_workdir() -> Path:
    """%LOCALAPPDATA%\\progecad-mcp (per user, outside any drawing folder)."""
    base = os.environ.get("LOCALAPPDATA")
    return Path(base) / "progecad-mcp" if base else Path.home() / ".progecad-mcp"


def _flag(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on", "si", "sì"}


@dataclass(frozen=True)
class Settings:
    workdir: Path
    allow_launch: bool
    progid: str | None  # explicit Icad ProgID override (must still be progeCAD)
    call_timeout_s: float
    launch_timeout_s: float
    launch_visible: bool
    adapter_profile_override: Path | None = None
    advanced_mode: bool = False
    call_delay_ms: int = 0
    use_shipped_profile: bool = False  # start from default_adapter_profile.json when this PC has no profile yet

    @property
    def adapter_profile_path(self) -> Path:
        """Where the measured adapter profile lives (inside the work folder by default)."""
        return self.adapter_profile_override or (self.workdir / "adapter_profile.json")

    @property
    def drawings_dir(self) -> Path:
        return self.workdir / "drawings"

    @property
    def jobs_file(self) -> Path:
        return self.workdir / "jobs" / "jobs.jsonl"


def load() -> Settings:
    wd = os.environ.get("PROGECAD_MCP_WORKDIR")
    return Settings(
        workdir=Path(wd).expanduser().resolve() if wd else default_workdir(),
        allow_launch=_flag("PROGECAD_MCP_ALLOW_LAUNCH"),
        progid=os.environ.get("PROGECAD_MCP_PROGID") or None,
        call_timeout_s=float(os.environ.get("PROGECAD_MCP_CALL_TIMEOUT", "60")),
        launch_timeout_s=float(os.environ.get("PROGECAD_MCP_LAUNCH_TIMEOUT", "120")),
        launch_visible=_flag("PROGECAD_MCP_LAUNCH_VISIBLE", True),
        adapter_profile_override=Path(os.environ["PROGECAD_MCP_ADAPTER_PROFILE"]).expanduser().resolve()
        if os.environ.get("PROGECAD_MCP_ADAPTER_PROFILE") else None,
        advanced_mode=_flag("PROGECAD_MCP_ADVANCED", False),
        call_delay_ms=max(0, int(os.environ.get("PROGECAD_MCP_CALL_DELAY_MS", "0"))),
        use_shipped_profile=_flag("PROGECAD_MCP_SHIPPED_PROFILE", True),
    )
