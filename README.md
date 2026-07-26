# MCP + FastAPI: a learning project

A working **MCP server** and a plain **REST API**, served by one FastAPI app over
the same domain logic. The point is the comparison: MCP is not a special kind of
AI plumbing, it is another façade over your code — and putting both side by side
makes that obvious.

The domain is a task tracker for migrating a website to AWS, seeded with seven
tasks so there is something real to query.

```
                    ┌──────────────────┐
   HTTP client ───►  │  /api/tasks      │  FastAPI router  (app/rest.py)
                    ├──────────────────┤
   MCP client  ───►  │  /mcp            │  MCP server      (app/mcp_server.py)
                    └────────┬─────────┘
                             ▼
                       TaskStore          one source of truth (app/store.py)
```

## Run it

```bash
uv venv && uv pip install -e ".[dev]"     # or: python -m venv .venv && pip install -e ".[dev]"
source .venv/bin/activate

uvicorn app.main:app --reload             # http://127.0.0.1:8000
```

Then, in another terminal:

```bash
python scripts/mcp_client_demo.py         # drives every MCP feature and prints what it sees
curl -s localhost:8000/api/tasks | head   # the REST side, for comparison
open http://127.0.0.1:8000/docs           # FastAPI's OpenAPI UI
```

Run the same MCP server over stdio instead of HTTP — same tools, no web server:

```bash
python -m app.stdio                       # waits silently for JSON-RPC on stdin; that is correct
```

Tests:

```bash
pytest                    # 35 tests, ~5s: in-process, ASGI, and real-HTTP layers
```

## Read it in this order

| File | Why |
| --- | --- |
| `app/models.py` | Pydantic models. One definition feeds both the REST schema and the MCP tool schemas. |
| `app/store.py` | The domain layer. Knows nothing about HTTP or MCP. |
| `app/rest.py` | The familiar façade — start here to anchor yourself. |
| **`app/mcp_server.py`** | **The main event: tools, resources, prompts.** |
| `app/main.py` | Wiring, and the two mistakes that cost people an afternoon. |
| `scripts/mcp_client_demo.py` | What a client actually does, in eleven steps. |
| `tests/` | Three testing strategies, cheapest first. |

Then the docs:

1. [`docs/01-mcp-concepts.md`](docs/01-mcp-concepts.md) — what MCP is; tools vs
   resources vs prompts; why your docstrings are protocol payload.
2. [`docs/02-transports.md`](docs/02-transports.md) — stdio vs streamable HTTP,
   SSE and notifications, and the FastAPI wiring pitfalls.
3. [`docs/03-connect-a-client.md`](docs/03-connect-a-client.md) — Claude Code,
   Claude Desktop, MCP Inspector, curl, plus a troubleshooting table.
4. [`docs/04-exercises.md`](docs/04-exercises.md) — 18 graded exercises.

## What this server exposes

**Tools** (model-controlled actions):

| Tool | Notes |
| --- | --- |
| `list_tasks` | Filter by status / owner / tag. Read-only. |
| `get_task` | One task with its full note history. Read-only. |
| `search_tasks` | Free-text over titles, notes, tags, owners. Read-only. |
| `create_task` | Adds to the backlog in `todo`. |
| `update_task` | Partial update; `note` appends a timestamped line. |
| `delete_task` | Annotated `destructiveHint` so hosts prompt before running it. |
| `readiness_check` | Long-running; streams logs and progress via `ctx`. |

**Resources** (app-controlled context): `tasks://summary`, `docs://conventions`,
and the template `task://{task_id}`.

**Prompts** (user-controlled templates): `triage_backlog(focus)`,
`status_update(audience)`.

## Things this project deliberately gets right

Each of these is a mistake you would otherwise make once:

- **The session manager runs in the parent app's lifespan.** Starlette does not
  run a mounted sub-app's lifespan, so `async with mcp.session_manager.run()`
  lives in `app/main.py`. Without it every `/mcp` request fails with
  `Task group is not initialized`.
- **`POST /mcp` is not a redirect.** FastMCP owns the `/mcp` path and is mounted
  at `/`; the inverse spelling answers `POST /mcp` with a 307 to `/mcp/`, which
  the official client silently follows and hand-rolled clients do not.
  `tests/test_mcp_http.py` pins this.
- **MCP and REST share the store, not each other.** Neither façade calls the
  other over HTTP. Swap the dict in `TaskStore` for a database and nothing above
  it changes.
- **Notifications are treated as best effort, with measurements to back it up.**
  A notification emitted just before a tool returns races the response closing
  the stream and is dropped on about half of full test-suite runs. Worse,
  delivery depends on the transport flags: `MCP_JSON_RESPONSE=true` loses log
  messages, `MCP_STATELESS_HTTP=true` loses progress entirely. The numbers are in
  [`docs/02-transports.md`](docs/02-transports.md). Completion always comes from
  the tool result; the tests assert the result strictly and the notification
  stream loosely.
- **Tool errors stay in-band.** A tool that raises returns `isError: true` with a
  readable message, so the model can recover and the session survives.
- **Annotations are honest.** `readOnlyHint` / `destructiveHint` are what hosts
  use to decide when to ask the user for permission.

## Configuration

Copy `.env.example` and set what you need — the two transport flags are worth
flipping just to see what changes:

| Variable | Default | Effect |
| --- | --- | --- |
| `MCP_SERVER_NAME` | `aws-migration-tracker` | Name reported in the handshake. |
| `MCP_MOUNT_PATH` | `/mcp` | Where the MCP endpoint lives. |
| `MCP_STATELESS_HTTP` | `false` | `true` drops the `Mcp-Session-Id` handshake — for load balancers without sticky sessions. Costs you progress notifications. |
| `MCP_JSON_RESPONSE` | `false` | `true` replies with one JSON body instead of an SSE stream. Costs you `ctx.info` log messages. |

State is in memory: restart the server and the seed data is back. That is
intentional for a lab — exercise 8 in `docs/04-exercises.md` walks you through
making it persistent.

## Versions

Built and verified against `mcp` 1.28.1, FastAPI 0.140, Starlette 1.3, Pydantic
2.13, Python 3.11. The MCP SDK moves quickly; if an API shifts, check the
installed version before trusting a tutorial (including this one).
