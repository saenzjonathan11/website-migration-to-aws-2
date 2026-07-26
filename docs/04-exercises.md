# 4. Exercises

Ordered by difficulty. Each one has a hint and a way to check yourself. Run
`pytest` after every change — the suite is fast enough to keep running.

## Warm-up: read before you write

1. **Predict the schema.** Before running anything, write down what you think
   `tools/list` returns for `update_task`. Then check:
   `python scripts/mcp_client_demo.py` prints the tools, or in a REPL
   `await mcp.list_tools()`. Where were you wrong?
2. **Break a docstring.** Delete the `Args:` block from `search_tasks`, restart,
   and look at the description the client now receives. This is what the model
   sees.
3. **Flip the transport flags.** Run with `MCP_JSON_RESPONSE=true`, then with
   `MCP_STATELESS_HTTP=true`, and watch `readiness_check` in the demo client each
   time. Write down which of the log line and the progress lines disappear in
   each mode *before* checking the measured table in `docs/02-transports.md`.
   Neither one is guessable from the API surface — that is the lesson.

## Level 1: add to the surface

4. **A new tool.** Add `assign_unowned(owner: str) -> list[dict]` that assigns
   every unassigned task to one person. Give it honest annotations. Write a test
   in `tests/test_mcp_inprocess.py` first — the `call()` helper there makes it
   two lines.
5. **A new resource.** Expose `tasks://blocked` returning just the blocked tasks
   as markdown. Note how much less ceremony this is than a tool, and ask
   yourself why it *should* be a resource rather than a tool.
6. **A new prompt.** Add `retro(week: str)` that asks the model to write a
   retrospective from the note history. Prompts can return a message list —
   seed a `base.AssistantMessage` to pin the output format.
7. **A resource template with two parameters.** `owner://{owner}/{status}`.
   Watch how the template appears in `resources/templates/list` versus a
   concrete resource in `resources/list`.

## Level 2: make it behave under pressure

8. **Make the store persistent.** Swap the dict for SQLite (`aiosqlite`) behind
   the same `TaskStore` interface. If you have kept the layering, **no tool,
   route or test needs to change** — that is the point of the exercise, and the
   test suite is how you prove it.
9. **Validate harder.** Reject a `status="blocked"` update that has no `note`.
   Should that be a Pydantic validator, a check in the tool, or a store
   invariant? Argue both sides, then pick one and note why in a comment.
10. **Handle a slow tool properly.** Make `readiness_check` sleep 300ms per gate
    and watch the notifications arrive on the stream. Then re-read the
    best-effort caveat in `docs/02-transports.md` and check whether your client
    still behaves if the last notification is dropped.
11. **Add pagination.** `list_tasks` returns everything today. Give it
    `limit`/`cursor` and think about what the model does with a cursor it cannot
    see the end of. Is pagination even the right answer for a model client, or
    is a better filter?

## Level 3: production concerns

12. **Authenticate the HTTP transport.** Put a bearer-token dependency in front
    of `/mcp`. FastMCP also takes a `token_verifier` for full OAuth resource-server
    behaviour — start with the crude version, then look at what the built-in path
    buys you.
13. **Split read from write.** Serve two MCP servers from the same FastAPI app:
    `/mcp` with everything and `/mcp/readonly` with only the read-only tools.
    Two `FastMCP` instances, two mounts, one store — and both need their session
    managers running in the lifespan.
14. **Multi-tenant state.** Right now one store is shared by every session. Give
    each MCP session its own store. What do you need from `ctx` to do that, and
    what breaks if the deployment is stateless?
15. **Deploy it.** Containerise with `uvicorn app.main:app --host 0.0.0.0`, put it
    behind TLS, and connect Claude Code to the public URL. Then decide whether
    you want `MCP_STATELESS_HTTP=true` and explain the trade-off in one sentence.

## Level 4: judgment

16. **Right-size the tool surface.** This server exposes seven tools. Could the
    model do the same work with four? Try merging `get_task` into `list_tasks`
    and see whether tool selection gets better or worse. There is a real tension
    here: fewer, more general tools cost less context but are easier to misuse.
17. **Write a tool that is hard to misuse.** `delete_task` deletes silently.
    Redesign it so an accidental call is recoverable — soft delete, a
    confirmation argument, a dry-run mode. Which one would you actually ship?
18. **Read the spec.** Skim <https://modelcontextprotocol.io> for the parts this
    project does not use: sampling (server asks the client's model for a
    completion), elicitation (server asks the *user* a question mid-call), roots,
    and completions. Pick one and add it. `ctx.elicit()` and `ctx.session` are
    your entry points.

## Checking yourself

You understand this material when you can answer, without looking:

- Why is `docs://conventions` a resource and `create_task` a tool?
- What breaks if you forget `async with mcp.session_manager.run()`?
- Why does `ctx.info()` work in `tests/test_mcp_http.py` but not in
  `tests/test_mcp_inprocess.py`?
- Why can a tool raise an exception without killing the client session?
- What does the model actually receive when it lists your tools?
