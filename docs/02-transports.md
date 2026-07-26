# 2. Transports, and the FastAPI wiring

MCP separates *what* your server exposes from *how* the bytes travel. Every tool,
resource and prompt in `app/mcp_server.py` is transport-agnostic; `app/main.py`
serves it over HTTP and `app/stdio.py` serves the same object over stdio. Nothing
in the server changes between them.

## The two transports

| | stdio | Streamable HTTP |
| --- | --- | --- |
| How it runs | Host launches your process | You deploy it; host connects by URL |
| Channel | stdin / stdout | `POST` (+ optional `GET`) on one path |
| Auth | OS process boundary | HTTP — bearer tokens, OAuth, whatever you add |
| Multi-user | One process per client | One server, many sessions |
| Good for | Local tools, filesystem access, dev | Remote/shared servers, this lab |

**stdio's one rule: never print to stdout.** stdout *is* the protocol channel —
a stray `print()` corrupts the JSON-RPC stream and the client disconnects. Log to
stderr. (`python -m app.stdio` looks like it hangs. It is waiting for JSON-RPC on
stdin. That is correct.)

Streamable HTTP replaced the older HTTP+SSE transport, which needed two
endpoints. Now one path handles everything: the client `POST`s a request and the
server replies either with a single JSON body or with an SSE stream that can
carry notifications before the result.

## Why SSE rather than plain JSON

Set `MCP_JSON_RESPONSE=true` and the endpoint answers with `application/json` —
one request, one body, easy to curl. Leave it off (the default) and the reply is
an SSE stream that can carry messages *before* the result.

That is what the `readiness_check` tool demonstrates. While it works it emits log
messages and progress notifications:

```python
await ctx.info(f"Evaluating {len(READINESS_GATES)} gates")
await ctx.report_progress(progress=index, total=len(READINESS_GATES), message=label)
```

`ctx: Context` is injected by the SDK when you declare it as a parameter, and it
is hidden from the tool's JSON Schema — the model never sees it. Outside a
request there is no session to send to, so `ctx.info()` raises. That is why the
in-process tests skip this tool and the HTTP tests cover it.

## Notifications are best effort — measure, don't assume

This is the most surprising thing in the project, so here are actual numbers
rather than a promise. Three trials of `readiness_check` (which emits 1 log and 5
progress notifications) per flag combination, `mcp` 1.28.1:

| Flags | `Mcp-Session-Id` | progress delivered | logs delivered |
| --- | --- | --- | --- |
| stateful + SSE *(default)* | yes | 5, 5, 4 of 5 | 1, 1, 1 |
| stateless + SSE | no | **0, 0, 0** | 1, 1, 1 |
| stateful + JSON | yes | 5, 4, 5 of 5 | **0, 0, 0** |
| stateless + JSON | no | **0, 0, 0** | **0, 0, 0** |

Three lessons, none of them obvious from the API surface:

1. **Even on the default settings, the last notification can vanish.** It is
   emitted immediately before the tool returns, and the result closes the stream
   out from under it. Roughly half of full test-suite runs lose the 5th of 5.
   Under heavy event-loop contention *all* of them can disappear, and waiting
   longer does not help — they are dropped, not delayed.
2. **`MCP_JSON_RESPONSE=true` silently drops log messages** while progress still
   arrives (the stateful session has a separate stream for it). If your
   observability leans on `ctx.info`, this flag will cost you it.
3. **`MCP_STATELESS_HTTP=true` costs you progress notifications entirely.** No
   session, nowhere persistent to deliver them.

So: emit progress as work *starts*, treat notifications as decoration for a
progress bar, and take completion and all real data from the tool result. The
tests encode exactly this — `tests/test_mcp_http.py` asserts the result strictly
and the notification stream loosely, and explains why in its docstring.

## Stateful vs stateless

Default (`MCP_STATELESS_HTTP=false`): the server issues an `Mcp-Session-Id` on
initialize and the client sends it on every later request. The demo client prints
it. Sessions allow server→client messages on a long-lived `GET` stream.

Stateless (`MCP_STATELESS_HTTP=true`): no session id, every request independent.
This is what you want behind a load balancer with no sticky sessions, or in a
serverless deployment where consecutive requests hit different processes. The
demo client prints `(stateless — no session id)`. The cost is the notification
behaviour in the table above, plus no server→client messages at all.

## The two wiring mistakes worth knowing

### 1. The session manager needs a lifespan

`mcp.streamable_http_app()` returns a Starlette app whose *own* lifespan starts
the StreamableHTTP session manager. **Starlette does not run the lifespan of a
mounted sub-app.** So the parent FastAPI app must run it:

```python
@asynccontextmanager
async def lifespan(app: FastAPI):
    async with mcp.session_manager.run():
        yield

app = FastAPI(lifespan=lifespan)
```

Forget this and every request to `/mcp` fails with `Task group is not
initialized`. It is the single most common FastAPI + MCP bug.

This is also why `tests/conftest.py` has two client fixtures: `client` uses
httpx's `ASGITransport`, which skips the network *and* the lifespan (fine for the
REST routes), while `live_url` runs a real uvicorn server so the MCP endpoint
actually works.

### 2. Who owns the path

Two spellings compose to the same URL, and one of them is worse:

```python
# What this project does — POST /mcp is served directly.
FastMCP(..., streamable_http_path="/mcp")
app.mount("/", mcp.streamable_http_app())

# Also "works" — but POST /mcp answers 307 → /mcp/
FastMCP(..., streamable_http_path="/")
app.mount("/mcp", mcp.streamable_http_app())
```

The official client follows the redirect, so this hides easily. Anything that
does not follow redirects on POST — curl without `-L`, a hand-rolled client —
breaks. `tests/test_mcp_http.py::test_post_to_mcp_is_not_redirected` pins it.

The cost of mounting at `"/"` is that the MCP sub-app becomes the catch-all:
unmatched paths get its plain-text 404 rather than FastAPI's JSON one. Routes
registered *before* the mount always win, which is why the mount is last in
`create_app`.

## Talking to it with curl

Handshake (note both `Accept` types are required by the spec):

```bash
curl -sS -D- http://127.0.0.1:8000/mcp \
  -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{
        "protocolVersion":"2025-11-25","capabilities":{},
        "clientInfo":{"name":"curl","version":"0"}}}'
```

Read `mcp-session-id` from the response headers, then send it back on subsequent
calls:

```bash
SID=<paste it>
curl -sS http://127.0.0.1:8000/mcp \
  -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  -H "mcp-session-id: $SID" \
  -d '{"jsonrpc":"2.0","method":"notifications/initialized"}'

curl -sS -N http://127.0.0.1:8000/mcp \
  -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  -H "mcp-session-id: $SID" \
  -d '{"jsonrpc":"2.0","id":2,"method":"tools/call",
       "params":{"name":"list_tasks","arguments":{"status":"blocked"}}}'
```

Doing this once by hand is worth more than reading three more pages of docs —
after it, "MCP server" stops sounding mysterious.
