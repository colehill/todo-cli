"""Tests for human-readable CLI formatting."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timezone

from todo_cli.formatting import (
    format_category_line,
    format_category_table,
    format_deleted_category,
    format_due_label,
    format_import_summary,
    format_stats,
    format_task_detail,
    format_task_table,
)
from todo_cli.models import (
    Category,
    CategoryCount,
    ImportSummary,
    Priority,
    Stats,
    Task,
)

UTC = timezone.utc
NOW = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
TODAY = date(2026, 12, 29)


def _task(**overrides) -> Task:
    base = Task(
        id=1,
        title="Write report",
        description="",
        category_id=None,
        category_name=None,
        priority=Priority.HIGH,
        due_date=None,
        completed=False,
        completed_at=None,
        created_at=NOW,
        updated_at=NOW,
    )
    return replace(base, **overrides)


def test_format_due_label_handles_all_states() -> None:
    assert format_due_label(_task(due_date=None), TODAY) == "-"
    assert (
        format_due_label(_task(due_date=date(2026, 12, 30)), TODAY)
        == "2026-12-30"
    )
    assert (
        format_due_label(_task(due_date=TODAY), TODAY)
        == "2026-12-29 (today)"
    )
    assert (
        format_due_label(_task(due_date=date(2026, 12, 28)), TODAY)
        == "2026-12-28 (overdue)"
    )
    completed_overdue = _task(
        due_date=date(2026, 12, 28),
        completed=True,
        completed_at=NOW,
    )
    assert format_due_label(completed_overdue, TODAY) == "2026-12-28"


def test_format_task_table_empty_message() -> None:
    assert format_task_table([], TODAY) == "No tasks found."


def test_format_task_table_rows_headers_and_annotations() -> None:
    overdue = _task(
        id=1,
        title="Overdue task",
        priority=Priority.URGENT,
        due_date=date(2026, 12, 28),
        category_id=3,
        category_name="Work",
    )
    completed = _task(
        id=2,
        title="Done task",
        priority=Priority.LOW,
        due_date=date(2026, 12, 20),
        completed=True,
        completed_at=NOW,
    )
    table = format_task_table([overdue, completed], TODAY)
    lines = table.splitlines()
    assert lines[0].split() == ["ID", "DONE", "PRIORITY", "DUE", "CATEGORY", "TITLE"]
    assert lines[1].startswith("--")
    assert "1" in lines[2] and "[ ]" in lines[2]
    assert "urgent" in lines[2]
    assert "2026-12-28 (overdue)" in lines[2]
    assert "Work" in lines[2] and "Overdue task" in lines[2]
    assert "[x]" in lines[3]
    assert "2026-12-20" in lines[3]
    assert "(overdue)" not in lines[3]
    assert "Done task" in lines[3]


def test_format_task_table_handles_unicode_and_no_category() -> None:
    task = _task(title="日本語 café 📄", priority=Priority.MEDIUM)
    table = format_task_table([task], TODAY)
    assert "日本語 café 📄" in table
    assert "  -  " in table or table.splitlines()[-1].split()[-1] == "📄"


def test_format_task_detail_pending_without_description() -> None:
    task = _task(
        id=7,
        title="Write report",
        priority=Priority.HIGH,
        due_date=None,
        category_id=None,
        category_name=None,
    )
    detail = format_task_detail(task, TODAY)
    assert detail == "\n".join(
        [
            "Task #7",
            "Title:       Write report",
            "Status:      pending",
            "Priority:    high",
            "Due:         -",
            "Category:    -",
            "Created:     2026-12-29T12:00:00+00:00",
            "Updated:     2026-12-29T12:00:00+00:00",
            "Description: (none)",
        ]
    )


def test_format_task_detail_completed_with_multiline_description() -> None:
    completed_at = datetime(2026, 12, 29, 13, 0, tzinfo=UTC)
    task = _task(
        description="First line\n\nThird line",
        category_id=2,
        category_name="Work",
        completed=True,
        completed_at=completed_at,
        updated_at=completed_at,
    )
    detail = format_task_detail(task, TODAY)
    assert "Status:      completed" in detail
    assert "Category:    Work" in detail
    assert "Completed:   2026-12-29T13:00:00+00:00" in detail
    assert "Description:\n  First line\n  \n  Third line" in detail


def test_format_task_detail_overdue_and_due_today_status() -> None:
    overdue = _task(due_date=date(2026, 12, 28))
    assert "Status:      pending (overdue)" in format_task_detail(overdue, TODAY)
    due_today = _task(due_date=TODAY)
    detail = format_task_detail(due_today, TODAY)
    assert "Status:      pending (due today)" in detail
    assert "Due:         2026-12-29 (today)" in detail


def test_category_line_and_table_formatting() -> None:
    none = Category(id=1, name="None", created_at=NOW, task_count=0)
    one = Category(id=2, name="One", created_at=NOW, task_count=1)
    many = Category(id=3, name="Many", created_at=NOW, task_count=3)
    assert format_category_line(none) == "Category #1: None (0 tasks)"
    assert format_category_line(one) == "Category #2: One (1 task)"
    assert format_category_table([]) == "No categories yet."
    table = format_category_table([one, many])
    assert table.splitlines()[0].split() == ["ID", "NAME", "TASKS"]
    assert "2" in table and "One" in table and "1" in table
    assert "Many" in table and "3" in table


def test_format_stats_empty_database() -> None:
    stats = Stats(
        total=0,
        pending=0,
        completed=0,
        overdue=0,
        due_today=0,
        completion_rate=0.0,
        by_priority={"urgent": 0, "high": 0, "medium": 0, "low": 0},
    )
    output = format_stats(stats)
    assert "Total:           0" in output
    assert "Completion rate: 0.0%" in output
    priority_lines = [line.strip().split() for line in output.splitlines() if line.startswith("  ") and line.strip().split()[0] in {"urgent", "high", "medium", "low"}]
    assert priority_lines == [
        ["urgent", "0"],
        ["high", "0"],
        ["medium", "0"],
        ["low", "0"],
    ]
    assert output.endswith("By category:\n  (none)")


def test_format_stats_populated() -> None:
    stats = Stats(
        total=5,
        pending=3,
        completed=2,
        overdue=1,
        due_today=1,
        completion_rate=40.0,
        by_priority={"low": 1, "medium": 2, "high": 1, "urgent": 1},
        by_category=(
            CategoryCount("Work", 3),
            CategoryCount("Personal", 1),
            CategoryCount(None, 1),
        ),
    )
    output = format_stats(stats)
    assert "Pending:         3" in output
    assert "Completion rate: 40.0%" in output
    assert "  urgent  1" in output
    assert "  high    1" in output
    assert "  medium  2" in output
    assert "  low     1" in output
    assert "(uncategorized)" in output
    assert "Work" in output and "3" in output


def test_format_import_summary_complete_and_dry_run() -> None:
    complete = ImportSummary(
        mode="merge",
        dry_run=False,
        categories_created=1,
        categories_reused=2,
        categories_removed=0,
        tasks_created=4,
        tasks_removed=1,
    )
    output = format_import_summary(complete)
    assert output.splitlines()[0] == "Import complete (merge)"
    assert "No changes were made." not in output
    assert "Tasks imported:     4" in output
    assert "Tasks removed:      1" in output

    preview = ImportSummary(
        mode="replace",
        dry_run=True,
        categories_created=2,
        categories_reused=0,
        categories_removed=3,
        tasks_created=5,
        tasks_removed=6,
    )
    preview_output = format_import_summary(preview)
    assert preview_output.splitlines()[0] == "Import preview (replace)"
    assert preview_output.splitlines()[1] == "No changes were made."
    assert "Categories removed: 3" in preview_output


def test_format_deleted_category_pluralization() -> None:
    assert (
        format_deleted_category(
            {"deleted": "Work", "uncategorized_tasks": 1}
        )
        == "Deleted category 'Work' (1 task became uncategorized)."
    )
    assert (
        format_deleted_category(
            {"deleted": "Work", "uncategorized_tasks": 2}
        )
        == "Deleted category 'Work' (2 tasks became uncategorized)."
    )
