"""The MCP server: tools, resources and prompts over the task store.

The three primitives, and the rule of thumb for choosing between them:

* **Tools** are model-controlled actions. The model decides to call them.
  Anything with a side effect belongs here.
* **Resources** are application-controlled context. The *client* decides what to
  read and attach; the server just exposes addressable, side-effect-free data.
* **Prompts** are user-controlled templates. They surface in a client's UI as
  something a person picks ("/status_update"), not something the model invokes.

Every docstring and type hint below is protocol payload, not just documentation:
the SDK derives each tool's JSON Schema from the signature and its description
from the docstring. Vague docstring, worse tool selection.
"""

from __future__ import annotations

import json
from typing import Any

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.fastmcp.prompts import base
from mcp.types import ToolAnnotations

from app.config import Settings
from app.models import TaskCreate, TaskNotFound, TaskStatus, TaskUpdate
from app.store import TaskStore

INSTRUCTIONS = """\
Tracks the workstream for migrating a website to AWS.

Use `list_tasks` or `search_tasks` to orient yourself before changing anything.
Read the `docs://conventions` resource to learn what each status means. When you
move a task to `blocked`, always record why with the `note` argument.
"""

# Readiness gates checked by the `readiness_check` tool: (label, required tag).
READINESS_GATES: list[tuple[str, str]] = [
    ("Discovery complete", "discovery"),
    ("Network foundation in place", "network"),
    ("Data layer migrated", "data"),
    ("Rollback plan written", "risk"),
    ("DNS cutover prepared", "cutover"),
]


