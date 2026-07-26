"""A tiny MCP client that exercises every part of the server.

Run the server first, then:

    python scripts/mcp_client_demo.py                    # defaults to localhost:8000
    python scripts/mcp_client_demo.py --url http://host:port/mcp

Reading this top to bottom is the fastest way to understand what a client — Claude
Code, Claude Desktop, your own app — actually does with your server.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.types import LoggingMessageNotificationParams
from pydantic import AnyUrl


def show(label: str, value: Any = "") -> None:
    print(f"\n\033[1m{label}\033[0m {value}".rstrip())


async def main(url: str) -> None:
    async def on_log(params: LoggingMessageNotificationParams) -> None:
        print(f"    [server:{params.level}] {params.data}")

    async def on_progress(progress: float, total: float | None, message: str | None) -> None:
        print(f"    [progress] {progress:.0f}/{total:.0f} {message or ''}")

    # 1. Open the transport. This does the HTTP plumbing and hands back a pair of
    #    message streams; it knows nothing about tools or resources.
    async with streamable_http_client(url) as (read, write, get_session_id):
        # 2. Wrap the streams in a session, which speaks MCP over them.
        async with ClientSession(read, write, logging_callback=on_log) as session:
            # 3. The handshake: version negotiation + capability exchange. Nothing
            #    else is legal before this completes.
            init = await session.initialize()
            show("connected to", f"{init.serverInfo.name} v{init.serverInfo.version}")
            show("protocol", init.protocolVersion)
            show("session id", get_session_id() or "(stateless — no session id)")
            if init.instructions:
                show("server instructions", "\n" + init.instructions.strip())

            # 4. Discovery. A real client shows tools to the model, resources to the
            #    user as attachable context, and prompts as slash commands.
            tools = (await session.list_tools()).tools
            show("tools")
            for tool in tools:
                hints = tool.annotations
                mark = "read-only" if hints and hints.readOnlyHint else ""
                mark = "DESTRUCTIVE" if hints and hints.destructiveHint else mark
                first_line = (tool.description or "").strip().splitlines()[0]
                print(f"  - {tool.name:<16} {first_line} {f'({mark})' if mark else ''}")

            show("resources")
            for resource in (await session.list_resources()).resources:
                print(f"  - {resource.uri}  [{resource.mimeType}]")
            for template in (await session.list_resource_templates()).resourceTemplates:
                print(f"  - {template.uriTemplate}  (template)")

            show("prompts")
            for prompt in (await session.list_prompts()).prompts:
                args = ", ".join(a.name for a in prompt.arguments or [])
                print(f"  - {prompt.name}({args})")

            # 5. Read a resource. The client chose this — the model was not involved.
            summary = await session.read_resource(AnyUrl("tasks://summary"))
            show("resource tasks://summary", "\n" + summary.contents[0].text)

            # 6. Call a read-only tool.
            blocked = await session.call_tool("list_tasks", {"status": "blocked"})
            titles = [t["title"] for t in blocked.structuredContent["result"]]
            show("blocked tasks", titles)

            # 7. Call a tool with side effects, then read the result back.
            created = await session.call_tool(
                "create_task",
                {"title": "Turn on CloudTrail in all regions", "tags": ["security", "risk"]},
            )
            new_id = created.structuredContent["id"]
            show("created task", f"#{new_id} {created.structuredContent['title']}")

            updated = await session.call_tool(
                "update_task",
                {"task_id": new_id, "status": "in_progress", "note": "Started via MCP demo."},
            )
            show("after update", json.dumps(updated.structuredContent, indent=2))

            # 8. A long-running tool: notice the log and progress lines arriving
            #    *during* the call, before the result.
            show("readiness_check (watch for streamed notifications)")
            report = await session.call_tool(
                "readiness_check", {}, progress_callback=on_progress
            )
            verdict = report.structuredContent
            print(f"    verdict: {verdict['passed']}/{verdict['total']} gates passed")
            for gate in verdict["gates"]:
                state = "PASS" if gate["passed"] else "fail"
                print(f"      {state}  {gate['gate']} — outstanding: {gate['outstanding']}")

            # 9. Errors come back as data, not exceptions. The session stays alive.
            missing = await session.call_tool("get_task", {"task_id": 9999})
            show("error handling", f"isError={missing.isError} -> {missing.content[0].text}")

            # 10. Render a prompt. In a real client this is what a person clicks;
            #     the messages get injected into the conversation as-is.
            rendered = await session.get_prompt("triage_backlog", {"focus": "the DNS cutover"})
            show("prompt triage_backlog")
            for message in rendered.messages:
                text = message.content.text
                print(f"  [{message.role}] {text[:300]}{'...' if len(text) > 300 else ''}")

            # 11. Clean up so re-running the demo is idempotent.
            await session.call_tool("delete_task", {"task_id": new_id})
            show("cleaned up", f"deleted #{new_id}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8000/mcp", help="MCP endpoint URL")
    asyncio.run(main(parser.parse_args().url))
