"""MCP tests that skip the transport entirely.

`FastMCP.call_tool` / `read_resource` / `get_prompt` are the same entry points the
transport calls, so this covers your server logic in milliseconds. What it does
*not* cover is the HTTP framing and the session lifecycle — that is
`test_mcp_http.py`'s job.

Note `call_tool` returns a 2-tuple: the content blocks a text-only client sees,
and the structured payload (`structuredContent`) a schema-aware client prefers.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError

from app.store import TaskStore


async def call(mcp: FastMCP, name: str, **kwargs: Any) -> Any:
    """Call a tool and return just the structured result."""
    _blocks, structured = await mcp.call_tool(name, kwargs)
    # Non-dict returns (a list, an int) are wrapped under "result" by the SDK.
    return structured["result"] if set(structured) == {"result"} else structured


# --------------------------------------------------------------- discovery


async def test_tools_are_discoverable_and_documented(mcp: FastMCP) -> None:
    tools = {t.name: t for t in await mcp.list_tools()}
    assert set(tools) == {
        "list_tasks",
        "get_task",
        "search_tasks",
        "create_task",
        "update_task",
        "delete_task",
        "readiness_check",
    }
    # A tool with no description is a tool the model will misuse.
    assert all(t.description for t in tools.values())

    # Enum members reach the client, so it knows the legal status values. Pydantic
    # hoists the enum into `$defs` and the property holds a `$ref` to it — worth
    # knowing before you go looking for the values inline.
    schema = tools["list_tasks"].inputSchema
    assert schema["properties"]["status"]["anyOf"][0]["$ref"] == "#/$defs/TaskStatus"
    assert schema["$defs"]["TaskStatus"]["enum"] == ["todo", "in_progress", "blocked", "done"]


async def test_annotations_flag_the_dangerous_tool(mcp: FastMCP) -> None:
    tools = {t.name: t for t in await mcp.list_tools()}
    assert tools["list_tasks"].annotations.readOnlyHint is True
    assert tools["delete_task"].annotations.destructiveHint is True


async def test_context_parameter_is_hidden_from_the_schema(mcp: FastMCP) -> None:
    """`ctx` is injected by the SDK, so the model must never be asked for it."""
    tool = next(t for t in await mcp.list_tools() if t.name == "readiness_check")
    assert "ctx" not in tool.inputSchema.get("properties", {})


# ------------------------------------------------------------------- tools


async def test_list_tasks_filters(mcp: FastMCP) -> None:
    assert len(await call(mcp, "list_tasks")) == 7
    blocked = await call(mcp, "list_tasks", status="blocked")
    assert [t["title"] for t in blocked] == ["Migrate MySQL to RDS"]
    assert len(await call(mcp, "list_tasks", tag="iac")) == 1


async def test_search_matches_notes_and_tags(mcp: FastMCP) -> None:
    assert [t["id"] for t in await call(mcp, "search_tasks", query="maintenance window")] == [4]
    assert [t["id"] for t in await call(mcp, "search_tasks", query="CDN")] == [3]
    assert await call(mcp, "search_tasks", query="   ") == []


async def test_create_then_update_appends_a_timestamped_note(mcp: FastMCP) -> None:
    created = await call(mcp, "create_task", title="Rotate IAM keys", tags=["security"])
    assert created["status"] == "todo"

    updated = await call(
        mcp,
        "update_task",
        task_id=created["id"],
        status="blocked",
        note="Waiting on the security review.",
    )
    assert updated["status"] == "blocked"
    assert "Waiting on the security review." in updated["notes"]
    assert updated["notes"].startswith("[")  # timestamp prefix


async def test_update_only_touches_named_fields(mcp: FastMCP, store: TaskStore) -> None:
    before = await store.get(3)
    after = await call(mcp, "update_task", task_id=3, owner="priya")
    assert after["owner"] == "priya"
    assert after["title"] == before.title
    assert after["notes"] == before.notes


async def test_delete_returns_the_record_and_removes_it(mcp: FastMCP) -> None:
    deleted = await call(mcp, "delete_task", task_id=7)
    assert deleted["id"] == 7
    assert 7 not in [t["id"] for t in await call(mcp, "list_tasks")]


async def test_unknown_task_becomes_a_tool_error(mcp: FastMCP) -> None:
    """Tool failures are reported in-band, not as transport errors."""
    with pytest.raises(ToolError, match="No task with id 999"):
        await mcp.call_tool("get_task", {"task_id": 999})


async def test_bad_arguments_are_rejected_before_the_tool_runs(mcp: FastMCP) -> None:
    with pytest.raises(ToolError):
        await mcp.call_tool("list_tasks", {"status": "almost-done"})


# --------------------------------------------------------------- resources


async def test_resources_and_templates_are_listed(mcp: FastMCP) -> None:
    assert {str(r.uri) for r in await mcp.list_resources()} == {
        "tasks://summary",
        "docs://conventions",
    }
    assert [t.uriTemplate for t in await mcp.list_resource_templates()] == ["task://{task_id}"]


async def test_summary_resource_is_json(mcp: FastMCP) -> None:
    contents = list(await mcp.read_resource("tasks://summary"))
    payload = json.loads(contents[0].content)
    assert payload["total"] == 7
    assert payload["blocked_titles"] == ["Migrate MySQL to RDS"]
    assert contents[0].mime_type == "application/json"


async def test_task_template_resolves_the_placeholder(mcp: FastMCP) -> None:
    contents = list(await mcp.read_resource("task://4"))
    assert json.loads(contents[0].content)["title"] == "Migrate MySQL to RDS"


async def test_conventions_resource_is_markdown(mcp: FastMCP) -> None:
    contents = list(await mcp.read_resource("docs://conventions"))
    assert contents[0].mime_type == "text/markdown"
    assert "`blocked`" in contents[0].content


# ----------------------------------------------------------------- prompts


async def test_prompts_are_listed_with_their_arguments(mcp: FastMCP) -> None:
    prompts = {p.name: p for p in await mcp.list_prompts()}
    assert set(prompts) == {"triage_backlog", "status_update"}
    assert [a.name for a in prompts["status_update"].arguments] == ["audience"]
    # Defaulted arguments must not be advertised as required.
    assert prompts["status_update"].arguments[0].required is False


async def test_triage_prompt_embeds_live_data(mcp: FastMCP) -> None:
    result = await mcp.get_prompt("triage_backlog", {"focus": "the DNS cutover"})
    assert [m.role for m in result.messages] == ["user", "assistant"]
    user_text = result.messages[0].content.text
    assert "Migrate MySQL to RDS" in user_text
    assert "the DNS cutover" in user_text
    # Completed work is noise for a triage prompt; only open items belong.
    assert "Choose target AWS region" not in user_text


async def test_status_update_prompt_is_a_single_user_message(mcp: FastMCP) -> None:
    result = await mcp.get_prompt("status_update", {"audience": "the exec sponsor"})
    assert len(result.messages) == 1
    assert "the exec sponsor" in result.messages[0].content.text


async def test_prompt_reflects_later_mutations(mcp: FastMCP) -> None:
    """Prompts are rendered per request, so they never serve stale data."""
    await call(mcp, "create_task", title="Tune ALB health checks")
    text = (await mcp.get_prompt("triage_backlog")).messages[0].content.text
    assert "Tune ALB health checks" in text
