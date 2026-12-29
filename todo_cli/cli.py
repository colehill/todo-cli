"""Command-line argument parsing and command dispatch."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any, Sequence, TextIO

from . import __version__
from .database import Database
from .errors import TodoError
from .export import dump_document
from .formatting import (
    format_category_line,
    format_category_table,
    format_deleted_category,
    format_import_summary,
    format_stats,
    format_task_detail,
    format_task_table,
)
from .models import Priority, Task, TaskFilter
from .paths import DB_ENV_VAR, resolve_default_db_path
from .service import TodoService
from .validation import SORT_CHOICES

_PRIORITY_CHOICES = tuple(priority.value for priority in Priority)
_STATUS_CHOICES = ("pending", "completed", "all")


def _add_hidden_db_option(parser: argparse.ArgumentParser) -> None:
    """Allow --db after a subcommand without overriding an earlier value."""

    parser.add_argument(
        "--db",
        dest="db",
        default=argparse.SUPPRESS,
        metavar="PATH",
        help=argparse.SUPPRESS,
    )


def _add_json_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--json",
        dest="json_output",
        action="store_true",
        help="Emit machine-readable JSON",
    )


def _add_filter_options(
    parser: argparse.ArgumentParser,
    *,
    default_status: str,
) -> None:
    parser.add_argument(
        "--status",
        choices=_STATUS_CHOICES,
        default=default_status,
        help=f"Task status filter (default: {default_status})",
    )
    category_group = parser.add_mutually_exclusive_group()
    category_group.add_argument("-c", "--category", metavar="NAME", help="Filter by category")
    category_group.add_argument(
        "--uncategorized",
        action="store_true",
        help="Only tasks without a category",
    )
    parser.add_argument(
        "-p",
        "--priority",
        choices=_PRIORITY_CHOICES,
        help="Filter by priority",
    )
    parser.add_argument(
        "--sort",
        choices=SORT_CHOICES,
        default="created-desc",
        help="Sort order (default: created-desc)",
    )
    parser.add_argument("--limit", type=int, metavar="N", help="Maximum tasks to return")
    parser.add_argument(
        "--offset", type=int, default=0, metavar="N", help="Tasks to skip (default: 0)"
    )
    _add_json_option(parser)
    _add_hidden_db_option(parser)


def build_parser() -> argparse.ArgumentParser:
    """Construct the full ``todo`` argument parser."""

    parser = argparse.ArgumentParser(
        prog="todo",
        description="A local, SQLite-backed command-line todo manager.",
        epilog=(
            "Examples:\n"
            "  todo add 'Write release notes' --category Work --priority high --due tomorrow\n"
            "  todo list --status pending --sort due\n"
            "  todo search report --status all\n"
            "  todo export backup.json\n"
            "  todo import backup.json --replace\n\n"
            f"The database path can also be set with the {DB_ENV_VAR} environment variable."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    parser.add_argument(
        "--db",
        metavar="PATH",
        default=None,
        help=f"SQLite database path (env: {DB_ENV_VAR})",
    )
    subparsers = parser.add_subparsers(dest="command", metavar="COMMAND")

    # init ---------------------------------------------------------------
    init_parser = subparsers.add_parser(
        "init", help="Initialize the database and print its location"
    )
    _add_json_option(init_parser)
    _add_hidden_db_option(init_parser)

    # add ----------------------------------------------------------------
    add_parser = subparsers.add_parser("add", help="Add a new task")
    add_parser.add_argument("title", nargs="+", metavar="TITLE", help="Task title")
    add_parser.add_argument(
        "-d", "--description", default="", metavar="TEXT", help="Task description"
    )
    add_parser.add_argument(
        "-c",
        "--category",
        metavar="NAME",
        help="Category name (created automatically if missing)",
    )
    add_parser.add_argument(
        "-p",
        "--priority",
        choices=_PRIORITY_CHOICES,
        default=Priority.MEDIUM.value,
        help="Task priority (default: medium)",
    )
    add_parser.add_argument(
        "-u",
        "--due",
        metavar="DATE",
        help="Due date: YYYY-MM-DD, today, tomorrow, yesterday, or +/-Nd",
    )
    _add_json_option(add_parser)
    _add_hidden_db_option(add_parser)

    # list ---------------------------------------------------------------
    list_parser = subparsers.add_parser("list", help="List tasks")
    status_group = list_parser.add_mutually_exclusive_group()
    status_group.add_argument(
        "--status",
        choices=_STATUS_CHOICES,
        default=None,
        help="Task status filter (default: pending)",
    )
    status_group.add_argument(
        "--all", dest="include_all", action="store_true", help="Show pending and completed tasks"
    )
    category_group = list_parser.add_mutually_exclusive_group()
    category_group.add_argument("-c", "--category", metavar="NAME", help="Filter by category")
    category_group.add_argument(
        "--uncategorized", action="store_true", help="Only tasks without a category"
    )
    list_parser.add_argument(
        "-p", "--priority", choices=_PRIORITY_CHOICES, help="Filter by priority"
    )
    list_parser.add_argument(
        "--due-before", metavar="DATE", help="Only tasks due on or before DATE"
    )
    list_parser.add_argument(
        "--due-after", metavar="DATE", help="Only tasks due on or after DATE"
    )
    list_parser.add_argument(
        "--overdue", action="store_true", help="Only pending tasks past their due date"
    )
    list_parser.add_argument(
        "-s", "--search", metavar="QUERY", help="Filter by search query"
    )
    list_parser.add_argument(
        "--sort", choices=SORT_CHOICES, default="created-desc", help="Sort order"
    )
    list_parser.add_argument("--limit", type=int, metavar="N", help="Maximum tasks to return")
    list_parser.add_argument(
        "--offset", type=int, default=0, metavar="N", help="Tasks to skip"
    )
    _add_json_option(list_parser)
    _add_hidden_db_option(list_parser)

    # search -------------------------------------------------------------
    search_parser = subparsers.add_parser(
        "search", help="Search task titles, descriptions, and categories"
    )
    search_parser.add_argument("query", nargs="+", metavar="QUERY", help="Search terms")
    _add_filter_options(search_parser, default_status="all")

    # show ---------------------------------------------------------------
    show_parser = subparsers.add_parser("show", help="Show one task in detail")
    show_parser.add_argument("task_id", metavar="ID")
    _add_json_option(show_parser)
    _add_hidden_db_option(show_parser)

    # edit ---------------------------------------------------------------
    edit_parser = subparsers.add_parser("edit", help="Edit fields of an existing task")
    edit_parser.add_argument("task_id", metavar="ID")
    edit_parser.add_argument("--title", metavar="TITLE")
    edit_parser.add_argument("-d", "--description", metavar="TEXT")
    edit_category = edit_parser.add_mutually_exclusive_group()
    edit_category.add_argument("-c", "--category", metavar="NAME")
    edit_category.add_argument(
        "--clear-category", action="store_true", help="Remove the task's category"
    )
    edit_parser.add_argument(
        "-p", "--priority", choices=_PRIORITY_CHOICES, help="New priority"
    )
    edit_due = edit_parser.add_mutually_exclusive_group()
    edit_due.add_argument("-u", "--due", metavar="DATE", help="New due date")
    edit_due.add_argument(
        "--clear-due", action="store_true", help="Remove the task's due date"
    )
    _add_json_option(edit_parser)
    _add_hidden_db_option(edit_parser)

    # done / reopen / delete --------------------------------------------
    for name, help_text in (
        ("done", "Mark a task as completed"),
        ("reopen", "Mark a completed task as pending"),
        ("delete", "Delete a task permanently"),
    ):
        command_parser = subparsers.add_parser(name, help=help_text)
        command_parser.add_argument("task_id", metavar="ID")
        _add_json_option(command_parser)
        _add_hidden_db_option(command_parser)

    # clear-completed ----------------------------------------------------
    clear_parser = subparsers.add_parser(
        "clear-completed", help="Delete all completed tasks"
    )
    _add_json_option(clear_parser)
    _add_hidden_db_option(clear_parser)

    # stats --------------------------------------------------------------
    stats_parser = subparsers.add_parser("stats", help="Show aggregate task statistics")
    _add_json_option(stats_parser)
    _add_hidden_db_option(stats_parser)

    # categories ---------------------------------------------------------
    categories_parser = subparsers.add_parser("categories", help="Manage categories")
    _add_hidden_db_option(categories_parser)
    category_subparsers = categories_parser.add_subparsers(
        dest="categories_command", metavar="ACTION"
    )
    category_subparsers.required = True

    category_list_parser = category_subparsers.add_parser(
        "list", help="List categories and task counts"
    )
    _add_json_option(category_list_parser)
    _add_hidden_db_option(category_list_parser)

    category_add_parser = category_subparsers.add_parser(
        "add", help="Create a category"
    )
    category_add_parser.add_argument("name", nargs="+", metavar="NAME")
    _add_json_option(category_add_parser)
    _add_hidden_db_option(category_add_parser)

    category_rename_parser = category_subparsers.add_parser(
        "rename", help="Rename a category by name or ID"
    )
    category_rename_parser.add_argument("category", metavar="CATEGORY")
    category_rename_parser.add_argument("new_name", nargs="+", metavar="NEW_NAME")
    _add_json_option(category_rename_parser)
    _add_hidden_db_option(category_rename_parser)

    category_delete_parser = category_subparsers.add_parser(
        "delete", help="Delete a category; its tasks become uncategorized"
    )
    category_delete_parser.add_argument("category", metavar="CATEGORY")
    _add_json_option(category_delete_parser)
    _add_hidden_db_option(category_delete_parser)

    # export / import ----------------------------------------------------
    export_parser = subparsers.add_parser(
        "export", help="Export all data as versioned JSON"
    )
    export_parser.add_argument(
        "file",
        nargs="?",
        default="-",
        metavar="FILE",
        help="Destination path, or '-' for stdout (default: -)",
    )
    _add_hidden_db_option(export_parser)

    import_parser = subparsers.add_parser(
        "import", help="Import tasks and categories from JSON"
    )
    import_parser.add_argument(
        "file", metavar="FILE", help="Source JSON path, or '-' for stdin"
    )
    import_mode = import_parser.add_mutually_exclusive_group()
    import_mode.add_argument(
        "--merge",
        dest="mode",
        action="store_const",
        const="merge",
        help="Add imported data to existing data (default)",
    )
    import_mode.add_argument(
        "--replace",
        dest="mode",
        action="store_const",
        const="replace",
        help="Replace all existing tasks and categories",
    )
    import_parser.set_defaults(mode="merge")
    import_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate and report counts without changing the database",
    )
    _add_json_option(import_parser)
    _add_hidden_db_option(import_parser)

    return parser


def _write_json(stream: TextIO, value: Any) -> None:
    stream.write(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def _completed_from_status(status: str) -> bool | None:
    if status == "pending":
        return False
    if status == "completed":
        return True
    return None


def _task_dict(task: Task, service: TodoService) -> dict[str, Any]:
    return task.to_dict(service.today())


def _emit_task(
    task: Task,
    *,
    service: TodoService,
    args: argparse.Namespace,
    stdout: TextIO,
) -> None:
    if args.json_output:
        _write_json(stdout, _task_dict(task, service))
    else:
        stdout.write(format_task_detail(task, service.today()) + "\n")


def _dispatch(
    args: argparse.Namespace,
    *,
    service: TodoService,
    stdin: TextIO,
    stdout: TextIO,
) -> None:
    command = args.command

    if command == "init":
        if args.json_output:
            _write_json(
                stdout,
                {
                    "database": service.database.path,
                    "schema_version": service.database.schema_version,
                },
            )
        else:
            stdout.write(
                f"Initialized todo database at {service.database.path} "
                f"(schema v{service.database.schema_version}).\n"
            )
        return

    if command == "add":
        task = service.add_task(
            " ".join(args.title),
            description=args.description,
            category=args.category,
            priority=args.priority,
            due_date=args.due,
        )
        _emit_task(task, service=service, args=args, stdout=stdout)
        return

    if command == "list":
        if args.include_all:
            status = "all"
        else:
            status = args.status or "pending"
        filters = TaskFilter(
            query=args.search,
            category=args.category,
            uncategorized=args.uncategorized,
            priority=args.priority,
            completed=_completed_from_status(status),
            due_before=args.due_before,
            due_after=args.due_after,
            overdue_only=args.overdue,
            sort=args.sort,
            limit=args.limit,
            offset=args.offset,
        )
        tasks = service.list_tasks(filters)
        today = service.today()
        if args.json_output:
            _write_json(stdout, [task.to_dict(today) for task in tasks])
        else:
            stdout.write(format_task_table(tasks, today) + "\n")
        return

    if command == "search":
        tasks = service.search_tasks(
            " ".join(args.query),
            category=args.category,
            uncategorized=args.uncategorized,
            priority=args.priority,
            completed=_completed_from_status(args.status),
            sort=args.sort,
            limit=args.limit,
            offset=args.offset,
        )
        today = service.today()
        if args.json_output:
            _write_json(stdout, [task.to_dict(today) for task in tasks])
        else:
            stdout.write(format_task_table(tasks, today) + "\n")
        return

    if command == "show":
        task = service.get_task(args.task_id)
        _emit_task(task, service=service, args=args, stdout=stdout)
        return

    if command == "edit":
        changes: dict[str, object] = {}
        if args.title is not None:
            changes["title"] = args.title
        if args.description is not None:
            changes["description"] = args.description
        if args.clear_category:
            changes["category"] = None
        elif args.category is not None:
            changes["category"] = args.category
        if args.priority is not None:
            changes["priority"] = args.priority
        if args.clear_due:
            changes["due_date"] = None
        elif args.due is not None:
            changes["due_date"] = args.due
        task = service.update_task(args.task_id, **changes)
        _emit_task(task, service=service, args=args, stdout=stdout)
        return

    if command == "done":
        task = service.complete_task(args.task_id)
        _emit_task(task, service=service, args=args, stdout=stdout)
        return

    if command == "reopen":
        task = service.reopen_task(args.task_id)
        _emit_task(task, service=service, args=args, stdout=stdout)
        return

    if command == "delete":
        task = service.delete_task(args.task_id)
        if args.json_output:
            _write_json(stdout, _task_dict(task, service))
        else:
            stdout.write(f"Deleted task #{task.id}: {task.title}\n")
        return

    if command == "clear-completed":
        deleted = service.clear_completed()
        if args.json_output:
            _write_json(stdout, {"deleted": deleted})
        else:
            noun = "task" if deleted == 1 else "tasks"
            stdout.write(f"Cleared {deleted} completed {noun}.\n")
        return

    if command == "stats":
        stats = service.stats()
        if args.json_output:
            _write_json(stdout, stats.to_dict())
        else:
            stdout.write(format_stats(stats) + "\n")
        return

    if command == "categories":
        action = args.categories_command
        if action == "list":
            categories = service.list_categories()
            if args.json_output:
                _write_json(stdout, [category.to_dict() for category in categories])
            else:
                stdout.write(format_category_table(categories) + "\n")
        elif action == "add":
            category = service.add_category(" ".join(args.name))
            if args.json_output:
                _write_json(stdout, category.to_dict())
            else:
                stdout.write(format_category_line(category) + "\n")
        elif action == "rename":
            category = service.rename_category(args.category, " ".join(args.new_name))
            if args.json_output:
                _write_json(stdout, category.to_dict())
            else:
                stdout.write(format_category_line(category) + "\n")
        elif action == "delete":
            result = service.delete_category(args.category)
            if args.json_output:
                _write_json(stdout, result)
            else:
                stdout.write(format_deleted_category(result) + "\n")
        return

    if command == "export":
        if args.file == "-":
            document = service.export_data()
            stdout.write(dump_document(document))
        else:
            document = service.export_json_file(args.file)
            stdout.write(
                f"Exported {len(document['tasks'])} task(s) and "
                f"{len(document['categories'])} category(ies) to {args.file}\n"
            )
        return

    if command == "import":
        if args.file == "-":
            summary = service.import_json_text(
                stdin.read(), mode=args.mode, dry_run=args.dry_run
            )
        else:
            summary = service.import_json_file(
                args.file, mode=args.mode, dry_run=args.dry_run
            )
        if args.json_output:
            _write_json(stdout, summary.to_dict())
        else:
            stdout.write(format_import_summary(summary) + "\n")
        return

    raise AssertionError(f"Unhandled command: {command!r}")  # pragma: no cover


def main(
    argv: Sequence[str] | None = None,
    *,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    """Run the CLI and return an exit status.

    The stream parameters make the entry point easy to test without replacing
    global ``sys`` objects.
    """

    input_stream = sys.stdin if stdin is None else stdin
    output_stream = sys.stdout if stdout is None else stdout
    error_stream = sys.stderr if stderr is None else stderr

    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help(file=output_stream)
        return 0

    if args.db is not None:
        db_path = Path(args.db).expanduser()
    else:
        db_path = resolve_default_db_path()

    try:
        database = Database(db_path)
    except TodoError as exc:
        error_stream.write(f"Error: {exc}\n")
        return 1

    try:
        service = TodoService(database)
        _dispatch(
            args,
            service=service,
            stdin=input_stream,
            stdout=output_stream,
        )
        return 0
    except TodoError as exc:
        error_stream.write(f"Error: {exc}\n")
        return 1
    except sqlite3.Error as exc:
        error_stream.write(f"Error: Database error: {exc}\n")
        return 1
    finally:
        database.close()


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
