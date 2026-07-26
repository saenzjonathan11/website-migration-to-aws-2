"""In-memory task store — the single source of truth for both protocols.

The REST router and the MCP tools call *this*, not each other. That is the whole
architectural point of the lab: MCP is another façade over your domain logic, at
the same level as HTTP. Swap the dict for SQLAlchemy and nothing above changes.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from itertools import count

from app.models import Summary, Task, TaskCreate, TaskNotFound, TaskStatus, TaskUpdate

SEED_TASKS: list[tuple[str, TaskStatus, str | None, list[str], str]] = [
    ("Inventory current on-prem services", TaskStatus.done, "priya", ["discovery"],
     "42 services catalogued in the spreadsheet."),
    ("Choose target AWS region", TaskStatus.done, "priya", ["planning"],
     "us-east-1 for latency to existing users."),
    ("Move static assets to S3 + CloudFront", TaskStatus.in_progress, "dev",
     ["s3", "cdn"], "Bucket created; cache headers still to tune."),
    ("Migrate MySQL to RDS", TaskStatus.blocked, "sam", ["rds", "data"],
     "Blocked on a maintenance window sign-off."),
    ("Terraform the VPC and subnets", TaskStatus.in_progress, "sam", ["network", "iac"], ""),
    ("Cut DNS over to the ALB", TaskStatus.todo, None, ["dns", "cutover"],
     "Do this last. Lower the TTL 24h beforehand."),
    ("Write the rollback runbook", TaskStatus.todo, None, ["ops", "risk"], ""),
]


def _now() -> datetime:
    return datetime.now(timezone.utc)


class TaskStore:
    """Async-safe in-memory store.

    The lock is not strictly required for a single-worker asyncio app (there is
    no `await` inside the critical sections), but it makes the concurrency
    contract explicit and survives someone adding real I/O later.
    """

    def __init__(self, seed: bool = True) -> None:
        self._tasks: dict[int, Task] = {}
        self._ids = count(1)
        self._lock = asyncio.Lock()
        if seed:
            for title, status, owner, tags, notes in SEED_TASKS:
                task_id = next(self._ids)
                now = _now()
                self._tasks[task_id] = Task(
                    id=task_id,
                    title=title,
                    status=status,
                    owner=owner,
                    tags=tags,
                    notes=notes,
                    created_at=now,
                    updated_at=now,
                )

    async def list(
        self,
        status: TaskStatus | None = None,
        owner: str | None = None,
        tag: str | None = None,
    ) -> list[Task]:
        async with self._lock:
            tasks = list(self._tasks.values())
        if status is not None:
            tasks = [t for t in tasks if t.status is status]
        if owner is not None:
            tasks = [t for t in tasks if (t.owner or "").lower() == owner.lower()]
        if tag is not None:
            wanted = tag.lower()
            tasks = [t for t in tasks if any(x.lower() == wanted for x in t.tags)]
        return sorted(tasks, key=lambda t: t.id)

    async def get(self, task_id: int) -> Task:
        async with self._lock:
            task = self._tasks.get(task_id)
        if task is None:
            raise TaskNotFound(task_id)
        return task

    async def create(self, payload: TaskCreate) -> Task:
        async with self._lock:
            task_id = next(self._ids)
            now = _now()
            task = Task(
                id=task_id,
                title=payload.title,
                status=TaskStatus.todo,
                owner=payload.owner,
                tags=list(payload.tags),
                notes=payload.notes,
                created_at=now,
                updated_at=now,
            )
            self._tasks[task_id] = task
        return task

    async def update(self, task_id: int, payload: TaskUpdate) -> Task:
        async with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise TaskNotFound(task_id)
            # exclude_unset is what makes "absent means leave alone" work —
            # without it, every None in the payload would wipe a field.
            changes = payload.model_dump(exclude_unset=True)
            updated = task.model_copy(update={**changes, "updated_at": _now()})
            self._tasks[task_id] = updated
        return updated

    async def append_note(self, task_id: int, note: str) -> Task:
        task = await self.get(task_id)
        stamp = _now().strftime("%Y-%m-%d %H:%M")
        joined = f"{task.notes}\n[{stamp}] {note}".strip()
        return await self.update(task_id, TaskUpdate(notes=joined))

    async def delete(self, task_id: int) -> Task:
        async with self._lock:
            task = self._tasks.pop(task_id, None)
        if task is None:
            raise TaskNotFound(task_id)
        return task

    async def search(self, query: str) -> list[Task]:
        needle = query.strip().lower()
        if not needle:
            return []
        tasks = await self.list()
        return [
            t
            for t in tasks
            if needle in t.title.lower()
            or needle in t.notes.lower()
            or any(needle in tag.lower() for tag in t.tags)
            or needle in (t.owner or "").lower()
        ]

    async def summary(self) -> Summary:
        tasks = await self.list()
        by_status = {s.value: 0 for s in TaskStatus}
        for task in tasks:
            by_status[task.status.value] += 1
        done = by_status[TaskStatus.done.value]
        return Summary(
            total=len(tasks),
            by_status=by_status,
            unassigned=sum(1 for t in tasks if not t.owner),
            blocked_titles=[t.title for t in tasks if t.status is TaskStatus.blocked],
            percent_done=round(100 * done / len(tasks), 1) if tasks else 0.0,
        )
