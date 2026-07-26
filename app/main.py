"""FastAPI application that serves the REST API *and* the MCP endpoint.

Two things here are easy to get wrong, and both are the reason this file exists:

1. **The session manager needs a lifespan.** `mcp.streamable_http_app()` returns
   a Starlette app whose own lifespan starts the StreamableHTTP session manager —
   but Starlette does not run the lifespan of a *mounted* sub-app. So the parent
   app has to run `mcp.session_manager.run()` itself. Skip this and every request
   to /mcp fails with "Task group is not initialized".
2. **Who owns the path matters.** The FastMCP instance is built with
   `streamable_http_path="/mcp"` and mounted here at `"/"`, so `POST /mcp` is
   served directly. Mounting at `"/mcp"` with an inner path of `"/"` composes to
   the same URL but answers `POST /mcp` with a 307 to `/mcp/`.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI

from app import rest
from app.config import Settings, get_settings
from app.mcp_server import build_mcp
from app.store import TaskStore


def create_app(settings: Settings | None = None, store: TaskStore | None = None) -> FastAPI:
    settings = settings or get_settings()
    store = store if store is not None else TaskStore()
    mcp = build_mcp(store, settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Everything inside this `async with` block is the window during which
        # /mcp can accept traffic.
        async with mcp.session_manager.run():
            yield

    app = FastAPI(
        title="MCP + FastAPI lab",
        version="0.1.0",
        summary="One store, two front doors: a REST API and an MCP server.",
        lifespan=lifespan,
    )

    # Anything reachable via `request.app.state` is shared by both façades.
    app.state.store = store
    app.state.mcp = mcp
    app.state.settings = settings

    app.include_router(rest.router)

    @app.get("/healthz", tags=["meta"])
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/", tags=["meta"])
    async def index() -> dict[str, object]:
        """Map of the app — handy when you have forgotten which path is which."""
        return {
            "rest_api": "/api/tasks",
            "openapi_docs": "/docs",
            "mcp_endpoint": settings.mcp_mount_path,
            "mcp_transport": "streamable-http",
            "mcp_stateless": settings.stateless_http,
            "mcp_json_response": settings.json_response,
        }

    # Mount last, and mind the order: Starlette matches routes in registration
    # order, so every FastAPI route above wins over this catch-all. The cost of
    # mounting at "/" is that unmatched paths get the sub-app's plain-text 404
    # instead of FastAPI's JSON one.
    app.mount("/", mcp.streamable_http_app())

    return app


app = create_app()
