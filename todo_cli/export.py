"""Versioned JSON export/import serialization and validation."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from .errors import (
    ImportValidationError,
    InvalidDateError,
    StorageError,
    ValidationError,
)
from .models import Category, Priority, Task
from .validation import (
    fold_text,
    format_timestamp,
    normalize_category_name,
    normalize_description,
    normalize_title,
    normalize_timestamp,
    parse_iso_date,
    parse_priority,
    parse_timestamp,
)

EXPORT_FORMAT = "todo-cli-export"
EXPORT_VERSION = 1


@dataclass(frozen=True, slots=True)
class ParsedCategory:
    name: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ParsedTask:
    title: str
    description: str
    category: str | None
    priority: Priority
    due_date: date | None
    completed: bool
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class ParsedImport:
    categories: tuple[ParsedCategory, ...]
    tasks: tuple[ParsedTask, ...]


def _task_export_payload(task: Task) -> dict[str, Any]:
    return {
        "title": task.title,
        "description": task.description,
        "category": task.category_name,
        "priority": task.priority.value,
        "due_date": task.due_date.isoformat() if task.due_date is not None else None,
        "completed": task.completed,
        "completed_at": (
            format_timestamp(task.completed_at)
            if task.completed_at is not None
            else None
        ),
        "created_at": format_timestamp(task.created_at),
        "updated_at": format_timestamp(task.updated_at),
    }


def build_export_document(
    categories: list[Category], tasks: list[Task], *, exported_at: datetime
) -> dict[str, Any]:
    """Build the portable, versioned export document."""

    return {
        "format": EXPORT_FORMAT,
        "version": EXPORT_VERSION,
        "exported_at": format_timestamp(exported_at),
        "categories": [
            {
                "name": category.name,
                "created_at": format_timestamp(category.created_at),
            }
            for category in categories
        ],
        "tasks": [_task_export_payload(task) for task in tasks],
    }


def dump_document(document: dict[str, Any]) -> str:
    """Serialize an export document with stable formatting and Unicode."""

    return json.dumps(document, ensure_ascii=False, indent=2) + "\n"


def write_json_atomic(path: str | Path, text: str) -> None:
    """Atomically write UTF-8 JSON text to *path*.

    The temporary file is created in the destination directory so the final
    ``os.replace`` is atomic and does not cross filesystems.
    """

    target = Path(path).expanduser()
    temporary_path: str | None = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temporary_path = handle.name
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, target)
        temporary_path = None
    except OSError as exc:
        raise StorageError(f"Could not write export file {target}: {exc}") from exc
    finally:
        if temporary_path is not None:
            try:
                Path(temporary_path).unlink()
            except OSError:
                pass


def read_json_file(path: str | Path) -> str:
    """Read a UTF-8 JSON file, translating file errors to domain errors."""

    source = Path(path).expanduser()
    try:
        return source.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ImportValidationError(
            f"Import file {source} is not valid UTF-8: {exc}"
        ) from exc
    except OSError as exc:
        raise StorageError(f"Could not read import file {source}: {exc}") from exc


def _reject_json_constant(token: str) -> None:
    raise ValueError(f"non-standard JSON constant {token!r} is not allowed")


def parse_export_text(text: str, *, now: datetime) -> ParsedImport:
    """Parse JSON text and validate it as an import document."""

    if not isinstance(text, str):
        raise ImportValidationError("Import content must be JSON text.")
    try:
        data = json.loads(text, parse_constant=_reject_json_constant)
    except json.JSONDecodeError as exc:
        raise ImportValidationError(
            f"Invalid JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}"
        ) from exc
    except ValueError as exc:
        raise ImportValidationError(f"Invalid JSON: {exc}") from exc
    return validate_export_document(data, now=now)


def _import_error(path: str, exc: Exception) -> ImportValidationError:
    return ImportValidationError(f"{path}: {exc}")


def _parse_timestamp_field(
    value: Any, path: str, *, default: datetime
) -> datetime:
    if value is None:
        return normalize_timestamp(default)
    if not isinstance(value, str):
        raise ImportValidationError(f"{path}: expected an ISO 8601 timestamp.")
    try:
        return parse_timestamp(value, field_name=path)
    except InvalidDateError as exc:
        raise ImportValidationError(str(exc)) from exc


def validate_export_document(data: Any, *, now: datetime) -> ParsedImport:
    """Validate a decoded export document and return normalized objects.

    ``categories`` and ``tasks`` may be omitted and default to empty arrays,
    which makes small hand-written imports convenient.  Categories referenced
    by tasks but not declared in the document are created automatically and
    receive ``now`` as their creation timestamp.
    """

    reference_now = normalize_timestamp(now)
    if not isinstance(data, dict):
        raise ImportValidationError("Import document must be a JSON object.")
    if data.get("format") != EXPORT_FORMAT:
        raise ImportValidationError(
            f"Unsupported import format {data.get('format')!r}; "
            f"expected {EXPORT_FORMAT!r}."
        )
    version = data.get("version")
    if isinstance(version, bool) or version != EXPORT_VERSION:
        raise ImportValidationError(
            f"Unsupported import version {version!r}; expected {EXPORT_VERSION}."
        )
    if data.get("exported_at") is not None:
        _parse_timestamp_field(data["exported_at"], "exported_at", default=reference_now)

    raw_categories = data.get("categories", [])
    if not isinstance(raw_categories, list):
        raise ImportValidationError("categories must be an array.")
    raw_tasks = data.get("tasks", [])
    if not isinstance(raw_tasks, list):
        raise ImportValidationError("tasks must be an array.")

    categories_by_key: dict[str, ParsedCategory] = {}
    for index, entry in enumerate(raw_categories):
        path = f"categories[{index}]"
        if not isinstance(entry, dict):
            raise ImportValidationError(f"{path} must be an object.")
        if "name" not in entry:
            raise ImportValidationError(f"{path}.name is required.")
        try:
            name = normalize_category_name(entry["name"])
        except ValidationError as exc:
            raise _import_error(f"{path}.name", exc) from exc
        key = fold_text(name)
        if key in categories_by_key:
            raise ImportValidationError(
                f"{path}.name duplicates category {categories_by_key[key].name!r}."
            )
        created_at = _parse_timestamp_field(
            entry.get("created_at"), f"{path}.created_at", default=reference_now
        )
        categories_by_key[key] = ParsedCategory(name=name, created_at=created_at)

    tasks: list[ParsedTask] = []
    for index, entry in enumerate(raw_tasks):
        path = f"tasks[{index}]"
        if not isinstance(entry, dict):
            raise ImportValidationError(f"{path} must be an object.")
        if "title" not in entry:
            raise ImportValidationError(f"{path}.title is required.")
        try:
            title = normalize_title(entry["title"])
        except ValidationError as exc:
            raise _import_error(f"{path}.title", exc) from exc
        try:
            description = normalize_description(entry.get("description", ""))
        except ValidationError as exc:
            raise _import_error(f"{path}.description", exc) from exc

        raw_category = entry.get("category")
        category_name: str | None = None
        if raw_category is not None:
            if not isinstance(raw_category, str):
                raise ImportValidationError(f"{path}.category must be a string or null.")
            try:
                normalized_category = normalize_category_name(raw_category)
            except ValidationError as exc:
                raise _import_error(f"{path}.category", exc) from exc
            category_key = fold_text(normalized_category)
            declared = categories_by_key.get(category_key)
            if declared is None:
                declared = ParsedCategory(
                    name=normalized_category, created_at=reference_now
                )
                categories_by_key[category_key] = declared
            category_name = declared.name

        try:
            priority = parse_priority(entry.get("priority", Priority.MEDIUM.value))
        except ValidationError as exc:
            raise _import_error(f"{path}.priority", exc) from exc

        raw_due_date = entry.get("due_date")
        if raw_due_date is None:
            due_date = None
        elif not isinstance(raw_due_date, str):
            raise ImportValidationError(f"{path}.due_date must be YYYY-MM-DD or null.")
        else:
            try:
                due_date = parse_iso_date(raw_due_date, field_name="Due date")
            except InvalidDateError as exc:
                raise _import_error(f"{path}.due_date", exc) from exc

        completed = entry.get("completed", False)
        if not isinstance(completed, bool):
            raise ImportValidationError(f"{path}.completed must be a boolean.")

        created_at = _parse_timestamp_field(
            entry.get("created_at"), f"{path}.created_at", default=reference_now
        )
        if entry.get("updated_at") is None:
            updated_at = created_at
        else:
            updated_at = _parse_timestamp_field(
                entry["updated_at"], f"{path}.updated_at", default=created_at
            )
        if updated_at < created_at:
            raise ImportValidationError(
                f"{path}.updated_at cannot be earlier than created_at."
            )

        raw_completed_at = entry.get("completed_at")
        if completed:
            if raw_completed_at is None:
                completed_at: datetime | None = updated_at
            else:
                completed_at = _parse_timestamp_field(
                    raw_completed_at, f"{path}.completed_at", default=updated_at
                )
        else:
            if raw_completed_at is not None:
                raise ImportValidationError(
                    f"{path}.completed_at must be null when completed is false."
                )
            completed_at = None

        tasks.append(
            ParsedTask(
                title=title,
                description=description,
                category=category_name,
                priority=priority,
                due_date=due_date,
                completed=completed,
                completed_at=completed_at,
                created_at=created_at,
                updated_at=updated_at,
            )
        )

    return ParsedImport(
        categories=tuple(categories_by_key.values()),
        tasks=tuple(tasks),
    )
