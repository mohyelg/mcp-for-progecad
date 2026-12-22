"""Dashboard-friendly job metadata.

Every tool call becomes one job record (schema ``progecad-mcp.job/1``),
appended as one JSON line to ``<workdir>/jobs/jobs.jsonl`` and returned in the
tool result under ``job``. A dashboard can tail the file or call
``jobs_recent``. Records never contain drawing content, only ids, counts,
timings, and the bound file path (which is always inside the work folder or
a read-only reference to a user drawing's name).
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA = "progecad-mcp.job/1"
_MAX_ARG_LEN = 200


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _sanitize(args: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in args.items():
        if isinstance(v, str) and len(v) > _MAX_ARG_LEN:
            v = v[:_MAX_ARG_LEN] + "…"
        elif isinstance(v, (list, tuple)) and len(v) > 50:
            v = f"<{len(v)} items>"
        out[k] = v
    return out


class JobLog:
    def __init__(self, path: Path | None, session_id: str | None = None, keep: int = 200) -> None:
        self.path = path
        self.session_id = session_id or uuid.uuid4().hex[:12]
        self._recent: deque[dict[str, Any]] = deque(maxlen=keep)
        self._lock = threading.Lock()

    def start(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        return {
            "schema": SCHEMA,
            "job_id": uuid.uuid4().hex,
            "session_id": self.session_id,
            "pid": os.getpid(),
            "tool": tool,
            "args": _sanitize(args),
            "started_at": _now(),
            "_t0": time.perf_counter(),
            "status": "running",
        }

    def finish(self, job: dict[str, Any], *, status: str, error: dict | None = None, target: dict | None = None,
               metrics: dict | None = None) -> dict[str, Any]:
        job = dict(job)
        t0 = job.pop("_t0")
        job.update(
            status=status,
            finished_at=_now(),
            duration_ms=round((time.perf_counter() - t0) * 1000, 1),
        )
        if error:
            job["error_kind"] = error.get("kind")
            job["error_message"] = error.get("message")
        if target:
            job["target"] = target
        if metrics:
            job["metrics"] = metrics
        with self._lock:
            self._recent.append(job)
            if self.path is not None:
                try:
                    self.path.parent.mkdir(parents=True, exist_ok=True)
                    with self.path.open("a", encoding="utf-8") as fh:
                        fh.write(json.dumps(job, ensure_ascii=False) + "\n")
                except OSError:
                    job["log_write_failed"] = True
        return job

    def recent(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._recent)
        return items[-limit:]
