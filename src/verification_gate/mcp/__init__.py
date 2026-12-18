"""MCP server integration (optional extra).

Importing this package does not import the optional ``mcp`` dependency; access
``create_server`` or ``main`` lazily via ``verification_gate.mcp.server``.
"""

from __future__ import annotations

from typing import Any

__all__ = ["create_server", "main"]


def __getattr__(name: str) -> Any:
    if name in __all__:
        from . import server

        return getattr(server, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
