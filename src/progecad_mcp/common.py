"""Shared argument validation and the Binding record (no COM here)."""

from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass, field
from typing import Any

from .errors import CadError

LAYER_NAME_FORBIDDEN = re.compile(r'[<>/\\":;?*|=`,]')
HANDLE_RE = re.compile(r"[0-9A-Fa-f]{1,16}")
MAX_ENTITIES_LISTED = 2000

Pt = tuple[float, float, float]


@dataclass
class Binding:
    doc: Any
    doc_id: str
    name: str
    full_name: str
    origin: str  # "created" | "opened" | "reopened" | "inspected"
    writable: bool
    bound_at: float = field(default_factory=time.time)
    writes: int = 0

    def describe(self) -> dict:
        return {
            "document_id": self.doc_id,
            "name": self.name,
            "full_name": self.full_name or None,
            "origin": self.origin,
            "writable": self.writable,
            "writes": self.writes,
        }


def num(v: Any, what: str) -> float:
    if isinstance(v, bool):
        raise CadError("invalid_argument", f"{what} must be a number, got {v!r}")
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise CadError("invalid_argument", f"{what} must be a number, got {v!r}") from None
    if math.isnan(f) or math.isinf(f):
        raise CadError("invalid_argument", f"{what} must be finite")
    return f


def pt(p: Any, what: str) -> Pt:
    if isinstance(p, dict):
        p = [p.get("x"), p.get("y"), p.get("z", 0.0)]
    if not isinstance(p, (list, tuple)) or len(p) not in (2, 3):
        raise CadError("invalid_argument", f"{what} must be [x, y] or [x, y, z], got {p!r}")
    x, y = num(p[0], f"{what}.x"), num(p[1], f"{what}.y")
    z = num(p[2], f"{what}.z") if len(p) == 3 else 0.0
    return x, y, z


def positive(v: Any, what: str) -> float:
    f = num(v, what)
    if f <= 0:
        raise CadError("invalid_argument", f"{what} must be > 0")
    return f


def integer(v: Any, what: str, lo: int, hi: int) -> int:
    try:
        i = int(v)
    except (TypeError, ValueError):
        raise CadError("invalid_argument", f"{what} must be an integer") from None
    if isinstance(v, float) and v != i:
        raise CadError("invalid_argument", f"{what} must be an integer")
    if not lo <= i <= hi:
        raise CadError("invalid_argument", f"{what} must be in {lo}..{hi}")
    return i


def color_index(v: Any) -> int:
    try:
        i = int(v)
    except (TypeError, ValueError):
        raise CadError("invalid_argument", f"color must be an ACI index 0..256, got {v!r}") from None
    if not 0 <= i <= 256:
        raise CadError("invalid_argument", "color must be an ACI index 0..256 (0=ByBlock, 256=ByLayer)")
    return i


def validate_layer_name(name: Any) -> str:
    return validate_table_name(name, "layer")


def validate_table_name(name: Any, what: str) -> str:
    if not isinstance(name, str) or not name.strip():
        raise CadError("invalid_argument", f"{what} name must be a non-empty string")
    name = name.strip()
    if len(name) > 255 or LAYER_NAME_FORBIDDEN.search(name):
        raise CadError("invalid_argument", f"{what} name {name!r} contains characters DWG does not allow (<>/\\\":;?*|=`,)")
    return name


def handle(h: Any) -> str:
    if not isinstance(h, str) or not HANDLE_RE.fullmatch(h):
        raise CadError("invalid_argument", f"handle must be a hex string, got {h!r}")
    return h.upper()


def handles(hs: Any, what: str = "handles", max_n: int = 1000) -> list[str]:
    if not isinstance(hs, (list, tuple)) or not hs:
        raise CadError("invalid_argument", f"{what} must be a non-empty list of handles")
    if len(hs) > max_n:
        raise CadError("invalid_argument", f"at most {max_n} {what}")
    return [handle(h) for h in hs]


def text_value(t: Any, what: str = "text") -> str:
    if not isinstance(t, str) or t == "":
        raise CadError("invalid_argument", f"{what} must be a non-empty string")
    return t
