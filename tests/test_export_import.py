"""Tests for versioned JSON export and transactional import."""

from __future__ import annotations

import json
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from tests.helpers import FIXED_NOW, FixedClock, raises, temporary_service
from todo_cli.errors import ImportValidationError, StorageError, ValidationError
from todo_cli.export import (
    EXPORT_FORMAT,
    EXPORT_VERSION,
    dump_document,
    parse_export_text,
    read_json_file,
    validate_export_document,
    write_json_atomic,
)
from todo_cli.models import Priority, TaskFilter


def _document(**overrides):
    document = {
        "format": EXPORT_FORMAT,
        "version": EXPORT_VERSION,
        "exported_at": "2026-12-29T12:00:00+00:00",
        "categories": [],
        "tasks": [],
    }
    document.update(overrides)
    return document


def _task(**overrides):
    task = {
        "title": "Imported task",
        "description": "",
        "category": None,
        "priority": "medium",
        "due_date": None,
        "completed": False,
        "completed_at": None,
        "created_at": "2026-12-20T10:00:00+00:00",
        "updated_at": "2026-12-21T11:00:00+00:00",
    }
    task.update(overrides)
    return task


def test_build_export_document_shape_unicode_and_stable_order() -> None:
    with temporary_service() as (service, _, _):
        service.add_category("Empty")
        service.add_category("Work")
        service.add_task(
            "Résumé 📄",
            description="日本語 line\nsecond",
            category="Café",
            priority="urgent",
            due_date="2026-12-31",
        )
        service.add_task("No extras")
        document = service.export_data()

        assert document["format"] == EXPORT_FORMAT
        assert document["version"] == EXPORT_VERSION
        assert document["exported_at"] == "2026-12-29T12:00:00+00:00"
        assert [item["name"] for item in document["categories"]] == [
            "Café",
            "Empty",
            "Work",
        ]
        assert all("id" not in item for item in document["categories"])
        assert len(document["tasks"]) == 2
        first, second = document["tasks"]
        assert "id" not in first
        assert first == {
            "title": "Résumé 📄",
            "description": "日本語 line\nsecond",
            "category": "Café",
            "priority": "urgent",
            "due_date": "2026-12-31",
            "completed": False,
            "completed_at": None,
            "created_at": "2026-12-29T12:00:00+00:00",
            "updated_at": "2026-12-29T12:00:00+00:00",
        }
        assert second["category"] is None
        assert second["due_date"] is None


def test_export_json_text_preserves_unicode_and_ends_with_newline() -> None:
    with temporary_service() as (service, _, _):
        service.add_task("Café task", description="naïve")
        text = service.export_json_text()
        assert text.endswith("\n")
        assert "Café task" in text
        assert "naïve" in text
        assert json.loads(text)["tasks"][0]["title"] == "Café task"


def test_export_json_file_creates_parents_and_overwrites_atomically() -> None:
    clock = FixedClock()
    with temporary_service(clock=clock) as (service, _, temp_dir):
        destination = temp_dir / "nested" / "backup.json"
        first = service.export_json_file(destination)
        assert destination.exists()
        assert len(first["tasks"]) == 0
        assert list(destination.parent.iterdir()) == [destination]

        service.add_task("Persisted")
        second = service.export_json_file(destination)
        assert len(second["tasks"]) == 1
        written = json.loads(destination.read_text(encoding="utf-8"))
        assert written["tasks"][0]["title"] == "Persisted"
        assert list(destination.parent.iterdir()) == [destination]


def test_export_json_file_rejects_directory_destination_and_cleans_temp() -> None:
    with temporary_service() as (service, _, temp_dir):
        with raises(StorageError):
            service.export_json_file(temp_dir)
        assert not any(path.suffix == ".tmp" for path in temp_dir.iterdir())


def test_read_json_file_translates_file_and_encoding_errors() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        valid = root / "valid.json"
        valid.write_text('{"ok": true}', encoding="utf-8")
        assert read_json_file(valid) == '{"ok": true}'

        with raises(StorageError):
            read_json_file(root / "missing.json")

        invalid_utf8 = root / "bad.json"
        invalid_utf8.write_bytes(b"\xff\xfe\x00")
        with raises(ImportValidationError):
            read_json_file(invalid_utf8)


def test_parse_minimal_document_defaults_to_empty_collections() -> None:
    parsed = parse_export_text(
        json.dumps({"format": EXPORT_FORMAT, "version": EXPORT_VERSION}),
        now=FIXED_NOW,
    )
    assert parsed.categories == ()
    assert parsed.tasks == ()


