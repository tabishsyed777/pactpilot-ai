"""Task planning and dependency validation Pydantic schemas."""

from __future__ import annotations

from collections import defaultdict, deque
from typing import Literal

from pydantic import BaseModel, Field, model_validator

TaskPriority = Literal["low", "medium", "high", "critical"]
TaskStatus = Literal["pending", "approved", "rejected", "completed"]


class TaskItem(BaseModel):
    """Actionable compliance task derived from verified contractual obligations."""

    task_id: str = Field(..., min_length=1)
    title: str = Field(..., min_length=1)
    description: str = Field(..., min_length=1)
    source_obligation_id: str | None = Field(default=None)
    priority: TaskPriority = Field(default="medium")
    due_date_iso: str | None = Field(default=None)
    suggested_role: str = Field(..., min_length=1)
    dependencies: list[str] = Field(default_factory=list)
    status: TaskStatus = Field(default="pending")
    acceptance_criteria: str = Field(default="")


def detect_task_cycles(tasks: list[TaskItem]) -> list[str]:
    """Return task IDs participating in a dependency cycle, or an empty list if acyclic."""
    task_ids = {task.task_id for task in tasks}
    indegree: dict[str, int] = {task.task_id: 0 for task in tasks}
    dependents: dict[str, list[str]] = defaultdict(list)

    for task in tasks:
        for dep_id in task.dependencies:
            if dep_id == task.task_id:
                return [task.task_id]
            if dep_id in task_ids:
                dependents[dep_id].append(task.task_id)
                indegree[task.task_id] += 1

    queue = deque([tid for tid, deg in indegree.items() if deg == 0])
    visited_count = 0
    while queue:
        current = queue.popleft()
        visited_count += 1
        for nxt in dependents[current]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)

    if visited_count == len(tasks):
        return []
    return sorted(tid for tid, deg in indegree.items() if deg > 0)


class CompliancePlanResult(BaseModel):
    """Actionable compliance task plan with validated DAG dependencies."""

    tasks: list[TaskItem] = Field(default_factory=list)
    checklist_summary: str = Field(default="")
    critical_path_task_ids: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_dependencies(self) -> CompliancePlanResult:
        """Ensure all task IDs are unique, dependencies exist, and no cycles exist."""
        seen_ids: set[str] = set()
        for task in self.tasks:
            if task.task_id in seen_ids:
                raise ValueError(f"Duplicate task_id detected: {task.task_id}")
            seen_ids.add(task.task_id)

        for task in self.tasks:
            for dep_id in task.dependencies:
                if dep_id not in seen_ids:
                    raise ValueError(f"Task '{task.task_id}' depends on unknown task_id '{dep_id}'")

        cycle_ids = detect_task_cycles(self.tasks)
        if cycle_ids:
            raise ValueError(f"Circular task dependency detected involving: {cycle_ids}")
        return self
