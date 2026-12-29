"""Tests for search semantics, filters, sorting, and pagination."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime

from tests.helpers import FIXED_NOW, FixedClock, raises, temporary_service
from todo_cli.errors import ValidationError
from todo_cli.models import Priority, TaskFilter


@contextmanager
def search_dataset():
    """Populate a deterministic five-task dataset for filter tests."""

    clock = FixedClock()
    with temporary_service(clock=clock) as (service, db, temp_dir):
        work_task = service.add_task(
            "Write Quarterly Report",
            description="Include café sales metrics",
            category="Work",
            priority="high",
            due_date="2026-12-28",
        )
        clock.advance(seconds=10)
        milk_task = service.add_task(
            "Buy milk",
            description="Organic",
            category="Errands",
            priority="low",
            due_date="2026-12-29",
        )
        clock.advance(seconds=10)
        review_task = service.add_task(
            "Review PR",
            description="Fix bug in parser",
            category="Work",
            priority="urgent",
            due_date="2026-12-31",
        )
        clock.advance(seconds=10)
        cafe_task = service.add_task(
            "Café planning",
            description="Menu 100% ready",
            category="Café",
            priority="medium",
        )
        clock.advance(seconds=10)
        legacy_task = service.add_task(
            "Legacy cleanup",
            description="Path C:\\temp\\file_name and 100%",
            priority="low",
            due_date="2026-12-20",
        )
        clock.advance(seconds=60)
        service.complete_task(review_task.id)
        yield {
            "service": service,
            "clock": clock,
            "work_task": work_task,
            "milk_task": milk_task,
            "review_task": review_task,
            "cafe_task": cafe_task,
            "legacy_task": legacy_task,
        }


def test_search_matches_title_case_insensitively() -> None:
    with search_dataset() as data:
        tasks = data["service"].search_tasks("REPORT")
        assert [task.id for task in tasks] == [data["work_task"].id]


def test_search_matches_description_and_is_accent_insensitive() -> None:
    with search_dataset() as data:
        tasks = data["service"].search_tasks("cafe sales")
        assert [task.title for task in tasks] == ["Write Quarterly Report"]
        all_cafe = data["service"].search_tasks("cafe")
        assert {task.title for task in all_cafe} == {
            "Write Quarterly Report",
            "Café planning",
        }


def test_search_matches_category_names() -> None:
    with search_dataset() as data:
        errands = data["service"].search_tasks("errands")
        assert [task.title for task in errands] == ["Buy milk"]
        work = data["service"].search_tasks("work")
        assert {task.title for task in work} == {
            "Write Quarterly Report",
            "Review PR",
        }


def test_search_multiple_tokens_require_all_tokens() -> None:
    with search_dataset() as data:
        assert len(data["service"].search_tasks("report cafe")) == 1
        assert data["service"].search_tasks("report milk") == []


def test_search_tokens_can_span_title_description_and_category() -> None:
    with search_dataset() as data:
        assert len(data["service"].search_tasks("quarterly work")) == 1
        assert len(data["service"].search_tasks("organic errands")) == 1
        assert data["service"].search_tasks("parser work") == [
            data["service"].get_task(data["review_task"].id)
        ]


def test_search_escapes_like_wildcards_and_backslash() -> None:
    with search_dataset() as data:
        percent = data["service"].search_tasks("100%")
        assert {task.title for task in percent} == {"Café planning", "Legacy cleanup"}
        underscore = data["service"].search_tasks("_")
        assert [task.title for task in underscore] == ["Legacy cleanup"]
        wildcard = data["service"].search_tasks("%")
        assert {task.title for task in wildcard} == {"Café planning", "Legacy cleanup"}
        backslash = data["service"].search_tasks("\\")
        assert [task.title for task in backslash] == ["Legacy cleanup"]
        filename = data["service"].search_tasks("file_name")
        assert [task.title for task in filename] == ["Legacy cleanup"]


def test_list_whitespace_query_returns_all_statuses() -> None:
    with search_dataset() as data:
        tasks = data["service"].list_tasks(TaskFilter(query="   "))
        assert len(tasks) == 5


def test_search_tasks_rejects_empty_query() -> None:
    with search_dataset() as data:
        for bad in ("", "   ", "\t\n"):
            with raises(ValidationError):
                data["service"].search_tasks(bad)
        with raises(ValidationError):
            data["service"].search_tasks(None)  # type: ignore[arg-type]


def test_status_filters_cover_pending_completed_and_all() -> None:
    with search_dataset() as data:
        service = data["service"]
        assert len(service.list_tasks(TaskFilter(completed=False))) == 4
        completed = service.list_tasks(TaskFilter(completed=True))
        assert [task.title for task in completed] == ["Review PR"]
        assert len(service.list_tasks(TaskFilter(completed=None))) == 5


def test_category_filter_is_case_insensitive_and_unknown_is_empty() -> None:
    with search_dataset() as data:
        service = data["service"]
        work = service.list_tasks(TaskFilter(category="WORK"))
        assert {task.title for task in work} == {"Write Quarterly Report", "Review PR"}
        assert service.list_tasks(TaskFilter(category="No such category")) == []


def test_uncategorized_filter() -> None:
    with search_dataset() as data:
        tasks = data["service"].list_tasks(TaskFilter(uncategorized=True))
        assert [task.title for task in tasks] == ["Legacy cleanup"]


def test_priority_filter() -> None:
    with search_dataset() as data:
        service = data["service"]
        urgent = service.list_tasks(TaskFilter(priority="urgent"))
        assert [task.title for task in urgent] == ["Review PR"]
        low = service.list_tasks(TaskFilter(priority=Priority.LOW))
        assert {task.title for task in low} == {"Buy milk", "Legacy cleanup"}


def test_due_date_range_is_inclusive_and_accepts_relative_dates() -> None:
    with search_dataset() as data:
        service = data["service"]
        after = service.list_tasks(TaskFilter(due_after="2026-12-29", sort="due"))
        assert [task.title for task in after] == ["Buy milk", "Review PR"]
        before = service.list_tasks(TaskFilter(due_before="today", sort="due"))
        assert [task.title for task in before] == [
            "Legacy cleanup",
            "Write Quarterly Report",
            "Buy milk",
        ]
        bounded = service.list_tasks(
            TaskFilter(
                due_after="2026-12-29", due_before="2026-12-31", sort="due"
            )
        )
        assert [task.title for task in bounded] == ["Buy milk", "Review PR"]


def test_reversed_due_range_is_rejected() -> None:
    with search_dataset() as data:
        with raises(ValidationError):
            data["service"].list_tasks(
                TaskFilter(due_after="2027-01-01", due_before="2026-12-01")
            )


def test_overdue_only_excludes_completed_today_future_and_undated() -> None:
    with search_dataset() as data:
        tasks = data["service"].list_tasks(TaskFilter(overdue_only=True, sort="due"))
        assert [task.title for task in tasks] == [
            "Legacy cleanup",
            "Write Quarterly Report",
        ]


def test_completed_and_overdue_combined_is_empty() -> None:
    with search_dataset() as data:
        assert (
            data["service"].list_tasks(
                TaskFilter(completed=True, overdue_only=True)
            )
            == []
        )


def test_combined_filters_intersect() -> None:
    with search_dataset() as data:
        tasks = data["service"].list_tasks(
            TaskFilter(
                query="report",
                category="work",
                priority="high",
                completed=False,
                due_before="2026-12-28",
            )
        )
        assert [task.title for task in tasks] == ["Write Quarterly Report"]


def test_all_sort_orders_on_service_dataset() -> None:
    with search_dataset() as data:
        service = data["service"]
        expected = {
            "created-desc": [
                "Legacy cleanup",
                "Café planning",
                "Review PR",
                "Buy milk",
                "Write Quarterly Report",
            ],
            "created-asc": [
                "Write Quarterly Report",
                "Buy milk",
                "Review PR",
                "Café planning",
                "Legacy cleanup",
            ],
            "updated-desc": [
                "Review PR",
                "Legacy cleanup",
                "Café planning",
                "Buy milk",
                "Write Quarterly Report",
            ],
            "due-asc": [
                "Legacy cleanup",
                "Write Quarterly Report",
                "Buy milk",
                "Review PR",
                "Café planning",
            ],
            "due-desc": [
                "Review PR",
                "Buy milk",
                "Write Quarterly Report",
                "Legacy cleanup",
                "Café planning",
            ],
            "title-asc": [
                "Buy milk",
                "Café planning",
                "Legacy cleanup",
                "Review PR",
                "Write Quarterly Report",
            ],
        }
        for sort, titles in expected.items():
            actual = [task.title for task in service.list_tasks(TaskFilter(sort=sort))]
            assert actual == titles, (sort, actual, titles)


def test_pagination_limit_offset_and_zero_limit() -> None:
    with search_dataset() as data:
        service = data["service"]
        page = service.list_tasks(
            TaskFilter(sort="created-asc", limit=2, offset=1)
        )
        assert [task.title for task in page] == ["Buy milk", "Review PR"]
        assert service.list_tasks(TaskFilter(limit=0)) == []
        tail = service.list_tasks(TaskFilter(sort="created-asc", offset=3))
        assert [task.title for task in tail] == ["Café planning", "Legacy cleanup"]
        assert service.list_tasks(TaskFilter(offset=99)) == []


def test_search_tasks_honors_filter_and_sort_arguments() -> None:
    with search_dataset() as data:
        service = data["service"]
        all_matches = service.search_tasks("work", sort="title-asc")
        assert [task.title for task in all_matches] == [
            "Review PR",
            "Write Quarterly Report",
        ]
        pending = service.search_tasks(
            "work", completed=False, category="WORK", sort="title-asc"
        )
        assert [task.title for task in pending] == ["Write Quarterly Report"]
        limited = service.search_tasks("a", limit=1, offset=1, sort="title-asc")
        assert len(limited) == 1
