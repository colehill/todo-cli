"""Tests for category and task SQLite repositories."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from tests.helpers import raises, temporary_database
from todo_cli.errors import (
    CategoryAlreadyExistsError,
    CategoryNotFoundError,
)
from todo_cli.models import Priority, SortOption, TaskFilter
from todo_cli.repositories import CategoryRepository, TaskRepository

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
TODAY = date(2026, 1, 15)


def _create_task(
    tasks: TaskRepository,
    title: str,
    *,
    category_id: int | None = None,
    priority: Priority = Priority.MEDIUM,
    due_date: date | None = None,
    description: str = "",
    created_at: datetime | None = None,
    updated_at: datetime | None = None,
):
    created = created_at or T0
    updated = updated_at or created
    return tasks.create(
        title=title,
        description=description,
        category_id=category_id,
        priority=priority,
        due_date=due_date,
        completed=False,
        completed_at=None,
        created_at=created,
        updated_at=updated,
    )


def test_category_create_get_find_list_and_count() -> None:
    with temporary_database() as (db, _):
        categories = CategoryRepository(db)
        work = categories.create("Work", T0)
        alpha = categories.create("alpha", T0 + timedelta(seconds=1))
        assert work.task_count == 0
        assert categories.get(work.id) == work
        assert categories.get(999) is None
        assert categories.find_by_name("WORK") == work
        assert categories.find_by_name("missing") is None
        assert [item.name for item in categories.list()] == ["alpha", "Work"]
        assert categories.count() == 2
        assert alpha.id != work.id


def test_category_get_or_create_reports_creation_flag() -> None:
    with temporary_database() as (db, _):
        categories = CategoryRepository(db)
        first, created = categories.get_or_create("Work", T0)
        second, created_again = categories.get_or_create("work", T0)
        assert created is True
        assert created_again is False
        assert second.id == first.id
        assert categories.count() == 1


def test_category_create_rejects_case_insensitive_duplicate() -> None:
    with temporary_database() as (db, _):
        categories = CategoryRepository(db)
        categories.create("Work", T0)
        with raises(CategoryAlreadyExistsError):
            categories.create("WORK", T0)


def test_category_rename_case_only_and_conflict() -> None:
    with temporary_database() as (db, _):
        categories = CategoryRepository(db)
        work = categories.create("Work", T0)
        personal = categories.create("Personal", T0)
        renamed = categories.rename(work.id, "Career")
        assert renamed.name == "Career"

        case_only = categories.rename(work.id, "CAREER")
        assert case_only.name == "CAREER"

        with raises(CategoryAlreadyExistsError):
            categories.rename(work.id, "personal")
        assert categories.get(work.id).name == "CAREER"
        assert categories.get(personal.id).name == "Personal"

        with raises(CategoryNotFoundError):
            categories.rename(999, "Nope")


def test_category_delete_uncategorizes_tasks() -> None:
    with temporary_database() as (db, _):
        categories = CategoryRepository(db)
        tasks = TaskRepository(db)
        work = categories.create("Work", T0)
        task = _create_task(tasks, "Task", category_id=work.id)
        assert tasks.get(task.id).category_name == "Work"
        assert categories.get(work.id).task_count == 1

        affected = categories.delete(work.id)
        assert affected == 1
        reloaded = tasks.get(task.id)
        assert reloaded.category_id is None
        assert reloaded.category_name is None
        assert categories.get(work.id) is None
        with raises(CategoryNotFoundError):
            categories.delete(work.id)


def test_category_delete_all_returns_count() -> None:
    with temporary_database() as (db, _):
        categories = CategoryRepository(db)
        categories.create("A", T0)
        categories.create("B", T0)
        assert categories.delete_all() == 2
        assert categories.count() == 0
        assert categories.delete_all() == 0


def test_task_create_and_get_maps_all_fields() -> None:
    with temporary_database() as (db, _):
        categories = CategoryRepository(db)
        tasks = TaskRepository(db)
        work = categories.create("Work", T0)
        task = tasks.create(
            title="Write report",
            description="Line one\nLine two",
            category_id=work.id,
            priority=Priority.HIGH,
            due_date=date(2026, 1, 20),
            completed=False,
            completed_at=None,
            created_at=T0,
            updated_at=T0 + timedelta(minutes=5),
        )
        assert task.id == 1
        assert task.title == "Write report"
        assert task.description == "Line one\nLine two"
        assert task.category_id == work.id
        assert task.category_name == "Work"
        assert task.priority is Priority.HIGH
        assert task.due_date == date(2026, 1, 20)
        assert task.completed is False
        assert task.completed_at is None
        assert task.created_at == T0
        assert task.updated_at == T0 + timedelta(minutes=5)
        assert tasks.get(task.id) == task
        assert tasks.get(999) is None


def test_task_update_replaces_editable_fields() -> None:
    with temporary_database() as (db, _):
        categories = CategoryRepository(db)
        tasks = TaskRepository(db)
        work = categories.create("Work", T0)
        task = _create_task(tasks, "Old")
        updated = tasks.update(
            task.id,
            title="New",
            description="Details",
            category_id=work.id,
            priority=Priority.URGENT,
            due_date=date(2026, 2, 1),
            updated_at=T0 + timedelta(hours=1),
        )
        assert updated.title == "New"
        assert updated.description == "Details"
        assert updated.category_name == "Work"
        assert updated.priority is Priority.URGENT
        assert updated.due_date == date(2026, 2, 1)
        assert updated.created_at == T0
        assert updated.updated_at == T0 + timedelta(hours=1)
        assert (
            tasks.update(
                999,
                title="X",
                description="",
                category_id=None,
                priority=Priority.LOW,
                due_date=None,
                updated_at=T0,
            )
            is None
        )


def test_task_set_completed_and_missing_row() -> None:
    with temporary_database() as (db, _):
        tasks = TaskRepository(db)
        task = _create_task(tasks, "Task")
        completed_at = T0 + timedelta(hours=2)
        completed = tasks.set_completed(
            task.id,
            completed=True,
            completed_at=completed_at,
            updated_at=completed_at,
        )
        assert completed.completed is True
        assert completed.completed_at == completed_at
        reopened = tasks.set_completed(
            task.id,
            completed=False,
            completed_at=None,
            updated_at=completed_at + timedelta(hours=1),
        )
        assert reopened.completed is False
        assert reopened.completed_at is None
        assert (
            tasks.set_completed(
                999,
                completed=True,
                completed_at=completed_at,
                updated_at=completed_at,
            )
            is None
        )


def test_task_delete_and_clear_completed() -> None:
    with temporary_database() as (db, _):
        tasks = TaskRepository(db)
        pending = _create_task(tasks, "Pending")
        done_one = _create_task(tasks, "Done one")
        done_two = _create_task(tasks, "Done two")
        for done in (done_one, done_two):
            tasks.set_completed(
                done.id,
                completed=True,
                completed_at=T0 + timedelta(hours=1),
                updated_at=T0 + timedelta(hours=1),
            )
        assert tasks.delete(pending.id) is True
        assert tasks.delete(pending.id) is False
        assert tasks.clear_completed() == 2
        assert tasks.clear_completed() == 0
        assert tasks.count() == 0


def _build_sort_fixture(tasks: TaskRepository) -> None:
    _create_task(
        tasks,
        "beta",
        priority=Priority.LOW,
        due_date=None,
        created_at=T0,
        updated_at=T0 + timedelta(days=1),
    )
    _create_task(
        tasks,
        "Alpha",
        priority=Priority.URGENT,
        due_date=date(2026, 1, 10),
        created_at=T0 + timedelta(days=1),
        updated_at=T0 + timedelta(days=3),
    )
    _create_task(
        tasks,
        "gamma",
        priority=Priority.HIGH,
        due_date=date(2026, 1, 5),
        created_at=T0 + timedelta(days=2),
        updated_at=T0,
    )
    _create_task(
        tasks,
        "delta",
        priority=Priority.MEDIUM,
        due_date=None,
        created_at=T0 + timedelta(days=3),
        updated_at=T0 + timedelta(days=2),
    )


def test_task_repository_all_sort_orders() -> None:
    with temporary_database() as (db, _):
        tasks = TaskRepository(db)
        _build_sort_fixture(tasks)
        expected = {
            SortOption.CREATED_DESC: [4, 3, 2, 1],
            SortOption.CREATED_ASC: [1, 2, 3, 4],
            SortOption.UPDATED_DESC: [2, 4, 1, 3],
            SortOption.DUE_ASC: [3, 2, 4, 1],
            SortOption.DUE_DESC: [2, 3, 4, 1],
            SortOption.PRIORITY_DESC: [2, 3, 4, 1],
            SortOption.PRIORITY_ASC: [1, 4, 3, 2],
            SortOption.TITLE_ASC: [2, 1, 4, 3],
            SortOption.TITLE_DESC: [3, 4, 1, 2],
        }
        for sort, expected_ids in expected.items():
            actual = [task.id for task in tasks.list(TaskFilter(sort=sort), today=TODAY)]
            assert actual == expected_ids, (sort, actual, expected_ids)


def test_task_repository_limit_offset_and_zero_limit() -> None:
    with temporary_database() as (db, _):
        tasks = TaskRepository(db)
        _build_sort_fixture(tasks)
        page = tasks.list(
            TaskFilter(sort=SortOption.CREATED_ASC, limit=2, offset=1), today=TODAY
        )
        assert [task.id for task in page] == [2, 3]
        zero = tasks.list(
            TaskFilter(sort=SortOption.CREATED_ASC, limit=0), today=TODAY
        )
        assert zero == []
        tail = tasks.list(
            TaskFilter(sort=SortOption.CREATED_ASC, offset=2), today=TODAY
        )
        assert [task.id for task in tail] == [3, 4]
        beyond = tasks.list(
            TaskFilter(sort=SortOption.CREATED_ASC, offset=20), today=TODAY
        )
        assert beyond == []


def test_task_repository_summary_counts() -> None:
    with temporary_database() as (db, _):
        tasks = TaskRepository(db)
        _create_task(tasks, "Overdue", due_date=date(2026, 1, 9))
        _create_task(tasks, "Today", due_date=date(2026, 1, 10))
        _create_task(tasks, "Future", due_date=date(2026, 1, 11))
        done_past = _create_task(tasks, "Done past", due_date=date(2026, 1, 1))
        done_none = _create_task(tasks, "Done none", due_date=None)
        for task in (done_past, done_none):
            tasks.set_completed(
                task.id,
                completed=True,
                completed_at=T0 + timedelta(hours=1),
                updated_at=T0 + timedelta(hours=1),
            )
        assert tasks.summary_counts(today=date(2026, 1, 10)) == {
            "total": 5,
            "pending": 3,
            "completed": 2,
            "overdue": 1,
            "due_today": 1,
        }


def test_task_repository_priority_and_category_counts() -> None:
    with temporary_database() as (db, _):
        categories = CategoryRepository(db)
        tasks = TaskRepository(db)
        work = categories.create("Work", T0)
        alpha = categories.create("Alpha", T0)
        _create_task(tasks, "A", category_id=work.id, priority=Priority.HIGH)
        _create_task(tasks, "B", category_id=work.id, priority=Priority.HIGH)
        _create_task(tasks, "C", category_id=alpha.id, priority=Priority.LOW)
        _create_task(tasks, "D", category_id=None, priority=Priority.URGENT)
        assert tasks.count_by_priority() == {
            "low": 1,
            "medium": 0,
            "high": 2,
            "urgent": 1,
        }
        counts = tasks.count_by_category()
        assert [(item.category, item.count) for item in counts] == [
            ("Alpha", 1),
            ("Work", 2),
            (None, 1),
        ]


def test_task_repository_all_returns_id_order() -> None:
    with temporary_database() as (db, _):
        tasks = TaskRepository(db)
        _create_task(tasks, "First", created_at=T0 + timedelta(days=5))
        _create_task(tasks, "Second", created_at=T0)
        assert [task.title for task in tasks.all()] == ["First", "Second"]