def build_mcp(store: TaskStore, settings: Settings) -> FastMCP:
    """Wire up an MCP server around an existing store.

    Taking the store as an argument (rather than importing a global) is what lets
    the same server object be served over HTTP by `app.main` and over stdio by
    `app.stdio`, and lets tests build an isolated instance.
    """

    mcp = FastMCP(
        name=settings.server_name,
        instructions=INSTRUCTIONS,
        # The MCP sub-app owns the *full* path and `app.main` mounts it at "/".
        # Splitting it the other way (path "/" + mount at "/mcp") also works, but
        # then a request to "/mcp" gets a 307 to "/mcp/" — fine for the official
        # client, annoying for curl and for clients that do not follow redirects
        # on POST.
        streamable_http_path=settings.mcp_mount_path,
        stateless_http=settings.stateless_http,
        json_response=settings.json_response,
    )

    # ------------------------------------------------------------------ tools

    # `readOnlyHint` etc. are advisory annotations. Clients use them to decide
    # what needs a human approval prompt, so mark destructive tools honestly.
    read_only = ToolAnnotations(readOnlyHint=True, idempotentHint=True)

    @mcp.tool(annotations=read_only)
    async def list_tasks(
        status: TaskStatus | None = None,
        owner: str | None = None,
        tag: str | None = None,
    ) -> list[dict[str, Any]]:
        """List migration tasks, newest id last.

        Args:
            status: Only return tasks in this state.
            owner: Only return tasks assigned to this person (case-insensitive).
            tag: Only return tasks carrying this tag.
        """
        tasks = await store.list(status=status, owner=owner, tag=tag)
        return [t.model_dump(mode="json") for t in tasks]

    @mcp.tool(annotations=read_only)
    async def get_task(task_id: int) -> dict[str, Any]:
        """Fetch one task by id, including its full note history."""
        task = await _lookup(store, task_id)
        return task.model_dump(mode="json")

    @mcp.tool(annotations=read_only)
    async def search_tasks(query: str) -> list[dict[str, Any]]:
        """Free-text search across task titles, notes, tags and owners.

        Args:
            query: Substring to look for; matching is case-insensitive.
        """
        tasks = await store.search(query)
        return [t.model_dump(mode="json") for t in tasks]

    @mcp.tool()
    async def create_task(
        title: str,
        owner: str | None = None,
        tags: list[str] | None = None,
        notes: str = "",
    ) -> dict[str, Any]:
        """Add a task to the migration backlog. It starts in `todo`.

        Args:
            title: Short imperative description, e.g. "Enable S3 versioning".
            owner: Person accountable, if known.
            tags: Labels for filtering later, e.g. ["rds", "data"].
            notes: Any context worth keeping with the task.
        """
        task = await store.create(
            TaskCreate(title=title, owner=owner, tags=tags or [], notes=notes)
        )
        return task.model_dump(mode="json")

    @mcp.tool(annotations=ToolAnnotations(idempotentHint=False))
    async def update_task(
        task_id: int,
        status: TaskStatus | None = None,
        owner: str | None = None,
        title: str | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        """Change a task and/or append a timestamped note.

        Only the arguments you pass are modified. Prefer `note` over rewriting
        the whole notes field so the history survives.

        Args:
            task_id: Which task to change.
            status: New state. Use `blocked` with a `note` explaining the blocker.
            owner: Reassign the task.
            title: Rename the task.
            note: Text appended to the task's note log with a UTC timestamp.
        """
        await _lookup(store, task_id)  # 404 early, before any partial write
        changes: dict[str, Any] = {}
        if status is not None:
            changes["status"] = status
        if owner is not None:
            changes["owner"] = owner
        if title is not None:
            changes["title"] = title
        if changes:
            await store.update(task_id, TaskUpdate(**changes))
        task = await store.append_note(task_id, note) if note else await store.get(task_id)
        return task.model_dump(mode="json")

    @mcp.tool(annotations=ToolAnnotations(destructiveHint=True, idempotentHint=False))
    async def delete_task(task_id: int) -> dict[str, Any]:
        """Permanently remove a task. Returns the deleted record."""
        try:
            task = await store.delete(task_id)
        except TaskNotFound as exc:
            raise ValueError(str(exc)) from exc
        return task.model_dump(mode="json")

    @mcp.tool(annotations=read_only)
    async def readiness_check(ctx: Context) -> dict[str, Any]:
        """Score the migration against the cutover readiness gates.

        A long-running tool: it streams log messages and progress notifications
        back to the client while it works. This is why the HTTP transport
        defaults to SSE rather than a single JSON body.

        Notifications are best effort. They share the SSE stream with the result,
        and the stream closes once the result is written, so the notification
        emitted just before returning can be dropped. Never make a client depend
        on a final 100% notification — completion is the tool result.
        """
        # Declaring a `ctx: Context` parameter is how you opt into the request
        # context. The SDK injects it and hides it from the tool's schema, so
        # the model never sees or supplies it.
        await ctx.info(f"Evaluating {len(READINESS_GATES)} gates (request {ctx.request_id})")

        gates: list[dict[str, Any]] = []
        for index, (label, tag) in enumerate(READINESS_GATES, start=1):
            tagged = await store.list(tag=tag)
            outstanding = [t.title for t in tagged if t.status is not TaskStatus.done]
            gates.append(
                {
                    "gate": label,
                    "tag": tag,
                    "tracked_tasks": len(tagged),
                    "passed": bool(tagged) and not outstanding,
                    "outstanding": outstanding,
                }
            )
            if not tagged:
                await ctx.warning(f"No task carries the '{tag}' tag — gate cannot pass")
            await ctx.report_progress(
                progress=index, total=len(READINESS_GATES), message=label
            )

        passed = [g for g in gates if g["passed"]]
        return {
            "gates": gates,
            "passed": len(passed),
            "total": len(gates),
            "ready_for_cutover": len(passed) == len(gates),
        }

    # -------------------------------------------------------------- resources

    @mcp.resource(
        "tasks://summary",
        name="Migration summary",
        description="Counts by status, blocked items and percent complete.",
        mime_type="application/json",
    )
    async def summary_resource() -> str:
        """A fixed-URI resource: the client can attach this without any arguments."""
        summary = await store.summary()
        return summary.model_dump_json(indent=2)

    @mcp.resource(
        "task://{task_id}",
        name="Task detail",
        description="One task as JSON, addressed by id.",
        mime_type="application/json",
    )
    async def task_resource(task_id: str) -> str:
        """A resource *template*: the `{task_id}` placeholder makes it parameterised.

        Template parameters always arrive as strings — they come out of a URI.
        """
        task = await _lookup(store, int(task_id))
        return task.model_dump_json(indent=2)

    @mcp.resource(
        "docs://conventions",
        name="Status conventions",
        description="How this team uses each task status.",
        mime_type="text/markdown",
    )
    def conventions_resource() -> str:
        """Static text is a perfectly good resource — no I/O required, so no async."""
        return (
            "# Status conventions\n\n"
            "- `todo` — agreed and scoped, nobody has started.\n"
            "- `in_progress` — someone is actively on it this week.\n"
            "- `blocked` — waiting on a person or approval outside the team. "
            "A blocked task must have a note naming the blocker.\n"
            "- `done` — shipped and verified in AWS, not merely merged.\n\n"
            "Cutover requires every readiness gate to pass; run the "
            "`readiness_check` tool for the current verdict.\n"
        )

    # ---------------------------------------------------------------- prompts

    @mcp.prompt(
        name="triage_backlog",
        title="Triage the migration backlog",
        description="Ask the model to prioritise unassigned and blocked work.",
    )
    async def triage_backlog(focus: str = "") -> list[base.Message]:
        """A prompt that pre-loads live data, so the model starts with facts.

        Returning a list of messages (rather than a bare string) lets you seed a
        multi-turn shape — here, an assistant turn that promises the format.
        """
        summary = await store.summary()
        open_tasks = [
            t
            for t in await store.list()
            if t.status in {TaskStatus.todo, TaskStatus.blocked, TaskStatus.in_progress}
        ]
        lines = [
            f"- #{t.id} [{t.status.value}] {t.title}"
            f" (owner: {t.owner or 'unassigned'}; tags: {', '.join(t.tags) or 'none'})"
            for t in open_tasks
        ]
        ask = f" Focus on: {focus}." if focus else ""
        return [
            base.UserMessage(
                "Here is the current AWS migration backlog.\n\n"
                f"Summary: {json.dumps(summary.model_dump(mode='json'))}\n\n"
                "Open items:\n" + "\n".join(lines) + "\n\n"
                f"Triage this backlog.{ask}"
            ),
            base.AssistantMessage(
                "I'll give you the top three things to do next, each with the "
                "reason it is next and the risk of leaving it. Then I'll list "
                "anything that looks mis-tagged or stale."
            ),
        ]

    @mcp.prompt(
        name="status_update",
        title="Draft a status update",
        description="Turn the current board into a short written update.",
    )
    async def status_update(audience: str = "engineering") -> str:
        """Returning a plain string is shorthand for a single user message."""
        summary = await store.summary()
        tasks = await store.list()
        board = "\n".join(f"- [{t.status.value}] {t.title}" for t in tasks)
        return (
            f"Write a migration status update for a {audience} audience. "
            "Keep it under 150 words, lead with whether we are on track, and "
            "name every blocker with its owner.\n\n"
            f"Percent done: {summary.percent_done}%\n"
            f"By status: {json.dumps(summary.by_status)}\n\n"
            f"Board:\n{board}"
        )

    return mcp


async def _lookup(store: TaskStore, task_id: int):
    """Translate a store miss into an error the MCP layer reports properly.

    A tool that raises returns `isError: true` with the exception message as
    text, which the model can read and recover from — the transport stays up.
    """
    try:
        return await store.get(task_id)
    except TaskNotFound as exc:
        raise ValueError(str(exc)) from exc
