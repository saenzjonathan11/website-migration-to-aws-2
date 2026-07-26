"""Settings for the lab app.

Read from the environment so you can flip transport behaviour without editing
code — see `.env.example` for the full list.
"""

from __future__ import annotations

import os
from dataclasses import dataclass


def _flag(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    """Everything the app needs to know at startup."""

    # Shown to MCP clients during the `initialize` handshake.
    server_name: str = "aws-migration-tracker"

    # Where the MCP endpoint is mounted inside the FastAPI app.
    mcp_mount_path: str = "/mcp"

    # Stateless mode skips the `Mcp-Session-Id` handshake: every request is
    # independent, which is what you want behind a load balancer with no sticky
    # sessions. Stateful (the default) is closer to the spec's happy path and
    # supports server-initiated messages on the GET stream. Measured cost of
    # stateless: progress notifications are not delivered at all.
    stateless_http: bool = False

    # When True the endpoint replies with a single `application/json` body
    # instead of an SSE stream. Easier to poke at with curl; measured cost is
    # that `ctx.info()` log messages stop being delivered (progress still is).
    # See docs/02-transports.md for the full delivery table.
    json_response: bool = False


def get_settings() -> Settings:
    return Settings(
        server_name=os.getenv("MCP_SERVER_NAME", "aws-migration-tracker"),
        mcp_mount_path=os.getenv("MCP_MOUNT_PATH", "/mcp"),
        stateless_http=_flag("MCP_STATELESS_HTTP", False),
        json_response=_flag("MCP_JSON_RESPONSE", False),
    )
