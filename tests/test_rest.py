"""REST façade tests — the baseline the MCP tools are compared against."""

from __future__ import annotations

from httpx import AsyncClient


async def test_index_advertises_both_facades(client: AsyncClient) -> None:
    body = (await client.get("/")).json()
    assert body["rest_api"] == "/api/tasks"
    assert body["mcp_endpoint"] == "/mcp"


async def test_health(client: AsyncClient) -> None:
    assert (await client.get("/healthz")).json() == {"status": "ok"}


async def test_list_and_filter(client: AsyncClient) -> None:
    all_tasks = (await client.get("/api/tasks")).json()
    assert len(all_tasks) == 7

    blocked = (await client.get("/api/tasks", params={"status_filter": "blocked"})).json()
    assert [t["title"] for t in blocked] == ["Migrate MySQL to RDS"]

    by_owner = (await client.get("/api/tasks", params={"owner": "SAM"})).json()
    assert {t["owner"] for t in by_owner} == {"sam"}

    by_tag = (await client.get("/api/tasks", params={"tag": "dns"})).json()
    assert [t["id"] for t in by_tag] == [6]


async def test_create_update_delete_roundtrip(client: AsyncClient) -> None:
    created = await client.post(
        "/api/tasks",
        json={"title": "Enable GuardDuty", "tags": ["security"], "owner": "priya"},
    )
    assert created.status_code == 201
    task = created.json()
    assert task["status"] == "todo"

    patched = await client.patch(f"/api/tasks/{task['id']}", json={"status": "in_progress"})
    assert patched.json()["status"] == "in_progress"
    # A partial update must not clobber untouched fields.
    assert patched.json()["owner"] == "priya"

    deleted = await client.delete(f"/api/tasks/{task['id']}")
    assert deleted.status_code == 200
    assert (await client.get(f"/api/tasks/{task['id']}")).status_code == 404


async def test_missing_task_is_404(client: AsyncClient) -> None:
    assert (await client.get("/api/tasks/999")).status_code == 404
    assert (await client.patch("/api/tasks/999", json={"owner": "x"})).status_code == 404
    assert (await client.delete("/api/tasks/999")).status_code == 404


async def test_validation_rejects_empty_title(client: AsyncClient) -> None:
    assert (await client.post("/api/tasks", json={"title": ""})).status_code == 422


async def test_summary(client: AsyncClient) -> None:
    summary = (await client.get("/api/summary")).json()
    assert summary["total"] == 7
    assert summary["by_status"]["done"] == 2
    assert summary["blocked_titles"] == ["Migrate MySQL to RDS"]
    assert summary["unassigned"] == 2
    assert summary["percent_done"] == 28.6
