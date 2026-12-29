"""Tests for domain models and input validation."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

from tests.helpers import FIXED_NOW, raises
from todo_cli.errors import (
    InvalidDateError,
    InvalidPriorityError,
    ValidationError,
)
from todo_cli.models import (
    UNSET,
    PRIORITY_DISPLAY_ORDER,
    Category,
    CategoryCount,
    ImportSummary,
    Priority,
    SortOption,
    Stats,
    Task,
)
from todo_cli.validation import (
    DESCRIPTION_MAX_LENGTH,
    TITLE_MAX_LENGTH,
    escape_like,
    fold_text,
    format_timestamp,
    normalize_category_name,
    normalize_description,
    normalize_timestamp,
    normalize_title,
    parse_date,
    parse_iso_date,
    parse_priority,
    parse_sort,
    parse_task_id,
    parse_timestamp,
    search_key,
    search_tokens,
)


def test_priority_ranks_and_display_order() -> None:
    assert Priority.LOW.rank == 1
    assert Priority.MEDIUM.rank == 2
    assert Priority.HIGH.rank == 3
    assert Priority.URGENT.rank == 4
    assert PRIORITY_DISPLAY_ORDER == (
        Priority.URGENT,
        Priority.HIGH,
        Priority.MEDIUM,
        Priority.LOW,
    )


def test_parse_priority_accepts_enum_and_case_insensitive_strings() -> None:
    assert parse_priority(Priority.HIGH) is Priority.HIGH
    assert parse_priority(" urgent ") is Priority.URGENT
    assert parse_priority("Low") is Priority.LOW


def test_parse_priority_rejects_unknown_and_non_strings() -> None:
    for bad in ("critical", "", 3, None):
        with raises(InvalidPriorityError) as caught:
            parse_priority(bad)
        assert "priority" in str(caught.value).lower()


def test_normalize_title_trims_and_collapses_whitespace() -> None:
    assert normalize_title("  write\n\t quarterly   report  ") == "write quarterly report"


def test_normalize_title_accepts_exact_limit_and_rejects_overlong() -> None:
    assert len(normalize_title("x" * TITLE_MAX_LENGTH)) == TITLE_MAX_LENGTH
    with raises(ValidationError) as caught:
        normalize_title("x" * (TITLE_MAX_LENGTH + 1))
    assert "at most" in str(caught.value)


def test_normalize_title_rejects_empty_non_string_and_nul() -> None:
    for bad in ("", "   \n\t ", None, 42):
        with raises(ValidationError):
            normalize_title(bad)
    with raises(ValidationError) as caught:
        normalize_title("bad\x00title")
    assert "NUL" in str(caught.value)


def test_normalize_description_preserves_internal_newlines() -> None:
    value = "  first line\r\nsecond line\rthird line  "
    assert normalize_description(value) == "first line\nsecond line\nthird line"
    assert normalize_description(None) == ""


def test_normalize_description_limits_and_nul() -> None:
    assert len(normalize_description("d" * DESCRIPTION_MAX_LENGTH)) == DESCRIPTION_MAX_LENGTH
    with raises(ValidationError):
        normalize_description("d" * (DESCRIPTION_MAX_LENGTH + 1))
    with raises(ValidationError):
        normalize_description("bad\x00")
    with raises(ValidationError):
        normalize_description(123)


def test_normalize_category_name_rules() -> None:
    assert normalize_category_name("  Deep   Work ") == "Deep Work"
    for bad in ("", "   ", None, "x" * 51, "bad\x00name"):
        with raises(ValidationError):
            normalize_category_name(bad)


def test_parse_date_accepts_iso_and_relative_terms() -> None:
    today = date(2026, 12, 29)
    assert parse_date("2026-12-31", today=today) == date(2026, 12, 31)
    assert parse_date("today", today=today) == today
    assert parse_date("TOMORROW", today=today) == date(2026, 12, 30)
    assert parse_date("yesterday", today=today) == date(2026, 12, 28)


def test_parse_date_accepts_signed_offsets() -> None:
    today = date(2026, 12, 29)
    assert parse_date("+7", today=today) == date(2027, 1, 5)
    assert parse_date("-2", today=today) == date(2026, 12, 27)
    assert parse_date("+7d", today=today) == date(2027, 1, 5)
    assert parse_date("-0d", today=today) == today


def test_parse_date_accepts_date_and_datetime_objects() -> None:
    assert parse_date(date(2026, 1, 2)) == date(2026, 1, 2)
    value = datetime(2026, 1, 2, 23, 30, tzinfo=timezone.utc)
    assert parse_date(value) == date(2026, 1, 2)


def test_parse_date_rejects_invalid_inputs() -> None:
    today = date(2026, 12, 29)
    for bad in (
        "2026-02-30",
        "2026-1-1",
        "12/31/2026",
        "next monday",
        "+36501",
        "+100000d",
        "",
        "   ",
        123,
    ):
        with raises(InvalidDateError):
            parse_date(bad, today=today)


def test_parse_iso_date_rejects_relative_expressions() -> None:
    assert parse_iso_date("2026-12-31") == date(2026, 12, 31)
    for bad in ("today", "tomorrow", "+1d", "2026-13-01", "20260101"):
        with raises(InvalidDateError):
            parse_iso_date(bad)


def test_timestamp_parsing_and_formatting_normalize_to_utc() -> None:
    offset_value = datetime(2026, 12, 29, 14, 30, tzinfo=timezone(timedelta(hours=2)))
    assert normalize_timestamp(offset_value) == datetime(
        2026, 12, 29, 12, 30, tzinfo=timezone.utc
    )
    assert format_timestamp(offset_value) == "2026-12-29T12:30:00+00:00"
    assert parse_timestamp("2026-12-29T14:30:00+02:00") == datetime(
        2026, 12, 29, 12, 30, tzinfo=timezone.utc
    )
    assert parse_timestamp("2026-12-29T12:30:00Z") == datetime(
        2026, 12, 29, 12, 30, tzinfo=timezone.utc
    )
    assert parse_timestamp("2026-12-29T12:30:00") == datetime(
        2026, 12, 29, 12, 30, tzinfo=timezone.utc
    )


def test_parse_timestamp_rejects_invalid_values() -> None:
    for bad in ("", "   ", "yesterday", "2026-99-99T00:00:00Z", None, 123):
        with raises(InvalidDateError):
            parse_timestamp(bad)


def test_parse_sort_supports_aliases_and_canonical_names() -> None:
    assert parse_sort("created") is SortOption.CREATED_DESC
    assert parse_sort("updated") is SortOption.UPDATED_DESC
    assert parse_sort("due") is SortOption.DUE_ASC
    assert parse_sort("priority") is SortOption.PRIORITY_DESC
    assert parse_sort("title") is SortOption.TITLE_ASC
    assert parse_sort(" TITLE-DESC ") is SortOption.TITLE_DESC
    assert parse_sort(SortOption.DUE_DESC) is SortOption.DUE_DESC


def test_parse_sort_rejects_invalid_values() -> None:
    for bad in ("random", "", None, 4, "updated-asc"):
        with raises(ValidationError):
            parse_sort(bad)


def test_fold_text_and_search_key_behavior() -> None:
    assert fold_text("  Work IT  ") == "work it"
    assert fold_text("Straße") == fold_text("STRASSE")
    assert search_key("  Café Déjà Vu ") == "cafe deja vu"
    assert search_key("日本語") == "日本語"
    assert search_key(None) == ""


def test_search_tokens_split_and_normalize() -> None:
    assert search_tokens("  Café   REPORT ") == ["cafe", "report"]
    assert search_tokens("   ") == []
    assert search_tokens(None) == []


def test_escape_like_escapes_all_special_characters() -> None:
    assert escape_like("100%_ready\\now") == "100\\%\\_ready\\\\now"


def test_parse_task_id_rules() -> None:
    assert parse_task_id(1) == 1
    assert parse_task_id(" 42 ") == 42
    for bad in (0, -1, "0", "-2", "abc", True, False, None, 1.5):
        with raises(ValidationError):
            parse_task_id(bad)


def _sample_task() -> Task:
    return Task(
        id=7,
        title="Write report",
        description="Include Q4 numbers",
        category_id=2,
        category_name="Work",
        priority=Priority.HIGH,
        due_date=date(2026, 12, 28),
        completed=False,
        completed_at=None,
        created_at=FIXED_NOW - timedelta(days=2),
        updated_at=FIXED_NOW - timedelta(days=1),
    )


def test_task_overdue_and_due_today_semantics() -> None:
    task = _sample_task()
    assert task.status == "pending"
    assert task.is_overdue(date(2026, 12, 29)) is True
    assert task.is_due_today(date(2026, 12, 28)) is True
    assert task.is_overdue(date(2026, 12, 28)) is False

    completed = replace(task, completed=True, completed_at=FIXED_NOW)
    assert completed.is_overdue(date(2026, 12, 29)) is False
    assert completed.is_due_today(date(2026, 12, 28)) is False

    no_due = replace(task, due_date=None)
    assert no_due.is_overdue(date(2026, 12, 29)) is False


def test_task_to_dict_has_stable_shape() -> None:
    payload = _sample_task().to_dict(date(2026, 12, 29))
    assert payload == {
        "id": 7,
        "title": "Write report",
        "description": "Include Q4 numbers",
        "category": "Work",
        "priority": "high",
        "due_date": "2026-12-28",
        "completed": False,
        "overdue": True,
        "completed_at": None,
        "created_at": "2026-12-27T12:00:00+00:00",
        "updated_at": "2026-12-28T12:00:00+00:00",
    }


def test_category_stats_and_import_summary_to_dict() -> None:
    category = Category(
        id=3,
        name="Work",
        created_at=FIXED_NOW,
        task_count=2,
    )
    assert category.to_dict() == {
        "id": 3,
        "name": "Work",
        "task_count": 2,
        "created_at": "2026-12-29T12:00:00+00:00",
    }

    stats = Stats(
        total=2,
        pending=1,
        completed=1,
        overdue=1,
        due_today=0,
        completion_rate=50.0,
        by_priority={"urgent": 0, "high": 1, "medium": 1, "low": 0},
        by_category=(CategoryCount("Work", 1), CategoryCount(None, 1)),
    )
    assert stats.to_dict()["by_category"] == [
        {"category": "Work", "count": 1},
        {"category": None, "count": 1},
    ]

    summary = ImportSummary(
        mode="merge",
        dry_run=False,
        categories_created=1,
        categories_reused=2,
        categories_removed=0,
        tasks_created=3,
        tasks_removed=0,
    )
    assert summary.to_dict()["tasks_created"] == 3
    assert summary.to_dict()["mode"] == "merge"


def test_unset_sentinel_is_falsy_and_reprs_cleanly() -> None:
    assert not UNSET
    assert repr(UNSET) == "UNSET"
