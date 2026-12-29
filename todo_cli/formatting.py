"""Human-readable text formatting for CLI output."""

from __future__ import annotations

from datetime import date, datetime, timezone

from .models import (
    PRIORITY_DISPLAY_ORDER,
    Category,
    ImportSummary,
    Stats,
    Task,
)
from .validation import format_timestamp


def _reference_today(today: date | None) -> date:
    return today or datetime.now(timezone.utc).date()


def format_due_label(task: Task, today: date | None = None) -> str:
    """Format a task's due date with pending overdue/today annotations."""

    if task.due_date is None:
        return "-"
    reference = _reference_today(today)
    label = task.due_date.isoformat()
    if not task.completed and task.due_date < reference:
        return f"{label} (overdue)"
    if not task.completed and task.due_date == reference:
        return f"{label} (today)"
    return label


def _format_table(headers: list[str], rows: list[list[str]]) -> str:
    widths = [
        max(len(headers[column]), *(len(row[column]) for row in rows))
        for column in range(len(headers))
    ]
    lines = [
        "  ".join(headers[column].ljust(widths[column]) for column in range(len(headers))).rstrip(),
        "  ".join("-" * width for width in widths).rstrip(),
    ]
    for row in rows:
        lines.append(
            "  ".join(
                row[column].ljust(widths[column]) for column in range(len(headers))
            ).rstrip()
        )
    return "\n".join(lines)


def format_task_table(tasks: list[Task], today: date | None = None) -> str:
    """Render a compact task table."""

    if not tasks:
        return "No tasks found."
    reference = _reference_today(today)
    rows = [
        [
            str(task.id),
            "[x]" if task.completed else "[ ]",
            task.priority.value,
            format_due_label(task, reference),
            task.category_name or "-",
            task.title,
        ]
        for task in tasks
    ]
    return _format_table(["ID", "DONE", "PRIORITY", "DUE", "CATEGORY", "TITLE"], rows)


def format_task_detail(task: Task, today: date | None = None) -> str:
    """Render all important fields of one task."""

    reference = _reference_today(today)
    status = task.status
    if task.is_overdue(reference):
        status += " (overdue)"
    elif task.is_due_today(reference):
        status += " (due today)"

    lines = [
        f"Task #{task.id}",
        f"Title:       {task.title}",
        f"Status:      {status}",
        f"Priority:    {task.priority.value}",
        f"Due:         {format_due_label(task, reference)}",
        f"Category:    {task.category_name or '-'}",
        f"Created:     {format_timestamp(task.created_at)}",
        f"Updated:     {format_timestamp(task.updated_at)}",
    ]
    if task.completed and task.completed_at is not None:
        lines.append(f"Completed:   {format_timestamp(task.completed_at)}")
    if task.description:
        lines.append("Description:")
        lines.extend(f"  {line}" for line in task.description.splitlines())
    else:
        lines.append("Description: (none)")
    return "\n".join(lines)


def format_category_line(category: Category) -> str:
    noun = "task" if category.task_count == 1 else "tasks"
    return f"Category #{category.id}: {category.name} ({category.task_count} {noun})"


def format_category_table(categories: list[Category]) -> str:
    """Render categories and their task counts."""

    if not categories:
        return "No categories yet."
    rows = [
        [str(category.id), category.name, str(category.task_count)]
        for category in categories
    ]
    return _format_table(["ID", "NAME", "TASKS"], rows)


def format_stats(stats: Stats) -> str:
    """Render aggregate statistics in a stable, scannable layout."""

    lines = [
        f"Total:           {stats.total}",
        f"Pending:         {stats.pending}",
        f"Completed:       {stats.completed}",
        f"Overdue:         {stats.overdue}",
        f"Due today:       {stats.due_today}",
        f"Completion rate: {stats.completion_rate:.1f}%",
        "",
        "By priority:",
    ]
    for priority in PRIORITY_DISPLAY_ORDER:
        lines.append(f"  {priority.value:<7} {stats.by_priority.get(priority.value, 0)}")
    lines.extend(["", "By category:"])
    if not stats.by_category:
        lines.append("  (none)")
    else:
        labels = [
            "(uncategorized)" if item.category is None else item.category
            for item in stats.by_category
        ]
        width = max(len(label) for label in labels)
        for label, item in zip(labels, stats.by_category):
            lines.append(f"  {label:<{width}}  {item.count}")
    return "\n".join(lines)


def format_import_summary(summary: ImportSummary) -> str:
    """Render the result of a merge/replace import or dry run."""

    action = "preview" if summary.dry_run else "complete"
    lines = [f"Import {action} ({summary.mode})"]
    if summary.dry_run:
        lines.append("No changes were made.")
    lines.extend(
        [
            f"Categories created: {summary.categories_created}",
            f"Categories reused:  {summary.categories_reused}",
            f"Categories removed: {summary.categories_removed}",
            f"Tasks imported:     {summary.tasks_created}",
            f"Tasks removed:      {summary.tasks_removed}",
        ]
    )
    return "\n".join(lines)


def format_deleted_category(result: dict[str, object]) -> str:
    affected = int(result["uncategorized_tasks"])
    noun = "task" if affected == 1 else "tasks"
    return (
        f"Deleted category {result['deleted']!r} "
        f"({affected} {noun} became uncategorized)."
    )
