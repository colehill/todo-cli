"""Typed domain models used across the application.

The models are intentionally free of SQL and CLI concerns.  They provide
stable value objects that repositories, services, formatters, and tests can
share.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from enum import Enum
from typing import Any


class Priority(str, Enum):
    """Task priority, ordered from least to most urgent."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    URGENT = "urgent"

    @property
    def rank(self) -> int:
        """Return a numeric rank suitable for ordering."""

        return _PRIORITY_RANKS[self]


_PRIORITY_RANKS = {
    Priority.LOW: 1,
    Priority.MEDIUM: 2,
    Priority.HIGH: 3,
    Priority.URGENT: 4,
}

PRIORITY_DISPLAY_ORDER = (
    Priority.URGENT,
    Priority.HIGH,
    Priority.MEDIUM,
    Priority.LOW,
)


class SortOption(str, Enum):
    """Supported deterministic task orderings."""

    CREATED_DESC = "created-desc"
    CREATED_ASC = "created-asc"
    UPDATED_DESC = "updated-desc"
    DUE_ASC = "due-asc"
    DUE_DESC = "due-desc"
    PRIORITY_DESC = "priority-desc"
    PRIORITY_ASC = "priority-asc"
    TITLE_ASC = "title-asc"
    TITLE_DESC = "title-desc"


class _UnsetType:
    """Sentinel type used to distinguish omitted update arguments."""

    __slots__ = ()

    def __repr__(self) -> str:  # pragma: no cover - trivial representation
        return "UNSET"

    def __bool__(self) -> bool:
        return False


UNSET = _UnsetType()


def _iso_timestamp(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True, slots=True)
class Category:
    """A task category and its current task count."""

    id: int
    name: str
    created_at: datetime
    task_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "task_count": self.task_count,
            "created_at": _iso_timestamp(self.created_at),
        }


@dataclass(frozen=True, slots=True)
class Task:
    """A fully materialized task row, including its category name."""

    id: int
    title: str
    description: str
    category_id: int | None
    category_name: str | None
    priority: Priority
    due_date: date | None
    completed: bool
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime

    @property
    def status(self) -> str:
        return "completed" if self.completed else "pending"

    def is_overdue(self, today: date | None = None) -> bool:
        """Return whether the task is pending and due before *today*."""

        if self.completed or self.due_date is None:
            return False
        reference = today or datetime.now(timezone.utc).date()
        return self.due_date < reference

    def is_due_today(self, today: date | None = None) -> bool:
        """Return whether the task is pending and due on *today*."""

        if self.completed or self.due_date is None:
            return False
        reference = today or datetime.now(timezone.utc).date()
        return self.due_date == reference

    def to_dict(self, today: date | None = None) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "category": self.category_name,
            "priority": self.priority.value,
            "due_date": self.due_date.isoformat() if self.due_date else None,
            "completed": self.completed,
            "overdue": self.is_overdue(today),
            "completed_at": (
                _iso_timestamp(self.completed_at) if self.completed_at else None
            ),
            "created_at": _iso_timestamp(self.created_at),
            "updated_at": _iso_timestamp(self.updated_at),
        }


@dataclass(frozen=True, slots=True)
class TaskFilter:
    """Normalized criteria for listing and searching tasks."""

    query: str | None = None
    category: str | None = None
    uncategorized: bool = False
    priority: Priority | None = None
    completed: bool | None = None
    due_before: date | None = None
    due_after: date | None = None
    overdue_only: bool = False
    sort: SortOption = SortOption.CREATED_DESC
    limit: int | None = None
    offset: int = 0


@dataclass(frozen=True, slots=True)
class CategoryCount:
    """A category label paired with a task count."""

    category: str | None
    count: int

    def to_dict(self) -> dict[str, Any]:
        return {"category": self.category, "count": self.count}


@dataclass(frozen=True, slots=True)
class Stats:
    """Aggregate task statistics."""

    total: int
    pending: int
    completed: int
    overdue: int
    due_today: int
    completion_rate: float
    by_priority: dict[str, int] = field(default_factory=dict)
    by_category: tuple[CategoryCount, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "total": self.total,
            "pending": self.pending,
            "completed": self.completed,
            "overdue": self.overdue,
            "due_today": self.due_today,
            "completion_rate": self.completion_rate,
            "by_priority": dict(self.by_priority),
            "by_category": [item.to_dict() for item in self.by_category],
        }


@dataclass(frozen=True, slots=True)
class ImportSummary:
    """Counts describing the outcome of a JSON import."""

    mode: str
    dry_run: bool
    categories_created: int
    categories_reused: int
    categories_removed: int
    tasks_created: int
    tasks_removed: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "dry_run": self.dry_run,
            "categories_created": self.categories_created,
            "categories_reused": self.categories_reused,
            "categories_removed": self.categories_removed,
            "tasks_created": self.tasks_created,
            "tasks_removed": self.tasks_removed,
        }
