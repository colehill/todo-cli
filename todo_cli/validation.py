"""Input normalization, parsing, and text-folding helpers.

Keeping validation in one module ensures the CLI, service layer, and import
pipeline enforce exactly the same rules.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, timedelta, timezone
from typing import Any

from .errors import (
    InvalidDateError,
    InvalidPriorityError,
    ValidationError,
)
from .models import Priority, SortOption

TITLE_MAX_LENGTH = 200
DESCRIPTION_MAX_LENGTH = 5000
CATEGORY_MAX_LENGTH = 50
MAX_RELATIVE_DAYS = 36500

_WHITESPACE_RE = re.compile(r"\s+")
_RELATIVE_DATE_RE = re.compile(r"^([+-])(\d{1,5})d?$")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_SORT_ALIASES = {
    "created": SortOption.CREATED_DESC,
    "updated": SortOption.UPDATED_DESC,
    "due": SortOption.DUE_ASC,
    "priority": SortOption.PRIORITY_DESC,
    "title": SortOption.TITLE_ASC,
}

SORT_CHOICES = tuple(
    [
        "created",
        "created-desc",
        "created-asc",
        "updated",
        "updated-desc",
        "due",
        "due-asc",
        "due-desc",
        "priority",
        "priority-desc",
        "priority-asc",
        "title",
        "title-asc",
        "title-desc",
    ]
)


def _reject_control_characters(
    value: str, label: str, *, allow_whitespace_controls: bool = False
) -> None:
    if "\x00" in value:
        raise ValidationError(f"{label} must not contain NUL characters.")
    for character in value:
        codepoint = ord(character)
        if allow_whitespace_controls and character in "\t\n\r":
            continue
        if (codepoint < 32 or codepoint == 127) and character != "\x00":
            raise ValidationError(f"{label} must not contain control characters.")


def normalize_title(value: Any) -> str:
    """Normalize and validate a task title.

    Titles are single-line values: surrounding whitespace is removed and any
    internal whitespace run is collapsed to one ASCII space.
    """

    if not isinstance(value, str):
        raise ValidationError("Title must be a string.")
    _reject_control_characters(value, "Title", allow_whitespace_controls=True)
    normalized = _WHITESPACE_RE.sub(" ", value).strip()
    if not normalized:
        raise ValidationError("Title cannot be empty.")
    if len(normalized) > TITLE_MAX_LENGTH:
        raise ValidationError(
            f"Title must be at most {TITLE_MAX_LENGTH} characters long."
        )
    return normalized


def normalize_description(value: Any) -> str:
    """Normalize and validate a task description.

    Newlines are preserved, while surrounding whitespace is trimmed and NUL
    bytes are rejected.
    """

    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValidationError("Description must be a string.")
    _reject_control_characters(value, "Description", allow_whitespace_controls=True)
    normalized = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(normalized) > DESCRIPTION_MAX_LENGTH:
        raise ValidationError(
            f"Description must be at most {DESCRIPTION_MAX_LENGTH} characters long."
        )
    return normalized


def normalize_category_name(value: Any) -> str:
    """Normalize and validate a category name."""

    if not isinstance(value, str):
        raise ValidationError("Category name must be a string.")
    _reject_control_characters(value, "Category name", allow_whitespace_controls=True)
    normalized = _WHITESPACE_RE.sub(" ", value).strip()
    if not normalized:
        raise ValidationError("Category name cannot be empty.")
    if len(normalized) > CATEGORY_MAX_LENGTH:
        raise ValidationError(
            f"Category name must be at most {CATEGORY_MAX_LENGTH} characters long."
        )
    return normalized


def fold_text(value: str) -> str:
    """Case-fold text for stable, case-insensitive identity checks."""

    return value.strip().casefold()


def search_key(value: Any) -> str:
    """Normalize text for accent- and case-insensitive substring search.

    Unicode compatibility decomposition is applied and combining marks are
    removed, while non-Latin scripts such as CJK remain intact.
    """

    if value is None:
        return ""
    text = str(value)
    decomposed = unicodedata.normalize("NFKD", text)
    without_marks = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return without_marks.casefold().strip()


def search_tokens(query: str | None) -> list[str]:
    """Split a search query into normalized, non-empty tokens."""

    if query is None:
        return []
    return [token for token in (search_key(part) for part in query.split()) if token]


def escape_like(value: str) -> str:
    """Escape SQLite LIKE wildcard characters using backslash as escape."""

    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def parse_priority(value: Any) -> Priority:
    """Parse a priority from an enum member or case-insensitive string."""

    if isinstance(value, Priority):
        return value
    if not isinstance(value, str):
        raise InvalidPriorityError(
            "Priority must be one of: low, medium, high, urgent."
        )
    normalized = value.strip().lower()
    try:
        return Priority(normalized)
    except ValueError as exc:
        raise InvalidPriorityError(
            f"Invalid priority {value!r}. Choose from: low, medium, high, urgent."
        ) from exc


def parse_iso_date(value: Any, *, field_name: str = "Due date") -> date:
    """Parse a strict ``YYYY-MM-DD`` date."""

    if not isinstance(value, str):
        raise InvalidDateError(f"{field_name} must be a YYYY-MM-DD string.")
    text = value.strip()
    if not _ISO_DATE_RE.fullmatch(text):
        raise InvalidDateError(
            f"Invalid {field_name.lower()} {value!r}; expected YYYY-MM-DD."
        )
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise InvalidDateError(
            f"Invalid {field_name.lower()} {value!r}; expected a real calendar date."
        ) from exc


def parse_date(value: Any, *, today: date | None = None) -> date:
    """Parse an absolute ISO date or a small set of relative expressions.

    Accepted forms are ``YYYY-MM-DD``, ``today``, ``tomorrow``, ``yesterday``,
    and signed day offsets such as ``+7``, ``-2``, ``+7d``, or ``-2d``.
    """

    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        raise InvalidDateError(
            "Due date must be YYYY-MM-DD, today, tomorrow, yesterday, or +/-Nd."
        )
    text = value.strip().lower()
    if not text:
        raise InvalidDateError("Due date cannot be empty.")
    reference = today or datetime.now(timezone.utc).date()
    if text == "today":
        return reference
    if text == "tomorrow":
        return reference + timedelta(days=1)
    if text == "yesterday":
        return reference - timedelta(days=1)
    relative_match = _RELATIVE_DATE_RE.fullmatch(text)
    if relative_match:
        sign, raw_days = relative_match.groups()
        days = int(raw_days)
        if days > MAX_RELATIVE_DAYS:
            raise InvalidDateError(
                f"Relative date offset must be at most {MAX_RELATIVE_DAYS} days."
            )
        if sign == "-":
            days = -days
        try:
            return reference + timedelta(days=days)
        except OverflowError as exc:
            raise InvalidDateError(f"Relative date {value!r} is out of range.") from exc
    if _ISO_DATE_RE.fullmatch(text):
        try:
            return date.fromisoformat(text)
        except ValueError as exc:
            raise InvalidDateError(
                f"Invalid due date {value!r}; expected a real calendar date."
            ) from exc
    raise InvalidDateError(
        f"Invalid due date {value!r}. Use YYYY-MM-DD, today, tomorrow, "
        "yesterday, or +/-Nd."
    )


def normalize_timestamp(value: datetime) -> datetime:
    """Return a timezone-aware UTC datetime; naive values are treated as UTC."""

    if not isinstance(value, datetime):
        raise InvalidDateError("Timestamp must be a datetime value.")
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def format_timestamp(value: datetime) -> str:
    """Serialize a datetime as canonical UTC ISO 8601 (second precision)."""

    return normalize_timestamp(value).isoformat(timespec="seconds")


def parse_timestamp(value: Any, *, field_name: str = "Timestamp") -> datetime:
    """Parse an ISO 8601 timestamp and normalize it to UTC."""

    if isinstance(value, datetime):
        return normalize_timestamp(value)
    if not isinstance(value, str):
        raise InvalidDateError(f"{field_name} must be an ISO 8601 timestamp.")
    text = value.strip()
    if not text:
        raise InvalidDateError(f"{field_name} cannot be empty.")
    candidate = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError as exc:
        raise InvalidDateError(
            f"Invalid {field_name.lower()} {value!r}; expected ISO 8601."
        ) from exc
    return normalize_timestamp(parsed)


def parse_sort(value: Any) -> SortOption:
    """Parse a sort option name or convenience alias."""

    if isinstance(value, SortOption):
        return value
    if not isinstance(value, str):
        raise ValidationError(
            f"Sort must be one of: {', '.join(SORT_CHOICES)}."
        )
    normalized = value.strip().lower()
    if normalized in _SORT_ALIASES:
        return _SORT_ALIASES[normalized]
    try:
        return SortOption(normalized)
    except ValueError as exc:
        raise ValidationError(
            f"Invalid sort option {value!r}. Choose from: {', '.join(SORT_CHOICES)}."
        ) from exc


def parse_task_id(value: Any) -> int:
    """Parse and validate a positive task ID."""

    if isinstance(value, bool):
        raise ValidationError("Task ID must be a positive integer.")
    if isinstance(value, int):
        task_id = value
    elif isinstance(value, str) and value.strip().isdigit():
        task_id = int(value.strip())
    else:
        raise ValidationError("Task ID must be a positive integer.")
    if task_id < 1:
        raise ValidationError("Task ID must be a positive integer.")
    return task_id
