# 1. What MCP actually is

MCP (Model Context Protocol) is **JSON-RPC 2.0 with a fixed vocabulary**, spoken
between a *client* (Claude Code, Claude Desktop, your own app) and a *server*
(this project). That is the whole idea. There is no model inside an MCP server,
no AI, no magic — a server is a small program that answers a handful of RPC
methods.

If you already build HTTP APIs, the mental shift is small:

| HTTP API | MCP server |
| --- | --- |
| Client is a browser or another service | Client is an LLM host application |
| Routes you document for humans | Capabilities the host discovers at runtime |
| OpenAPI schema | `tools/list`, `resources/list`, `prompts/list` |
| Status codes | In-band results with `isError`, plus JSON-RPC errors |

The payoff of the standard: any MCP-speaking host can use your server without
you writing an integration for it, and without the host knowing anything about
your domain in advance.

## The handshake

Nothing else is legal until `initialize` completes:

```
client → initialize            (protocol version, client capabilities)
server → InitializeResult      (protocol version, server capabilities, instructions)
client → notifications/initialized
```

`initialize` is where the two sides agree on a protocol version and declare what
they support. The `instructions` string you pass to `FastMCP(...)` is delivered
here — it is the server's chance to tell the model how to use it. Run
`scripts/mcp_client_demo.py` and you will see this project's instructions come
back in the handshake.

## The three primitives

The distinction is about **who decides**, and it is the single most useful thing
to get straight early.

| Primitive | Controlled by | RPC methods | Use it for |
| --- | --- | --- | --- |
| **Tool** | the model | `tools/list`, `tools/call` | Actions. Anything with a side effect. |
| **Resource** | the client app | `resources/list`, `resources/read` | Addressable, side-effect-free context. |
| **Prompt** | the user | `prompts/list`, `prompts/get` | Canned templates a person invokes. |

* A **tool** is a function the model may choose to call, on its own, mid-turn.
  In `app/mcp_server.py` those are `list_tasks`, `create_task`, `delete_task`…
* A **resource** is data at a URI. The host reads it and attaches it to context
  because the *application or user* asked for it — the model does not call it.
  `tasks://summary` and `docs://conventions` are ours, plus the template
  `task://{task_id}`.
* A **prompt** shows up in a client's UI as something to pick (often a slash
  command). `status_update` and `triage_backlog` are ours.

New tool authors reach for tools for everything. Ask: *does the model need to
decide to do this?* If not, a resource is cheaper — it consumes no tool slot in
the model's context and cannot have surprising side effects.

## Why the docstrings and type hints matter

This is not documentation. It is protocol payload:

```python
@mcp.tool(annotations=read_only)
async def search_tasks(query: str) -> list[dict[str, Any]]:
    """Free-text search across task titles, notes, tags and owners.

    Args:
        query: Substring to look for; matching is case-insensitive.
    """
```

The SDK turns the signature into JSON Schema and the docstring into the tool
description, and both are sent to the model in `tools/list`. The model picks
tools based on exactly this text. A tool named `do_it` with no description will
be misused; a precise description is the cheapest accuracy win available.

Pydantic types earn their keep here too. `status: TaskStatus | None` becomes an
`enum` in the schema (hoisted into `$defs`, referenced with `$ref` — see
`tests/test_mcp_inprocess.py`), so the model is told the four legal values instead
of guessing `"almost-done"`.

## Annotations are hints to the host, not enforcement

```python
ToolAnnotations(readOnlyHint=True, idempotentHint=True)      # list_tasks
ToolAnnotations(destructiveHint=True, idempotentHint=False)  # delete_task
```

Hosts use these to decide what needs a human "allow this?" prompt. They are
advisory — the SDK will not stop a `readOnlyHint=True` tool from writing to your
database. Label honestly; it is a UX contract with the user.

## Errors: two different kinds

```python
failed = await session.call_tool("get_task", {"task_id": 4242})
assert failed.isError is True          # a normal result that reports failure
```

A tool that raises comes back as a **successful RPC response** with
`isError: true` and the message as text. That is deliberate: the model can read
the error and adapt ("that id does not exist, let me list tasks first"). The
session stays alive.

Genuine protocol violations — an unparseable request, an unregistered resource
URI — are **JSON-RPC errors**, which the client SDK raises as `McpError`. In this
SDK, even calling a tool that does not exist arrives as `isError` rather than an
exception (`tests/test_mcp_http.py` pins both behaviours).

Rule of thumb: if the model could plausibly recover, raise inside the tool and
let it become an `isError` result. Reserve exceptions escaping the framework for
things no model can fix.

## Where to look next

* `docs/02-transports.md` — stdio vs streamable HTTP, and the FastAPI wiring.
* `docs/03-connect-a-client.md` — point Claude Code and Claude Desktop at it.
* `docs/04-exercises.md` — things to build, in increasing difficulty.
