"""Shared fixtures.

Three ways to exercise the code, cheapest first:

* `store`      — call the domain layer directly.
* `client`     — drive the REST API in-process over ASGI (no sockets).
* `live_url`   — run a real uvicorn server so a real MCP client can connect.
"""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import AsyncIterator, Iterator

import pytest
import uvicorn
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.main import create_app
from app.mcp_server import build_mcp
from app.store import TaskStore


@pytest.fixture
def settings() -> Settings:
    return Settings()


@pytest.fixture
def store() -> TaskStore:
    """A fresh seeded store per test, so mutations never leak between tests."""
    return TaskStore()


@pytest.fixture
def mcp(store: TaskStore, settings: Settings):
    return build_mcp(store, settings)


@pytest.fixture
def app(store: TaskStore, settings: Settings) -> FastAPI:
    return create_app(settings=settings, store=store)


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    # ASGITransport skips the network *and* the lifespan. That is fine for the
    # REST routes; the MCP endpoint needs the lifespan, so those tests use
    # `live_url` instead.
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class _ThreadedServer(uvicorn.Server):
    def install_signal_handlers(self) -> None:  # pragma: no cover - test plumbing
        """Signal handlers only work on the main thread; we run off-thread."""


@pytest.fixture
def live_url(app: FastAPI) -> Iterator[str]:
    """Serve `app` on a background thread and yield its base URL."""
    port = _free_port()
    server = _ThreadedServer(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    deadline = time.monotonic() + 10
    while not server.started:
        if time.monotonic() > deadline:  # pragma: no cover - startup failure
            server.should_exit = True
            raise RuntimeError("uvicorn did not start in time")
        time.sleep(0.02)

    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)