def test_parse_rejects_invalid_json_and_nonstandard_constants() -> None:
    with raises(ImportValidationError) as caught:
        parse_export_text("{", now=FIXED_NOW)
    message = str(caught.value)
    assert "Invalid JSON" in message
    assert "line" in message and "column" in message

    with raises(ImportValidationError) as caught:
        parse_export_text(
            '{"format":"todo-cli-export","version":1,"tasks":[{"title":NaN}]}',
            now=FIXED_NOW,
        )
    assert "NaN" in str(caught.value)


def test_validate_rejects_bad_top_level_structure() -> None:
    invalid_documents = [
        [],
        {"version": 1},
        {"format": "other", "version": 1},
        {"format": EXPORT_FORMAT, "version": 2},
        {"format": EXPORT_FORMAT, "version": True},
        {"format": EXPORT_FORMAT, "version": "1"},
        _document(categories={}),
        _document(tasks="not-a-list"),
        _document(exported_at="not-a-time"),
    ]
    for document in invalid_documents:
        with raises(ImportValidationError):
            validate_export_document(document, now=FIXED_NOW)


def test_validate_rejects_duplicate_categories_case_insensitively() -> None:
    document = _document(
        categories=[{"name": "Work"}, {"name": "  WORK  "}],
    )
    with raises(ImportValidationError) as caught:
        validate_export_document(document, now=FIXED_NOW)
    assert "categories[1].name" in str(caught.value)
    assert "duplicates" in str(caught.value)


def test_validate_category_entries_and_timestamps() -> None:
    invalid_entries = [
        "Work",
        {},
        {"name": "   "},
        {"name": "x" * 51},
        {"name": "Work", "created_at": "bad"},
        {"name": "Work", "created_at": 123},
    ]
    for index, entry in enumerate(invalid_entries):
        with raises(ImportValidationError) as caught:
            validate_export_document(
                _document(categories=[entry]), now=FIXED_NOW
            )
        assert "categories[0]" in str(caught.value)


def test_validate_task_scalar_fields_report_paths() -> None:
    invalid_tasks = [
        {},
        _task(title="   "),
        _task(title="x" * 201),
        _task(description=123),
        _task(category=123),
        _task(category="   "),
        _task(priority="critical"),
        _task(due_date="tomorrow"),
        _task(due_date="2026-02-30"),
        _task(due_date=20261231),
        _task(completed="yes"),
        _task(created_at="not-a-date"),
        _task(updated_at=42),
    ]
    for task in invalid_tasks:
        with raises(ImportValidationError) as caught:
            validate_export_document(_document(tasks=[task]), now=FIXED_NOW)
        assert "tasks[0]" in str(caught.value)


def test_validate_task_timestamp_order_and_completion_consistency() -> None:
    with raises(ImportValidationError) as caught:
        validate_export_document(
            _document(
                tasks=[
                    _task(
                        created_at="2026-12-21T00:00:00+00:00",
                        updated_at="2026-12-20T00:00:00+00:00",
                    )
                ]
            ),
            now=FIXED_NOW,
        )
    assert "updated_at" in str(caught.value)

    with raises(ImportValidationError) as caught:
        validate_export_document(
            _document(
                tasks=[
                    _task(
                        completed=False,
                        completed_at="2026-12-22T00:00:00+00:00",
                    )
                ]
            ),
            now=FIXED_NOW,
        )
    assert "completed_at" in str(caught.value)

    parsed = validate_export_document(
        _document(
            tasks=[
                _task(
                    completed=True,
                    completed_at=None,
                    updated_at="2026-12-22T00:00:00+00:00",
                )
            ]
        ),
        now=FIXED_NOW,
    )
    assert parsed.tasks[0].completed is True
    assert parsed.tasks[0].completed_at == datetime(
        2026, 12, 22, tzinfo=timezone.utc
    )

    with raises(ImportValidationError):
        validate_export_document(
            _document(tasks=[_task(completed=True, completed_at="bad")]),
            now=FIXED_NOW,
        )


def test_validate_task_defaults_and_timestamp_normalization() -> None:
    parsed = validate_export_document(
        _document(
            tasks=[
                {
                    "title": "  Minimal   task ",
                    "created_at": "2026-12-29T14:00:00+02:00",
                }
            ]
        ),
        now=FIXED_NOW,
    )
    task = parsed.tasks[0]
    assert task.title == "Minimal task"
    assert task.description == ""
    assert task.category is None
    assert task.priority is Priority.MEDIUM
    assert task.due_date is None
    assert task.completed is False
    assert task.completed_at is None
    assert task.created_at == FIXED_NOW
    assert task.updated_at == FIXED_NOW


