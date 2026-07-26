"""Plain REST API over the same store the MCP server uses.

Keeping both in the project makes the comparison concrete: `POST /api/tasks` and
the `create_task` MCP tool are two front doors to `TaskStore.create`.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.models import Summary, Task, TaskCreate, TaskNotFound, TaskStatus, TaskUpdate
from app.store import TaskStore

router = APIRouter(prefix="/api", tags=["tasks"])


def get_store(request: Request) -> TaskStore:
    """Pull the store off app state so tests can swap in a fresh one."""
    return request.app.state.store


@router.get("/tasks", response_model=list[Task])
async def list_tasks(
    status_filter: TaskStatus | None = None,
    owner: str | None = None,
    tag: str | None = None,
    store: TaskStore = Depends(get_store),
) -> list[Task]:
    return await store.list(status=status_filter, owner=owner, tag=tag)


@router.get("/tasks/{task_id}", response_model=Task)
async def get_task(task_id: int, store: TaskStore = Depends(get_store)) -> Task:
    try:
        return await store.get(task_id)
    except TaskNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/tasks", response_model=Task, status_code=status.HTTP_201_CREATED)
async def create_task(payload: TaskCreate, store: TaskStore = Depends(get_store)) -> Task:
    return await store.create(payload)


@router.patch("/tasks/{task_id}", response_model=Task)
async def update_task(
    task_id: int, payload: TaskUpdate, store: TaskStore = Depends(get_store)
) -> Task:
    try:
        return await store.update(task_id, payload)
    except TaskNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/tasks/{task_id}", response_model=Task)
async def delete_task(task_id: int, store: TaskStore = Depends(get_store)) -> Task:
    try:
        return await store.delete(task_id)
    except TaskNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/summary", response_model=Summary)
async def summary(store: TaskStore = Depends(get_store)) -> Summary:
    return await store.summary()
