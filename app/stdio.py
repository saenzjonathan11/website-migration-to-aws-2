"""Serve the *same* MCP server over stdio instead of HTTP.

Transport is a deployment detail, not a property of your server: the tools,
resources and prompts in `app.mcp_server` are untouched. stdio is what desktop
clients launch as a subprocess; streamable HTTP is what you deploy remotely.

    python -m app.stdio

Nothing will appear to happen — the process is waiting for JSON-RPC on stdin.
That is correct. Never `print()` to stdout in a stdio server: stdout *is* the
protocol channel, and stray output corrupts the stream. Log to stderr.
"""

from __future__ import annotations

from app.config import get_settings
from app.mcp_server import build_mcp
from app.store import TaskStore


# Built at import time and exposed at module level so the SDK's dev tooling can
# find it by name: `mcp dev app/stdio.py:mcp`, `mcp install app/stdio.py:mcp`.
mcp = build_mcp(TaskStore(), get_settings())


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
