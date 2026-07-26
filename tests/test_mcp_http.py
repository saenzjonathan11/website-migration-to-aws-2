"""End-to-end tests: a real MCP client talking to a real uvicorn server.

This is the layer that catches the mistakes the in-process tests cannot — a
missing lifespan, a double-prefixed mount path, notifications that never leave
the server. It is also where `ctx.info()` / `ctx.report_progress()` work at all,
because they need a live session to send to.
"""

from __future__ import annotations

import asyncio
import json
import time

import pytest
from httpx import AsyncClient
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import McpError
from mcp.types import LoggingMessageNotificationParams
from pydantic import AnyUrl


async def test_rest_and_mcp_share_one_origin(live_url: str) -> None:
    async with AsyncClient(base_url=live_url) as http:
        assert (await http.get("/healthz")).status_code == 200
        # The mount must not shadow the REST routes.
        assert (await http.get("/api/tasks")).status_code == 200
        # A GET without the MCP headers is rejected by the transport, but the
        # route exists — a 404 here would mean the mount path is wrong.
        assert (await http.get("/mcp")).status_code != 404


async def test_post_to_mcp_is_not_redirected(live_url: str) -> None:
    """Guards the mount layout: `POST /mcp` must be served, not 307'd to `/mcp/`.

    httpx does not follow redirects by default, which is exactly the behaviour of
    a hand-rolled client — so this test fails loudly if the mount is inverted.
    """
    handshake = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "0"},
        },
    }
    async with AsyncClient(base_url=live_url) as http:
        response = await http.post(
            "/mcp",
            json=handshake,
            headers={"Accept": "application/json, text/event-stream"},
        )
    assert response.status_code == 200, response.text


async def test_handshake_advertises_the_server(live_url: str) -> None:
    async with streamable_http_client(f"{live_url}/mcp") as (read, write, _):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            assert init.serverInfo.name == "aws-migration-tracker"
            assert "migrating a website to AWS" in (init.instructions or "")
            assert init.capabilities.tools is not None
            assert init.capabilities.resources is not None
            assert init.capabilities.prompts is not None


async def test_full_tool_roundtrip_over_http(live_url: str) -> None:
    async with streamable_http_client(f"{live_url}/mcp") as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()

            names = {t.name for t in (await session.list_tools()).tools}
            assert "readiness_check" in names

            created = await session.call_tool(
                "create_task", {"title": "Attach WAF to the ALB", "tags": ["security"]}
            )
            assert created.isError is False
            task = created.structuredContent
            assert task["title"] == "Attach WAF to the ALB"

            # Text content is what a client without schema support renders.
            assert json.loads(created.content[0].text)["id"] == task["id"]

            fetched = await session.call_tool("get_task", {"task_id": task["id"]})
            assert fetched.structuredContent["id"] == task["id"]


async def test_tool_error_is_reported_in_band(live_url: str) -> None:
    """A failing tool sets isError; it must not tear down the session."""
    async with streamable_http_client(f"{live_url}/mcp") as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()

            failed = await session.call_tool("get_task", {"task_id": 4242})
            assert failed.isError is True
            assert "4242" in failed.content[0].text

            # Same session still usable afterwards.
            assert (await session.call_tool("list_tasks", {})).isError is False


async def test_unknown_tool_is_also_reported_in_band(live_url: str) -> None:
    """Calling a tool that does not exist is an `isError` result, not an exception.

    Only genuine protocol violations raise `McpError` client-side — reading a
    resource that was never registered, for instance.
    """
    async with streamable_http_client(f"{live_url}/mcp") as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()

            missing = await session.call_tool("drop_database", {})
            assert missing.isError is True
            assert "drop_database" in missing.content[0].text

            with pytest.raises(McpError):
                await session.read_resource(AnyUrl("nope://nothing-here"))


async def test_progress_and_logs_reach_the_client(live_url: str) -> None:
    """The payoff of the SSE transport: notifications during a single call.

    Measured behaviour of this stack, worth internalising before you build a UI
    on notifications: **they are best effort.** Notifications and the result
    share one SSE stream, and the stream closes when the result is written, so a
    notification emitted immediately before the tool returns can lose the race.
    Here the 5th of 5 progress notifications goes missing on roughly half of
    full-suite runs, and under heavy event-loop contention *all* of them can be
    dropped — they never arrive, so waiting longer does not help.

    The lesson: emit progress as work starts (early notifications arrive
    reliably), and take completion from the tool result, never from a final
    100%-progress notification. So this test asserts the result strictly and the
    notification stream loosely.
    """
    logs: list[str] = []
    progress: list[tuple[float, float | None]] = []

    async def on_log(params: LoggingMessageNotificationParams) -> None:
        logs.append(str(params.data))

    async def on_progress(prog: float, total: float | None, message: str | None) -> None:
        progress.append((prog, total))

    async def drain(predicate, timeout: float = 2.0) -> None:
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            await asyncio.sleep(0.01)

    async with streamable_http_client(f"{live_url}/mcp") as (read, write, _):
        async with ClientSession(read, write, logging_callback=on_log) as session:
            await session.initialize()
            result = await session.call_tool(
                "readiness_check", {}, progress_callback=on_progress
            )
            await drain(lambda: len(progress) >= 5)

    # The result is the contract — assert it exactly.
    assert result.structuredContent["total"] == 5
    assert result.structuredContent["ready_for_cutover"] is False

    # The opening log is emitted before any work, so it is not subject to the
    # closing race and does arrive.
    assert any("Evaluating 5 gates" in line for line in logs)

    # Whatever progress did arrive must be a well-formed monotonic prefix of 1..5.
    assert progress, "no progress notifications arrived at all"
    assert [p for p, _ in progress] == sorted(p for p, _ in progress)
    assert [p for p, _ in progress] == [float(i) for i in range(1, len(progress) + 1)]
    assert {total for _, total in progress} == {5.0}


async def test_resources_over_http(live_url: str) -> None:
    async with streamable_http_client(f"{live_url}/mcp") as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()

            listed = {str(r.uri) for r in (await session.list_resources()).resources}
            assert listed == {"tasks://summary", "docs://conventions"}

            templates = (await session.list_resource_templates()).resourceTemplates
            assert [t.uriTemplate for t in templates] == ["task://{task_id}"]

            summary = await session.read_resource(AnyUrl("tasks://summary"))
            assert json.loads(summary.contents[0].text)["total"] == 7

            detail = await session.read_resource(AnyUrl("task://6"))
            assert json.loads(detail.contents[0].text)["tags"] == ["dns", "cutover"]


async def test_prompts_over_http(live_url: str) -> None:
    async with streamable_http_client(f"{live_url}/mcp") as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()

            listed = {p.name for p in (await session.list_prompts()).prompts}
            assert listed == {"triage_backlog", "status_update"}

            rendered = await session.get_prompt("status_update", {"audience": "the CTO"})
            assert "the CTO" in rendered.messages[0].content.text


async def test_state_is_shared_with_the_rest_api(live_url: str) -> None:
    """Both façades really do sit on one store — write via MCP, read via REST."""
    async with streamable_http_client(f"{live_url}/mcp") as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            created = await session.call_tool("create_task", {"title": "Set up AWS Budgets"})
            task_id = created.structuredContent["id"]

    async with AsyncClient(base_url=live_url) as http:
        rest_view = await http.get(f"/api/tasks/{task_id}")
        assert rest_view.json()["title"] == "Set up AWS Budgets"
