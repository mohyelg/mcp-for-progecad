"""Write-path policy: the server writes only inside its own work folder.

A drawing may be saved only (a) inside ``drawings_dir`` and (b) either to a
new file or over a file this server itself produced earlier (tracked in a
manifest next to the drawings). That makes it impossible for a tool call to
overwrite a personal drawing, even one that a user copied into the folder.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from .errors import CadError

ALLOWED_SUFFIXES = {".dwg", ".dxf"}
_MANIFEST = ".progecad_mcp_manifest.json"


class PathPolicy:
    def __init__(self, drawings_dir: Path) -> None:
        self.root = drawings_dir.resolve()
        self._lock = threading.Lock()

    # -- manifest ---------------------------------------------------------
    def _manifest_path(self) -> Path:
        return self.root / _MANIFEST

    def _load(self) -> set[str]:
        try:
            return set(json.loads(self._manifest_path().read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return set()

    def record_produced(self, path: Path) -> None:
        with self._lock:
            items = self._load()
            items.add(os.path.normcase(str(path.resolve())))
            self.root.mkdir(parents=True, exist_ok=True)
            tmp = self._manifest_path().with_suffix(".tmp")
            tmp.write_text(json.dumps(sorted(items), indent=1), encoding="utf-8")
            os.replace(tmp, self._manifest_path())

    def produced_by_us(self, path: Path) -> bool:
        return os.path.normcase(str(path.resolve())) in self._load()

    # -- checks -------------------------------------------------------------
    def inside(self, path: Path) -> bool:
        try:
            path.resolve().relative_to(self.root)
            return True
        except ValueError:
            return False

    def resolve_target(self, name_or_path: str, *, for_write: bool, overwrite: bool = False,
                       suffixes: set[str] | None = None) -> Path:
        """Turn a client-supplied name into an absolute path inside the root.

        Bare names (``prova.dwg``) are placed in the root. Absolute paths are
        accepted only when they already point inside it.
        """
        if not name_or_path or not str(name_or_path).strip():
            raise CadError("invalid_argument", "A file name is required.")
        raw = Path(str(name_or_path).strip())
        path = raw if raw.is_absolute() else self.root / raw
        path = path.resolve()
        if not self.inside(path):
            raise CadError("path_outside_workdir", path=str(path), workdir=str(self.root))
        allowed = suffixes or ALLOWED_SUFFIXES
        if path.suffix.lower() not in allowed:
            raise CadError("invalid_argument", f"Only {sorted(allowed)} files are handled here.", path=str(path))
        if for_write and path.exists():
            if not self.produced_by_us(path):
                raise CadError("file_exists", path=str(path))
            if not overwrite:
                raise CadError("file_exists", "File exists (produced by this server); pass overwrite=true to replace it.", path=str(path))
        if not for_write and not path.exists():
            raise CadError("file_not_found", path=str(path))
        return path
