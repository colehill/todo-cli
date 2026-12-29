"""Tests for high-level TodoService behavior."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from tests.helpers import FIXED_NOW, FixedClock, raises, temporary_service
from todo_cli.errors import (
    CategoryAlreadyExistsError,
    CategoryNotFoundError,
    InvalidDateError,
    InvalidPriorityError,
    TaskNotFoundError,
    ValidationError,
)
from todo_cli.models import Priority, TaskFilter


def test_add_task_defaults_and_timestamps() -> None:
    with temporary_service() as (service, _, _):
        task = service.add_task("  Buy   milk  ")
        assert task.id == 1
        assert task.title == "Buy milk"
        assert task.description == ""
        assert task.category_id is None
        assert task.category_name is None
        assert task.priority is Priority.MEDIUM
        assert task.due_date is None
        assert task.completed is False
        assert task.completed_at is None
        assert task.created_at == FIXED_NOW
        assert task.updated_at == FIXED_NOW


def test_add_task_full_fields_and_normalization() -> None:
    with temporary_service() as (service, _, _):
        task = service.add_task(
            "Write\tquarterly\nreport",
            description="  First line\r\nSecond line  ",
            category="  Deep   Work ",
            priority="HIGH",
            due_date="tomorrow",
        )
        assert task.title == "Write quarterly report"
        assert task.description == "First line\nSecond line"
        assert task.category_name == "Deep Work"
        assert task.priority is Priority.HIGH
        assert task.due_date.isoformat() == "2026-12-30"


def test_add_task_auto_creates_and_reuses_categories_case_insensitively() -> None:
    with temporary_service() as (service, _, _):
        first = service.add_task("One", category="Work")
        second = service.add_task("Two", category="work")
        assert first.category_id == second.category_id
        categories = service.list_categories()
        assert len(categories) == 1
        assert categories[0].name == "Work"
        assert categories[0].task_count == 2


def test_add_task_accepts_existing_category_id_and_object() -> None:
    with temporary_service() as (service, _, _):
        work = service.add_category("Work")
        by_id = service.add_task("By ID", category=work.id)
        by_object = service.add_task("By object", category=work)
        assert by_id.category_name == "Work"
        assert by_object.category_name == "Work"
        assert service.list_categories()[0].task_count == 2


def test_add_task_string_category_is_always_a_name_not_an_id() -> None:
    with temporary_service() as (service, _, _):
        task = service.add_task("Numeric category", category="42")
        assert task.category_name == "42"
        assert service.resolve_category("42").name == "42"
        with raises(CategoryNotFoundError):
            service.resolve_category(42)


def test_add_task_validation_errors_are_atomic() -> None:
    with temporary_service() as (service, _, _):
        with raises(ValidationError):
            service.add_task("   ")
        with raises(InvalidPriorityError):
            service.add_task("Task", priority="critical")
        with raises(InvalidDateError):
            service.add_task("Task", due_date="not-a-date")
        with raises(ValidationError):
            service.add_task("Task", category="   ")
        with raises(ValidationError):
            service.add_task("Task", description=123)
        assert service.list_tasks() == []
        assert service.list_categories() == []


def test_add_category_normalizes_and_rejects_duplicates() -> None:
    with temporary_service() as (service, _, _):
        category = service.add_category("  Deep   Work ")
        assert category.name == "Deep Work"
        assert category.task_count == 0
        with raises(CategoryAlreadyExistsError):
            service.add_category("deep work")
        assert [item.name for item in service.list_categories()] == ["Deep Work"]


def test_resolve_category_by_name_id_object_and_missing() -> None:
    with temporary_service() as (service, _, _):
        work = service.add_category("Work")
        assert service.resolve_category("work").id == work.id
        assert service.resolve_category(str(work.id)).id == work.id
        assert service.resolve_category(work.id).id == work.id
        assert service.resolve_category(work).id == work.id
        with raises(CategoryNotFoundError):
            service.resolve_category("Personal")
        with raises(CategoryNotFoundError):
            service.resolve_category(999)
        with raises(CategoryNotFoundError):
            service.resolve_category(0)
        with raises(ValidationError):
            service.resolve_category("   ")
        with raises(ValidationError):
            service.resolve_category(True)
        with raises(ValidationError):
            service.resolve_category(3.5)


def test_category_name_takes_precedence_over_numeric_id() -> None:
    with temporary_service() as (service, _, _):
        numeric = service.add_category("1")
        other = service.add_category("Work")
        assert numeric.id == 1
        assert other.id == 2
        assert service.resolve_category("1").id == numeric.id
        assert service.resolve_category("2").id == other.id
        assert service.resolve_category(2).id == other.id


def test_rename_category_resolution_conflicts_and_missing() -> None:
    with temporary_service() as (service, _, _):
        work = service.add_category("Work")
        service.add_category("Personal")
        renamed = service.rename_category("work", "  Career  ")
        assert renamed.name == "Career"
        assert service.resolve_category(work.id).name == "Career"

        case_only = service.rename_category(work.id, "CAREER")
        assert case_only.name == "CAREER"

        with raises(CategoryAlreadyExistsError):
            service.rename_category(work.id, "personal")
        assert service.resolve_category(work.id).name == "CAREER"

        with raises(CategoryNotFoundError):
            service.rename_category("Missing", "Other")


def test_delete_category_uncategorizes_tasks_and_reports_count() -> None:
    with temporary_service() as (service, _, _):
        work = service.add_category("Work")
        service.add_task("One", category=work.id)
        service.add_task("Two", category=work.id)
        result = service.delete_category("work")
        assert result == {
            "deleted": "Work",
            "category_id": work.id,
            "uncategorized_tasks": 2,
        }
        assert service.list_categories() == []
        tasks = service.list_tasks()
        assert all(task.category_id is None for task in tasks)
        assert all(task.category_name is None for task in tasks)
        with raises(CategoryNotFoundError):
            service.delete_category("Work")


def test_get_task_and_invalid_ids() -> None:
    with temporary_service() as (service, _, _):
        task = service.add_task("Task")
        assert service.get_task(task.id) == task
        assert service.get_task(str(task.id)) == task
        with raises(TaskNotFoundError):
            service.get_task(999)
        with raises(ValidationError):
            service.get_task("abc")
        with raises(ValidationError):
            service.get_task(0)


def test_update_task_all_editable_fields() -> None:
    clock = FixedClock()
    with temporary_service(clock=clock) as (service, _, _):
        task = service.add_task("Original", description="Old", category="Work")
        clock.advance(hours=1)
        updated = service.update_task(
            task.id,
            title="  New   title ",
            description="New description",
            category="Personal",
            priority="urgent",
            due_date="2027-01-01",
        )
        assert updated.title == "New title"
        assert updated.description == "New description"
        assert updated.category_name == "Personal"
        assert updated.priority is Priority.URGENT
        assert updated.due_date.isoformat() == "2027-01-01"
        assert updated.created_at == FIXED_NOW
        assert updated.updated_at == FIXED_NOW + timedelta(hours=1)
        assert updated.completed is False


def test_update_task_clears_optional_fields() -> None:
    with temporary_service() as (service, _, _):
        task = service.add_task(
            "Task",
            description="Details",
            category="Work",
            due_date="2026-12-31",
        )
        updated = service.update_task(
            task.id, category=None, due_date=None, description=None
        )
        assert updated.category_id is None
        assert updated.category_name is None
        assert updated.due_date is None
        assert updated.description == ""


def test_update_task_requires_a_change_and_existing_task() -> None:
    with temporary_service() as (service, _, _):
        task = service.add_task("Task")
        with raises(ValidationError):
            service.update_task(task.id)
        with raises(TaskNotFoundError):
            service.update_task(99, title="New")
        with raises(ValidationError):
            service.update_task(task.id, title="   ")


def test_complete_and_reopen_lifecycle_is_idempotent() -> None:
    clock = FixedClock()
    with temporary_service(clock=clock) as (service, _, _):
        task = service.add_task("Task")
        clock.advance(hours=1)
        completed = service.complete_task(task.id)
        completed_time = FIXED_NOW + timedelta(hours=1)
        assert completed.completed is True
        assert completed.completed_at == completed_time
        assert completed.updated_at == completed_time

        clock.advance(hours=1)
        completed_again = service.complete_task(task.id)
        assert completed_again.completed_at == completed_time
        assert completed_again.updated_at == completed_time

        reopened = service.reopen_task(task.id)
        reopen_time = FIXED_NOW + timedelta(hours=2)
        assert reopened.completed is False
        assert reopened.completed_at is None
        assert reopened.updated_at == reopen_time

        clock.advance(minutes=30)
        reopened_again = service.reopen_task(task.id)
        assert reopened_again.updated_at == reopen_time


def test_complete_reopen_and_delete_missing_tasks() -> None:
    with temporary_service() as (service, _, _):
        with raises(TaskNotFoundError):
            service.complete_task(99)
        with raises(TaskNotFoundError):
            service.reopen_task(99)
        with raises(TaskNotFoundError):
            service.delete_task(99)


def test_delete_task_and_clear_completed() -> None:
    with temporary_service() as (service, _, _):
        one = service.add_task("One")
        two = service.add_task("Two")
        three = service.add_task("Three")
        service.complete_task(two.id)
        service.complete_task(three.id)
        deleted = service.delete_task(one.id)
        assert deleted.title == "One"
        assert service.clear_completed() == 2
        assert service.list_tasks() == []
        assert service.clear_completed() == 0


def test_list_tasks_defaults_to_all_statuses_and_filters_status() -> None:
    with temporary_service() as (service, _, _):
        pending = service.add_task("Pending")
        done = service.add_task("Done")
        service.complete_task(done.id)
        assert {task.id for task in service.list_tasks()} == {pending.id, done.id}
        assert [task.id for task in service.list_tasks(TaskFilter(completed=False))] == [
            pending.id
        ]
        assert [task.id for task in service.list_tasks(TaskFilter(completed=True))] == [
            done.id
        ]


def test_filter_normalization_accepts_strings_and_aliases() -> None:
    with temporary_service() as (service, _, _):
        service.add_task("Beta", priority="high")
        service.add_task("Alpha", priority="low")
        tasks = service.list_tasks(
            TaskFilter(priority="high", sort="title", limit=10, offset=0)
        )
        assert [task.title for task in tasks] == ["Beta"]


def test_filter_validation_rejects_inconsistent_or_negative_values() -> None:
    with temporary_service() as (service, _, _):
        invalid_filters = [
            TaskFilter(category="Work", uncategorized=True),
            TaskFilter(category="   "),
            TaskFilter(due_after="2026-12-31", due_before="2026-12-01"),
            TaskFilter(limit=-1),
            TaskFilter(offset=-1),
            TaskFilter(completed=1),  # type: ignore[arg-type]
            TaskFilter(overdue_only="yes"),  # type: ignore[arg-type]
            TaskFilter(sort="random"),
            TaskFilter(priority="critical"),
            TaskFilter(query=123),  # type: ignore[arg-type]
        ]
        for task_filter in invalid_filters:
            with raises(ValidationError):
                service.list_tasks(task_filter)


def test_stats_empty_database() -> None:
    with temporary_service() as (service, _, _):
        stats = service.stats()
        assert stats.total == 0
        assert stats.pending == 0
        assert stats.completed == 0
        assert stats.overdue == 0
        assert stats.due_today == 0
        assert stats.completion_rate == 0.0
        assert stats.by_priority == {
            "low": 0,
            "medium": 0,
            "high": 0,
            "urgent": 0,
        }
        assert stats.by_category == ()


def test_stats_populated_counts_and_groups() -> None:
    with temporary_service() as (service, _, _):
        work = service.add_category("Work")
        personal = service.add_category("Personal")
        service.add_task("Overdue high", category=work.id, priority="high", due_date="2026-12-28")
        service.add_task("Due today", category=work.id, priority="medium", due_date="today")
        service.add_task("Future urgent", category=personal.id, priority="urgent", due_date="2027-01-02")
        done_past = service.add_task("Done past", category=work.id, priority="low", due_date="2026-12-01")
        done_none = service.add_task("Done uncategorized", priority="medium")
        service.complete_task(done_past.id)
        service.complete_task(done_none.id)

        stats = service.stats()
        assert stats.total == 5
        assert stats.pending == 3
        assert stats.completed == 2
        assert stats.overdue == 1
        assert stats.due_today == 1
        assert stats.completion_rate == 40.0
        assert stats.by_priority == {
            "low": 1,
            "medium": 2,
            "high": 1,
            "urgent": 1,
        }
        assert [(item.category, item.count) for item in stats.by_category] == [
            ("Personal", 1),
            ("Work", 3),
            (None, 1),
        ]


def test_stats_completion_rate_rounding() -> None:
    with temporary_service() as (service, _, _):
        first = service.add_task("One")
        service.add_task("Two")
        service.add_task("Three")
        service.complete_task(first.id)
        assert service.stats().completion_rate == 33.3
        second = service.add_task("Four")
        service.complete_task(second.id)
        assert service.stats().completion_rate == 50.0


def test_service_clock_normalizes_offset_and_naive_datetimes() -> None:
    offset_now = datetime(
        2026, 12, 30, 0, 30, tzinfo=timezone(timedelta(hours=2))
    )
    with temporary_service(clock=FixedClock(offset_now)) as (service, _, _):
        task = service.add_task("Offset clock")
        assert task.created_at == datetime(
            2026, 12, 29, 22, 30, tzinfo=timezone.utc
        )
        assert service.today().isoformat() == "2026-12-29"

    naive_now = datetime(2026, 12, 29, 12, 0)
    with temporary_service(clock=FixedClock(naive_now)) as (service, _, _):
        task = service.add_task("Naive clock")
        assert task.created_at == FIXED_NOW
