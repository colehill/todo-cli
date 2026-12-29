"""Shared, pytest-compatible helpers for the test suite."""

from __future__ import annotations

import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from todo_cli.database import Database
from todo_cli.service import TodoService

FIXED_NOW = datetime(2026, 12, 29, 12, 0, 0, tzinfo=timezone.utc)


class FixedClock:
    """Deterministic clock that can be advanced between operations."""

    def __init__(self, current: datetime = FIXED_NOW) -> None:
        self.current = current

    def __call__(self) -> datetime:
        return self.current

    def advance(self, **kwargs: float) -> datetime:
        self.current = self.current + timedelta(**kwargs)
        return self.current


class ExceptionInfo:
    """Simple holder matching the useful part of pytest's ExceptionInfo."""

    value: BaseException | None = None


@contextmanager
def raises(expected_type: type[BaseException]) -> Iterator[ExceptionInfo]:
    """Assert that a block raises *expected_type*."""

    info = ExceptionInfo()
    try:
        yield info
    except expected_type as exc:
        info.value = exc
        return
    except BaseException as exc:  # noqa: BLE001 - test helper reports mismatch
        raise AssertionError(
            f"Expected {expected_type.__name__}, got {type(exc).__name__}: {exc}"
        ) from exc
    raise AssertionError(
        f"Expected {expected_type.__name__}, but no exception was raised"
    )


@contextmanager
def temporary_database(
    *, clock: FixedClock | None = None, directory: Path | None = None
) -> Iterator[tuple[Database, Path]]:
    """Yield a file-backed database and its temporary directory."""

    if directory is not None:
        db = Database(directory / "todo.db")
        try:
            yield db, directory
        finally:
            db.close()
        return
    with tempfile.TemporaryDirectory() as tmp:
        temp_dir = Path(tmp)
        db = Database(temp_dir / "todo.db")
        try:
            yield db, temp_dir
        finally:
            db.close()


@contextmanager
def temporary_service(
    *, clock: FixedClock | None = None
) -> Iterator[tuple[TodoService, Database, Path]]:
    """Yield a service, its database, and a temporary directory."""

    active_clock = FixedClock() if clock is None else clock
    with tempfile.TemporaryDirectory() as tmp:
        temp_dir = Path(tmp)
        db = Database(temp_dir / "todo.db")
        try:
            service = TodoService(db, clock=active_clock)
            yield service, db, temp_dir
        finally:
            db.close()
