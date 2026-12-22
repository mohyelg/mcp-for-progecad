"""Declarative MCP tool registration for backend methods.

``@tool`` marks a backend method as an MCP tool; ``server.build_server``
registers every marked method with the method's own signature and docstring,
wrapped in the common ``run`` envelope (job record, typed errors). The
hand-written tools in server.py stay as they are; new packs only need the
decorator.
"""

from __future__ import annotations

from typing import Any, Callable

TOOL_ATTR = "_mcp_tool"


def tool(name: str | None = None, *, advanced: bool = False, category: str = "core") -> Callable[[Callable], Callable]:
    def deco(fn: Callable) -> Callable:
        setattr(fn, TOOL_ATTR, {"name": name or fn.__name__, "advanced": advanced, "category": category})
        return fn

    return deco


def marked_tools(cls: type) -> dict[str, tuple[str, dict]]:
    """{tool_name: (method_name, meta)} for every @tool method on ``cls`` (MRO order)."""
    out: dict[str, tuple[str, dict]] = {}
    for klass in reversed(cls.__mro__):
        for attr, val in vars(klass).items():
            meta: Any = getattr(val, TOOL_ATTR, None)
            if meta:
                out[meta["name"]] = (attr, meta)
    return out
