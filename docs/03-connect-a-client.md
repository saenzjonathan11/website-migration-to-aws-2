# 3. Connecting a real client

Four ways to drive this server, cheapest first. Do them in order — each one
teaches something the next assumes.

## a. The bundled demo client

```bash
uvicorn app.main:app --reload      # terminal 1
python scripts/mcp_client_demo.py  # terminal 2
```

It walks the whole surface — handshake, discovery, resource read, tool calls,
streamed notifications, an error, a prompt render — and prints what it sees.
`scripts/mcp_client_demo.py` is the shortest complete description of what a
client *is*: a transport, a session, and eleven calls.

## b. curl

See the end of `docs/02-transports.md`. Worth doing once by hand: it removes the
last of the mystery.

## c. MCP Inspector

The Inspector is a browser UI for poking at a server. It ships with the SDK's dev
command and needs Node:

```bash
mcp dev app/stdio.py:mcp     # stdio, launched for you
```

Or point it at the already-running HTTP server:

```bash
npx @modelcontextprotocol/inspector
# then in the UI: Transport = Streamable HTTP, URL = http://127.0.0.1:8000/mcp
```

`app/stdio.py` exposes `mcp` at module level precisely so `file.py:object` specs
like the above resolve.

## d. Claude Code

Over HTTP, with the server already running:

```bash
claude mcp add --transport http migration-tracker http://127.0.0.1:8000/mcp
claude mcp list
```

Or as a stdio subprocess, which Claude Code launches itself — no server to start,
and note the `--` separating Claude's flags from your command:

```bash
claude mcp add migration-tracker -- /full/path/to/.venv/bin/python -m app.stdio
```

Use an absolute interpreter path. The subprocess does not inherit your shell's
activated virtualenv, and `python -m app.stdio` also needs the repo root as its
working directory, so the venv's own interpreter is the reliable choice.

To share the config with a repo instead, commit a `.mcp.json` at the project
root:

```json
{
  "mcpServers": {
    "migration-tracker": {
      "type": "http",
      "url": "http://127.0.0.1:8000/mcp"
    }
  }
}
```

Then ask Claude something that needs the server — *"what's blocking the AWS
migration, and draft a status update for the CTO"* — and watch it call
`list_tasks`, read `tasks://summary`, and reach for the `status_update` prompt.

Remove it again with `claude mcp remove migration-tracker`.

## e. Claude Desktop

Desktop launches stdio servers as subprocesses. The SDK can write the config
entry for you:

```bash
mcp install app/stdio.py:mcp --name "AWS migration tracker"
```

Or edit `claude_desktop_config.json` by hand — on macOS at
`~/Library/Application Support/Claude/`, on Windows at `%APPDATA%\Claude\`:

```json
{
  "mcpServers": {
    "migration-tracker": {
      "command": "/full/path/to/.venv/bin/python",
      "args": ["-m", "app.stdio"],
      "cwd": "/full/path/to/website-migration-to-aws-2"
    }
  }
}
```

Restart Desktop afterwards; new servers are picked up at launch.

## When it does not work

| Symptom | Cause |
| --- | --- |
| `Task group is not initialized` | The session manager's lifespan is not running — see `docs/02-transports.md`. |
| `307 Temporary Redirect` on POST | Mount path inverted; see the same doc. |
| `406 Not Acceptable` | Missing `Accept: application/json, text/event-stream`. |
| Client hangs on connect (stdio) | Something wrote to stdout. Only JSON-RPC may go there. |
| Tools missing after an edit | Client caches `tools/list`; reconnect the server. |
| Works in curl, fails in the host | Wrong interpreter or `cwd` in the client config. |

## Watching the wire

The fastest way to debug an MCP problem is to look at the traffic. Run the server
with `--log-level debug`, or `tcpdump`-style it with a proxy in front. Every
message is JSON-RPC; if you can read HTTP logs you can read this.
