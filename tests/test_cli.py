"""End-to-end tests for the argparse CLI."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from tests.helpers import ROOT, raises
from todo_cli.cli import main
from todo_cli.export import EXPORT_FORMAT


def run_main(
    argv: list[str],
    *,
    stdin_text: str = "",
    env: dict[str, str] | None = None,
) -> tuple[int, str, str]:
    out = StringIO()
    err = StringIO()
    with patch.dict(os.environ, env or {}, clear=False):
        code = main(
            argv,
            stdin=StringIO(stdin_text),
            stdout=out,
            stderr=err,
        )
    return code, out.getvalue(), err.getvalue()


def run_cli(
    db_path: Path,
    *args: str,
    stdin_text: str = "",
    env: dict[str, str] | None = None,
) -> tuple[int, str, str]:
    return run_main(
        ["--db", str(db_path), *args], stdin_text=stdin_text, env=env
    )


def test_no_command_prints_help_without_creating_database() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "todo.db"
        code, out, err = run_main(["--db", str(db_path)])
        assert code == 0
        assert "usage: todo" in out.lower()
        assert "add" in out and "list" in out and "export" in out
        assert err == ""
        assert not db_path.exists()


def test_version_and_help_actions_exit_zero() -> None:
    out = StringIO()
    err = StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        with raises(SystemExit) as caught:
            main(["--version"])
    assert caught.value.code == 0
    assert "todo 1.0.0" in out.getvalue()

    out = StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        with raises(SystemExit) as caught:
            main(["--help"])
    assert caught.value.code == 0
    assert "SQLite-backed" in out.getvalue()
    assert "categories" in out.getvalue()


def test_invalid_cli_arguments_exit_with_status_two() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "todo.db"
        err = StringIO()
        with redirect_stderr(err):
            with raises(SystemExit) as caught:
                main(["--db", str(db_path), "add", "Task", "--priority", "critical"])
        assert caught.value.code == 2
        assert "invalid choice" in err.getvalue().lower()
        assert not db_path.exists()

        err = StringIO()
        with redirect_stderr(err):
            with raises(SystemExit) as caught:
                main(["categories"])
        assert caught.value.code == 2


def test_init_human_and_json() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "nested" / "todo.db"
        code, out, err = run_cli(db_path, "init")
        assert code == 0 and err == ""
        assert "Initialized todo database at" in out
        assert "schema v1" in out
        assert db_path.exists()

        code, out, err = run_cli(db_path, "init", "--json")
        assert code == 0 and err == ""
        payload = json.loads(out)
        assert payload["database"] == str(db_path)
        assert payload["schema_version"] == 1


def test_full_task_lifecycle_from_cli() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "todo.db"

        code, out, err = run_cli(
            db_path,
            "add",
            "Write",
            "quarterly",
            "report",
            "--description",
            "Include Q4 numbers",
            "--category",
            "Work",
            "--priority",
            "high",
            "--due",
            "2999-12-31",
        )
        assert code == 0 and err == ""
        assert "Task #1" in out
        assert "Title:       Write quarterly report" in out
        assert "Status:      pending" in out
        assert "Priority:    high" in out
        assert "Category:    Work" in out
        assert "Include Q4 numbers" in out

        code, out, err = run_cli(db_path, "list")
        assert code == 0 and err == ""
        assert "Write quarterly report" in out
        assert "2999-12-31" in out
        assert "[ ]" in out

        code, out, err = run_cli(db_path, "show", "1")
        assert code == 0
        assert "Task #1" in out and "Include Q4 numbers" in out

        code, out, err = run_cli(
            db_path,
            "edit",
            "1",
            "--title",
            "Final report",
            "--priority",
            "urgent",
            "--category",
            "Career",
            "--due",
            "2999-12-30",
        )
        assert code == 0 and err == ""
        assert "Title:       Final report" in out
        assert "Priority:    urgent" in out
        assert "Category:    Career" in out
        assert "2999-12-30" in out

        code, out, err = run_cli(db_path, "done", "1")
        assert code == 0 and err == ""
        assert "Status:      completed" in out
        assert "Completed:" in out

        code, out, err = run_cli(db_path, "list")
        assert code == 0
        assert out.strip() == "No tasks found."

        code, out, err = run_cli(db_path, "list", "--all")
        assert code == 0
        assert "[x]" in out and "Final report" in out

        code, out, err = run_cli(db_path, "reopen", "1")
        assert code == 0
        assert "Status:      pending" in out
        assert "Completed:" not in out

        code, out, err = run_cli(db_path, "delete", "1")
        assert code == 0 and err == ""
        assert out.strip() == "Deleted task #1: Final report"

        code, out, err = run_cli(db_path, "show", "1")
        assert code == 1 and out == ""
        assert "Error: Task #1 was not found." in err


def test_status_flags_and_json_outputs() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "todo.db"
        code, out, err = run_cli(
            db_path,
            "add",
            "Pending",
            "--category",
            "Work",
            "--priority",
            "high",
            "--due",
            "2999-01-01",
            "--json",
        )
        assert code == 0 and err == ""
        pending = json.loads(out)
        assert pending["id"] == 1
        assert pending["title"] == "Pending"
        assert pending["category"] == "Work"
        assert pending["priority"] == "high"
        assert pending["completed"] is False
        assert pending["overdue"] is False

        run_cli(db_path, "add", "Completed", "--json")
        run_cli(db_path, "done", "2")

        default_list = json.loads(run_cli(db_path, "list", "--json")[1])
        completed_list = json.loads(
            run_cli(db_path, "list", "--status", "completed", "--json")[1]
        )
        all_list = json.loads(run_cli(db_path, "list", "--all", "--json")[1])
        status_all = json.loads(
            run_cli(db_path, "list", "--status", "all", "--json")[1]
        )
        assert [task["title"] for task in default_list] == ["Pending"]
        assert [task["title"] for task in completed_list] == ["Completed"]
        assert {task["title"] for task in all_list} == {"Pending", "Completed"}
        assert {task["title"] for task in status_all} == {"Pending", "Completed"}

        shown = json.loads(run_cli(db_path, "show", "1", "--json")[1])
        done = json.loads(run_cli(db_path, "done", "1", "--json")[1])
        reopened = json.loads(run_cli(db_path, "reopen", "1", "--json")[1])
        assert shown["id"] == 1
        assert done["completed"] is True and done["completed_at"] is not None
        assert reopened["completed"] is False and reopened["completed_at"] is None

        deleted = json.loads(run_cli(db_path, "delete", "1", "--json")[1])
        assert deleted["title"] == "Pending"


def test_clear_completed_human_and_json() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "todo.db"
        for title in ("One", "Two", "Three"):
            run_cli(db_path, "add", title)
        run_cli(db_path, "done", "1")
        run_cli(db_path, "done", "2")
        code, out, err = run_cli(db_path, "clear-completed")
        assert code == 0 and err == ""
        assert out.strip() == "Cleared 2 completed tasks."

        payload = json.loads(run_cli(db_path, "clear-completed", "--json")[1])
        assert payload == {"deleted": 0}


def test_search_command_filters_status_category_and_json() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "todo.db"
        run_cli(
            db_path,
            "add",
            "Quarterly report",
            "--description",
            "café sales metrics",
            "--category",
            "Work",
        )
        run_cli(db_path, "add", "Buy milk", "--category", "Errands")
        run_cli(db_path, "done", "1")

        matches = json.loads(run_cli(db_path, "search", "report", "--json")[1])
        assert [task["title"] for task in matches] == ["Quarterly report"]

        pending = json.loads(
            run_cli(db_path, "search", "report", "--status", "pending", "--json")[1]
        )
        assert pending == []

        accent = json.loads(run_cli(db_path, "search", "CAFE", "--json")[1])
        assert [task["title"] for task in accent] == ["Quarterly report"]

        category = json.loads(run_cli(db_path, "search", "work", "--json")[1])
        assert [task["title"] for task in category] == ["Quarterly report"]

        code, out, err = run_cli(db_path, "search", "does-not-exist")
        assert code == 0 and err == ""
        assert out.strip() == "No tasks found."
        assert json.loads(run_cli(db_path, "search", "does-not-exist", "--json")[1]) == []


def test_list_filters_due_dates_overdue_category_priority_and_pagination() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "todo.db"
        run_cli(
            db_path,
            "add",
            "Old task",
            "--category",
            "Work",
            "--priority",
            "high",
            "--due",
            "2000-01-01",
        )
        run_cli(
            db_path,
            "add",
            "Future task",
            "--category",
            "Personal",
            "--priority",
            "low",
            "--due",
            "2999-06-01",
        )
        run_cli(db_path, "add", "No due", "--priority", "medium")

        overdue = json.loads(run_cli(db_path, "list", "--overdue", "--json")[1])
        assert [task["title"] for task in overdue] == ["Old task"]

        uncategorized = json.loads(
            run_cli(db_path, "list", "--uncategorized", "--json")[1]
        )
        assert [task["title"] for task in uncategorized] == ["No due"]

        filtered = json.loads(
            run_cli(
                db_path,
                "list",
                "--category",
                "work",
                "--priority",
                "high",
                "--json",
            )[1]
        )
        assert [task["title"] for task in filtered] == ["Old task"]

        before = json.loads(
            run_cli(db_path, "list", "--due-before", "2100-01-01", "--json")[1]
        )
        assert [task["title"] for task in before] == ["Old task"]
        after = json.loads(
            run_cli(db_path, "list", "--due-after", "2999-01-01", "--json")[1]
        )
        assert [task["title"] for task in after] == ["Future task"]

        sorted_due = json.loads(
            run_cli(db_path, "list", "--sort", "due", "--all", "--json")[1]
        )
        assert [task["title"] for task in sorted_due] == [
            "Old task",
            "Future task",
            "No due",
        ]
        page = json.loads(
            run_cli(
                db_path,
                "list",
                "--sort",
                "due",
                "--all",
                "--limit",
                "1",
                "--offset",
                "1",
                "--json",
            )[1]
        )
        assert [task["title"] for task in page] == ["Future task"]

        code, _, err = run_cli(db_path, "list", "--due-before", "not-a-date")
        assert code == 1 and "Invalid due date" in err
        code, _, err = run_cli(
            db_path, "list", "--due-after", "2999-01-01", "--due-before", "2000-01-01"
        )
        assert code == 1 and "cannot be later" in err


def test_categories_cli_crud_and_errors() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "todo.db"
        code, out, err = run_cli(db_path, "categories", "add", "Deep", "Work")
        assert code == 0 and err == ""
        assert out.strip() == "Category #1: Deep Work (0 tasks)"

        run_cli(db_path, "add", "Task", "--category", "Deep Work")
        code, out, err = run_cli(db_path, "categories", "add", "deep work")
        assert code == 1 and "already exists" in err

        code, out, err = run_cli(db_path, "categories", "list")
        assert code == 0 and err == ""
        assert "Deep Work" in out and "TASKS" in out
        listed = json.loads(
            run_cli(db_path, "categories", "list", "--json")[1]
        )
        assert listed[0]["name"] == "Deep Work"
        assert listed[0]["task_count"] == 1

        code, out, err = run_cli(
            db_path, "categories", "rename", "Deep Work", "Career"
        )
        assert code == 0 and err == ""
        assert out.strip() == "Category #1: Career (1 task)"

        code, out, err = run_cli(
            db_path, "categories", "rename", "Career", "Deep", "Focus"
        )
        assert code == 0
        assert "Deep Focus" in out

        code, out, err = run_cli(db_path, "categories", "delete", "Deep Focus")
        assert code == 0 and err == ""
        assert "1 task became uncategorized" in out
        task = json.loads(run_cli(db_path, "show", "1", "--json")[1])
        assert task["category"] is None

        code, out, err = run_cli(db_path, "categories", "delete", "Missing")
        assert code == 1 and "was not found" in err


def test_edit_clear_optional_fields_and_no_change_error() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "todo.db"
        run_cli(
            db_path,
            "add",
            "Task",
            "--category",
            "Work",
            "--due",
            "2999-01-01",
            "--description",
            "Old description",
        )
        code, out, err = run_cli(
            db_path,
            "edit",
            "1",
            "--clear-category",
            "--clear-due",
            "--description",
            "New description",
            "--json",
        )
        assert code == 0 and err == ""
        payload = json.loads(out)
        assert payload["category"] is None
        assert payload["due_date"] is None
        assert payload["description"] == "New description"

        code, out, err = run_cli(db_path, "edit", "1")
        assert code == 1 and out == ""
        assert "At least one field" in err


def test_export_stdout_and_file_then_import_merge_replace_and_dry_run() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        source_db = root / "source.db"
        target_db = root / "target.db"
        export_path = root / "exports" / "backup.json"

        run_cli(
            source_db,
            "add",
            "Exported task",
            "--category",
            "Work",
            "--priority",
            "urgent",
            "--due",
            "2999-05-01",
        )

        code, stdout_doc, err = run_cli(source_db, "export")
        assert code == 0 and err == ""
        document = json.loads(stdout_doc)
        assert document["format"] == EXPORT_FORMAT
        assert len(document["tasks"]) == 1

        code, out, err = run_cli(source_db, "export", str(export_path))
        assert code == 0 and err == ""
        assert "Exported 1 task(s) and 1 category(ies)" in out
        assert export_path.exists()

        code, out, err = run_cli(target_db, "import", str(export_path), "--json")
        assert code == 0 and err == ""
        summary = json.loads(out)
        assert summary["mode"] == "merge"
        assert summary["tasks_created"] == 1
        imported = json.loads(run_cli(target_db, "list", "--all", "--json")[1])
        assert imported[0]["title"] == "Exported task"
        assert imported[0]["category"] == "Work"

        run_cli(target_db, "add", "Extra local task")
        code, out, err = run_cli(
            target_db, "import", str(export_path), "--replace", "--json"
        )
        assert code == 0
        summary = json.loads(out)
        assert summary["mode"] == "replace"
        assert summary["tasks_removed"] == 2
        assert summary["tasks_created"] == 1
        remaining = json.loads(run_cli(target_db, "list", "--all", "--json")[1])
        assert [task["title"] for task in remaining] == ["Exported task"]

        run_cli(target_db, "add", "Keep during preview")
        code, out, err = run_cli(
            target_db,
            "import",
            str(export_path),
            "--replace",
            "--dry-run",
            "--json",
        )
        assert code == 0
        preview = json.loads(out)
        assert preview["dry_run"] is True
        assert preview["tasks_removed"] == 2
        after_preview = json.loads(run_cli(target_db, "list", "--all", "--json")[1])
        assert {task["title"] for task in after_preview} == {
            "Exported task",
            "Keep during preview",
        }


def test_import_from_stdin_and_human_summary() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        source_db = root / "source.db"
        target_db = root / "target.db"
        run_cli(source_db, "add", "Stdin task", "--category", "Inbox")
        export_text = run_cli(source_db, "export")[1]

        code, out, err = run_cli(
            target_db, "import", "-", "--merge", stdin_text=export_text
        )
        assert code == 0 and err == ""
        assert "Import complete (merge)" in out
        assert "Tasks imported:     1" in out
        tasks = json.loads(run_cli(target_db, "list", "--all", "--json")[1])
        assert tasks[0]["title"] == "Stdin task"


def test_import_errors_for_missing_file_and_invalid_json() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        db_path = root / "todo.db"
        run_cli(db_path, "add", "Safe task")

        code, _, err = run_cli(db_path, "import", str(root / "missing.json"))
        assert code == 1 and "Could not read import file" in err

        bad_json = root / "bad.json"
        bad_json.write_text("{not json", encoding="utf-8")
        code, _, err = run_cli(db_path, "import", str(bad_json))
        assert code == 1 and "Invalid JSON" in err

        tasks = json.loads(run_cli(db_path, "list", "--all", "--json")[1])
        assert [task["title"] for task in tasks] == ["Safe task"]


def test_database_option_after_command_and_environment_variable() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        after_db = root / "after.db"
        env_db = root / "env.db"

        code, out, err = run_main(
            ["add", "After option", "--db", str(after_db), "--json"]
        )
        assert code == 0 and err == ""
        assert json.loads(out)["title"] == "After option"
        listed = json.loads(
            run_main(["list", "--db", str(after_db), "--all", "--json"])[1]
        )
        assert listed[0]["title"] == "After option"

        env = {"TODO_DB": str(env_db)}
        code, out, err = run_main(["add", "Env task", "--json"], env=env)
        assert code == 0 and err == ""
        assert env_db.exists()
        env_list = json.loads(
            run_main(["list", "--all", "--json"], env=env)[1]
        )
        assert env_list[0]["title"] == "Env task"


def test_stats_cli_human_and_json() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "todo.db"
        run_cli(db_path, "add", "Overdue", "--due", "2000-01-01", "--priority", "high")
        run_cli(db_path, "add", "Done", "--priority", "low")
        run_cli(db_path, "done", "2")

        code, out, err = run_cli(db_path, "stats")
        assert code == 0 and err == ""
        assert "Total:           2" in out
        assert "Pending:         1" in out
        assert "Completed:       1" in out
        assert "Overdue:         1" in out
        assert "Completion rate: 50.0%" in out
        assert "By priority:" in out and "By category:" in out

        payload = json.loads(run_cli(db_path, "stats", "--json")[1])
        assert payload["total"] == 2
        assert payload["pending"] == 1
        assert payload["completed"] == 1
        assert payload["overdue"] == 1
        assert payload["completion_rate"] == 50.0
        assert payload["by_priority"]["high"] == 1
        assert payload["by_category"] == [{"category": None, "count": 2}]


def test_add_and_edit_multiword_title_and_description() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "todo.db"
        code, out, err = run_cli(db_path, "add", "Buy", "milk", "and", "bread")
        assert code == 0
        assert "Title:       Buy milk and bread" in out

        code, out, err = run_cli(
            db_path,
            "edit",
            "1",
            "--description",
            "Line one\nLine two",
        )
        assert code == 0
        assert "Line one" in out and "Line two" in out


def test_add_invalid_date_returns_domain_error_exit_one() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "todo.db"
        code, out, err = run_cli(db_path, "add", "Task", "--due", "2026-02-30")
        assert code == 1 and out == ""
        assert "Error: Invalid due date" in err
        assert json.loads(run_cli(db_path, "list", "--all", "--json")[1]) == []


def test_subprocess_module_entry_point_end_to_end() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        db_path = root / "process.db"
        copy_db = root / "copy.db"
        export_path = root / "export.json"
        env = os.environ.copy()
        existing_pythonpath = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = (
            str(ROOT)
            if not existing_pythonpath
            else str(ROOT) + os.pathsep + existing_pythonpath
        )
        env["TODO_DB"] = str(db_path)

        def invoke(*args: str) -> subprocess.CompletedProcess[str]:
            result = subprocess.run(
                [sys.executable, "-m", "todo_cli", *args],
                cwd=ROOT,
                env=env,
                text=True,
                capture_output=True,
                check=False,
            )
            assert result.returncode == 0, result.stderr
            return result

        added = invoke(
            "add",
            "Subprocess task",
            "--category",
            "CLI",
            "--priority",
            "urgent",
            "--json",
        )
        assert json.loads(added.stdout)["title"] == "Subprocess task"
        assert added.stderr == ""
        listed = invoke("list", "--all", "--json")
        assert json.loads(listed.stdout)[0]["category"] == "CLI"
        exported = invoke("export", str(export_path))
        assert "Exported 1 task(s)" in exported.stdout

        copied = subprocess.run(
            [
                sys.executable,
                "-m",
                "todo_cli",
                "--db",
                str(copy_db),
                "import",
                str(export_path),
                "--replace",
                "--json",
            ],
            cwd=ROOT,
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )
        assert copied.returncode == 0, copied.stderr
        assert json.loads(copied.stdout)["tasks_created"] == 1
        copied_list = subprocess.run(
            [
                sys.executable,
                "-m",
                "todo_cli",
                "--db",
                str(copy_db),
                "list",
                "--all",
                "--json",
            ],
            cwd=ROOT,
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )
        assert copied_list.returncode == 0
        assert json.loads(copied_list.stdout)[0]["title"] == "Subprocess task"