def test_validate_auto_creates_undeclared_categories_and_canonicalizes_case() -> None:
    parsed = validate_export_document(
        _document(
            categories=[{"name": "Work"}],
            tasks=[
                _task(title="One", category=" work "),
                _task(title="Two", category="New Cat"),
                _task(title="Three", category="new cat"),
            ],
        ),
        now=FIXED_NOW,
    )
    assert [category.name for category in parsed.categories] == ["Work", "New Cat"]
    assert [task.category for task in parsed.tasks] == ["Work", "New Cat", "New Cat"]
    new_cat = parsed.categories[1]
    assert new_cat.created_at == FIXED_NOW


def test_import_merge_into_empty_database_preserves_fields() -> None:
    with temporary_service() as (service, _, _):
        document = _document(
            categories=[
                {"name": "Work", "created_at": "2026-12-01T09:00:00+00:00"}
            ],
            tasks=[
                _task(
                    title="Imported",
                    description="Details",
                    category="work",
                    priority="high",
                    due_date="2026-12-31",
                    created_at="2026-12-20T10:00:00+00:00",
                    updated_at="2026-12-21T11:00:00+00:00",
                ),
                _task(
                    title="Completed import",
                    completed=True,
                    completed_at="2026-12-22T12:30:00+00:00",
                    updated_at="2026-12-22T12:30:00+00:00",
                ),
            ],
        )
        summary = service.import_json_text(dump_document(document), mode="merge")
        assert summary.to_dict() == {
            "mode": "merge",
            "dry_run": False,
            "categories_created": 1,
            "categories_reused": 0,
            "categories_removed": 0,
            "tasks_created": 2,
            "tasks_removed": 0,
        }
        categories = service.list_categories()
        assert len(categories) == 1
        assert categories[0].name == "Work"
        assert categories[0].created_at == datetime(
            2026, 12, 1, 9, 0, tzinfo=timezone.utc
        )
        tasks = service.list_tasks(TaskFilter(sort="created-asc"))
        assert [task.title for task in tasks] == ["Imported", "Completed import"]
        first, second = tasks
        assert first.category_name == "Work"
        assert first.priority is Priority.HIGH
        assert first.due_date.isoformat() == "2026-12-31"
        assert first.created_at == datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
        assert first.updated_at == datetime(2026, 12, 21, 11, 0, tzinfo=timezone.utc)
        assert second.completed is True
        assert second.completed_at == datetime(
            2026, 12, 22, 12, 30, tzinfo=timezone.utc
        )


def test_import_merge_reuses_categories_case_insensitively_and_allows_duplicates() -> None:
    with temporary_service() as (service, _, _):
        service.add_task("Existing", category="Work")
        document = _document(
            categories=[{"name": "work"}],
            tasks=[
                _task(title="Existing", category="WORK"),
                _task(title="Second duplicate", category="work"),
                _task(title="Uncategorized"),
            ],
        )
        summary = service.import_json_text(dump_document(document), mode="merge")
        assert summary.categories_created == 0
        assert summary.categories_reused == 1
        assert summary.tasks_created == 3
        categories = service.list_categories()
        assert len(categories) == 1
        assert categories[0].name == "Work"
        assert categories[0].task_count == 3
        appended = sorted(service.list_tasks(), key=lambda task: task.id)
        assert [task.title for task in appended] == [
            "Existing",
            "Existing",
            "Second duplicate",
            "Uncategorized",
        ]


def test_import_replace_removes_existing_tasks_and_categories() -> None:
    with temporary_service() as (service, _, _):
        service.add_task("Old one", category="Old")
        service.add_task("Old two", category="Other")
        document = _document(
            categories=[{"name": "Fresh"}],
            tasks=[_task(title="New", category="Fresh")],
        )
        summary = service.import_json_text(dump_document(document), mode="replace")
        assert summary.to_dict() == {
            "mode": "replace",
            "dry_run": False,
            "categories_created": 1,
            "categories_reused": 0,
            "categories_removed": 2,
            "tasks_created": 1,
            "tasks_removed": 2,
        }
        assert [category.name for category in service.list_categories()] == ["Fresh"]
        assert [task.title for task in service.list_tasks()] == ["New"]


def test_import_dry_run_merge_and_replace_report_without_mutating() -> None:
    with temporary_service() as (service, _, _):
        service.add_task("Existing", category="Work")
        before = service.export_data()
        document = _document(
            categories=[{"name": "work"}, {"name": "New"}],
            tasks=[_task(title="A"), _task(title="B")],
        )
        merge_preview = service.import_json_text(
            dump_document(document), mode="merge", dry_run=True
        )
        assert merge_preview.dry_run is True
        assert merge_preview.categories_created == 1
        assert merge_preview.categories_reused == 1
        assert merge_preview.tasks_created == 2
        assert merge_preview.tasks_removed == 0
        assert service.export_data() == before

        replace_preview = service.import_json_text(
            dump_document(document), mode="replace", dry_run=True
        )
        assert replace_preview.categories_created == 2
        assert replace_preview.categories_removed == 1
        assert replace_preview.tasks_created == 2
        assert replace_preview.tasks_removed == 1
        assert service.export_data() == before


