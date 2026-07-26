"""Domain models.

These Pydantic models do double duty: FastAPI turns them into the REST schema,
and the MCP SDK turns the tool signatures that reference them into JSON Schema
for `tools/list`. One definition, two protocols.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field


class TaskStatus(str, Enum):
    """Where a migration task stands.

    A `str` Enum serialises as a plain string in JSON *and* becomes an `enum`
    constraint in the generated schema, so MCP clients see the valid values.
    """

    todo = "todo"
    in_progress = "in_progress"
    blocked = "blocked"
    done = "done"


class TaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200, description="What needs doing")
    owner: str | None = Field(default=None, description="Person accountable for the task")
    tags: list[str] = Field(default_factory=list, description="Free-form labels, e.g. 'dns', 'rds'")
    notes: str = Field(default="", description="Running log of context and decisions")


class TaskUpdate(BaseModel):
    """Every field optional — absent means "leave alone"."""

    title: str | None = Field(default=None, min_length=1, max_length=200)
    status: TaskStatus | None = None
    owner: str | None = None
    tags: list[str] | None = None
    notes: str | None = None


class Task(BaseModel):
    id: int
    title: str
    status: TaskStatus
    owner: str | None
    tags: list[str]
    notes: str
    created_at: datetime
    updated_at: datetime


class Summary(BaseModel):
    """Aggregate view — handy as both a REST endpoint and an MCP resource."""

    total: int
    by_status: dict[str, int]
    unassigned: int
    blocked_titles: list[str]
    percent_done: float


class TaskNotFound(Exception):
    """Raised by the store; translated to a 404 in REST and a tool error in MCP."""

    def __init__(self, task_id: int) -> None:
        super().__init__(f"No task with id {task_id}")
        self.task_id = task_id