def test_import_rejects_invalid_mode_and_dry_run_types() -> None:
    with temporary_service() as (service, _, _):
        text = dump_document(_document())
        with raises(ValidationError):
            service.import_json_text(text, mode="overwrite")
        with raises(ValidationError):
            service.import_json_text(text, dry_run=1)  # type: ignore[arg-type]


def test_export_import_replace_roundtrip_preserves_all_exported_fields() -> None:
    with temporary_service() as (source, _, _):
        source.add_category("Empty")
        source.add_category("Work")
        open_task = source.add_task(
            "Open task",
            description="Line one\nLine two",
            category="Work",
            priority="urgent",
            due_date="2027-01-15",
        )
        done_task = source.add_task("Done task", priority="low")
        source.complete_task(done_task.id)
        source_document = source.export_data()

        with temporary_service() as (target, _, _):
            summary = target.import_json_text(
                dump_document(source_document), mode="replace"
            )
            assert summary.tasks_created == 2
            target_document = target.export_data()

        assert target_document["categories"] == source_document["categories"]
        assert target_document["tasks"] == source_document["tasks"]
        assert target_document["exported_at"] == source_document["exported_at"]


def test_import_json_file_and_missing_file_errors() -> None:
    with temporary_service() as (service, _, temp_dir):
        path = temp_dir / "import.json"
        write_json_atomic(
            path,
            dump_document(
                _document(
                    categories=[{"name": "Imported"}],
                    tasks=[_task(title="From file", category="Imported")],
                )
            ),
        )
        summary = service.import_json_file(path)
        assert summary.tasks_created == 1
        assert service.list_tasks()[0].title == "From file"

        with raises(StorageError):
            service.import_json_file(temp_dir / "missing.json")


def test_import_rolls_back_all_changes_after_mid_transaction_failure() -> None:
    with temporary_service() as (service, _, _):
        original_task = service.add_task("Original", category="Original Cat")
        original_category = service.list_categories()[0]
        document = _document(
            categories=[{"name": "Replacement"}],
            tasks=[
                _task(title="Replacement one", category="Replacement"),
                _task(title="Replacement two", category="Replacement"),
            ],
        )
        original_create = service._tasks.create
        call_count = {"value": 0}

        def flaky_create(**kwargs):
            call_count["value"] += 1
            if call_count["value"] == 2:
                raise RuntimeError("simulated disk failure")
            return original_create(**kwargs)

        with patch.object(service._tasks, "create", side_effect=flaky_create):
            with raises(RuntimeError):
                service.import_json_text(dump_document(document), mode="replace")

        tasks = service.list_tasks()
        categories = service.list_categories()
        assert [task.id for task in tasks] == [original_task.id]
        assert tasks[0].title == "Original"
        assert [category.name for category in categories] == ["Original Cat"]
        assert categories[0].id == original_category.id


def test_import_empty_document_and_export_empty_database() -> None:
    with temporary_service() as (service, _, _):
        empty_export = service.export_data()
        assert empty_export["categories"] == []
        assert empty_export["tasks"] == []

        summary = service.import_json_text(
            dump_document({"format": EXPORT_FORMAT, "version": EXPORT_VERSION})
        )
        assert summary.tasks_created == 0
        assert summary.categories_created == 0
        assert service.stats().total == 0


def test_declared_categories_without_tasks_are_preserved() -> None:
    with temporary_service() as (service, _, _):
        document = _document(
            categories=[
                {"name": "Empty A", "created_at": "2026-11-01T00:00:00+00:00"},
                {"name": "Empty B"},
            ]
        )
        service.import_json_text(dump_document(document), mode="replace")
        categories = service.list_categories()
        assert [category.name for category in categories] == ["Empty A", "Empty B"]
        assert all(category.task_count == 0 for category in categories)
        assert categories[0].created_at == datetime(
            2026, 11, 1, tzinfo=timezone.utc
        )
        assert categories[1].created_at == FIXED_NOW


def test_write_json_atomic_replaces_existing_file_without_leftovers() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "data.json"
        path.write_text("old", encoding="utf-8")
        write_json_atomic(path, '{"new": true}\n')
        assert path.read_text(encoding="utf-8") == '{"new": true}\n'
        assert list(Path(tmp).iterdir()) == [path]
