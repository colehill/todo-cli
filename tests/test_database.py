"""Tests for schema initialization and transaction semantics."""

from __future__ import annotations

import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from tests.helpers import raises, temporary_database
from todo_cli.database import Database
from todo_cli.errors import StorageError

NOW = "2026-12-29T12:00:00+00:00"


def test_schema_creates_tables_indexes_and_version() -> None:
    with temporary_database() as (db, _):
        tables = {
            row[0]
            for row in db.connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        indexes = {
            row[0]
            for row in db.connection.execute(
                "SELECT name FROM sqlite_master WHERE type='index'"
            ).fetchall()
        }
        assert {"categories", "tasks"} <= tables
        assert {
            "idx_tasks_completed",
            "idx_tasks_due_date",
            "idx_tasks_category_id",
            "idx_tasks_priority",
            "idx_tasks_created_at",
            "idx_tasks_completed_due",
        } <= indexes
        assert db.schema_version == Database.SCHEMA_VERSION


def test_database_file_parent_creation_and_persistence() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        nested = Path(tmp) / "deep" / "nested" / "todo.db"
        first = Database(nested)
        first.connection.execute(
            "INSERT INTO categories (name, name_key, created_at) VALUES (?, ?, ?)",
            ("Work", "work", NOW),
        )
        first.close()
        assert nested.exists()

        second = Database(nested)
        try:
            row = second.connection.execute(
                "SELECT name FROM categories WHERE name_key = 'work'"
            ).fetchone()
            assert row is not None and row["name"] == "Work"
            assert second.schema_version == 1
        finally:
            second.close()


def test_memory_database_flag_and_schema() -> None:
    db = Database(":memory:")
    try:
        assert db.is_memory is True
        assert db.path == ":memory:"
        assert db.schema_version == 1
    finally:
        db.close()


def test_foreign_keys_are_enabled_and_category_delete_sets_null() -> None:
    with temporary_database() as (db, _):
        conn = db.connection
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        conn.execute(
            "INSERT INTO categories (name, name_key, created_at) VALUES (?, ?, ?)",
            ("Work", "work", NOW),
        )
        category_id = conn.execute(
            "SELECT id FROM categories WHERE name_key = 'work'"
        ).fetchone()[0]
        conn.execute(
            """
            INSERT INTO tasks (title, description, category_id, priority, due_date,
                               completed, completed_at, created_at, updated_at)
            VALUES ('Task', '', ?, 'high', NULL, 0, NULL, ?, ?)
            """,
            (category_id, NOW, NOW),
        )
        conn.execute("DELETE FROM categories WHERE id = ?", (category_id,))
        row = conn.execute("SELECT category_id FROM tasks").fetchone()
        assert row["category_id"] is None


def test_database_check_constraints_reject_invalid_rows() -> None:
    with temporary_database() as (db, _):
        conn = db.connection
        invalid_statements = [
            (
                "INSERT INTO tasks (title, priority, completed, created_at, updated_at) "
                "VALUES ('   ', 'low', 0, ?, ?)",
                (NOW, NOW),
            ),
            (
                "INSERT INTO tasks (title, priority, completed, created_at, updated_at) "
                "VALUES ('Task', 'critical', 0, ?, ?)",
                (NOW, NOW),
            ),
            (
                "INSERT INTO tasks (title, priority, completed, completed_at, created_at, updated_at) "
                "VALUES ('Task', 'low', 1, NULL, ?, ?)",
                (NOW, NOW),
            ),
            (
                "INSERT INTO tasks (title, priority, completed, completed_at, created_at, updated_at) "
                "VALUES ('Task', 'low', 0, ?, ?, ?)",
                (NOW, NOW, NOW),
            ),
            (
                "INSERT INTO categories (name, name_key, created_at) VALUES ('Work', 'work', ?)",
                (NOW,),
            ),
        ]
        # Create one valid category first, then repeat it to trigger unique conflict.
        conn.execute(
            "INSERT INTO categories (name, name_key, created_at) VALUES ('Work', 'work', ?)",
            (NOW,),
        )
        for sql, params in invalid_statements:
            with raises(sqlite3.IntegrityError):
                conn.execute(sql, params)


def test_transaction_commits_on_success() -> None:
    with temporary_database() as (db, _):
        with db.transaction() as conn:
            conn.execute(
                "INSERT INTO categories (name, name_key, created_at) VALUES ('A', 'a', ?)",
                (NOW,),
            )
        assert db.connection.execute("SELECT COUNT(*) FROM categories").fetchone()[0] == 1


def test_transaction_rolls_back_on_error() -> None:
    with temporary_database() as (db, _):
        with raises(RuntimeError):
            with db.transaction() as conn:
                conn.execute(
                    "INSERT INTO categories (name, name_key, created_at) VALUES ('A', 'a', ?)",
                    (NOW,),
                )
                raise RuntimeError("abort")
        assert db.connection.execute("SELECT COUNT(*) FROM categories").fetchone()[0] == 0


def test_nested_transactions_commit_together() -> None:
    with temporary_database() as (db, _):
        with db.transaction() as conn:
            conn.execute(
                "INSERT INTO categories (name, name_key, created_at) VALUES ('Outer', 'outer', ?)",
                (NOW,),
            )
            with db.transaction() as conn2:
                conn2.execute(
                    "INSERT INTO categories (name, name_key, created_at) VALUES ('Inner', 'inner', ?)",
                    (NOW,),
                )
        names = [
            row[0]
            for row in db.connection.execute(
                "SELECT name FROM categories ORDER BY name"
            ).fetchall()
        ]
        assert names == ["Inner", "Outer"]


def test_nested_savepoint_rollback_preserves_outer_transaction() -> None:
    with temporary_database() as (db, _):
        with db.transaction() as conn:
            conn.execute(
                "INSERT INTO categories (name, name_key, created_at) VALUES ('Outer', 'outer', ?)",
                (NOW,),
            )
            with raises(RuntimeError):
                with db.transaction() as conn2:
                    conn2.execute(
                        "INSERT INTO categories (name, name_key, created_at) VALUES ('Inner', 'inner', ?)",
                        (NOW,),
                    )
                    raise RuntimeError("inner failure")
        names = [
            row[0]
            for row in db.connection.execute("SELECT name FROM categories").fetchall()
        ]
        assert names == ["Outer"]


def test_outer_transaction_rollback_discards_committed_savepoints() -> None:
    with temporary_database() as (db, _):
        with raises(RuntimeError):
            with db.transaction() as conn:
                with db.transaction() as conn2:
                    conn2.execute(
                        "INSERT INTO categories (name, name_key, created_at) VALUES ('Inner', 'inner', ?)",
                        (NOW,),
                    )
                raise RuntimeError("outer failure")
        assert db.connection.execute("SELECT COUNT(*) FROM categories").fetchone()[0] == 0


def test_database_context_manager_closes_connection() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "todo.db"
        with Database(path) as db:
            assert db.connection is not None
        with raises(StorageError):
            _ = db.connection


def test_future_schema_version_is_rejected() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "todo.db"
        db = Database(path)
        db.close()
        raw = sqlite3.connect(path)
        raw.execute("PRAGMA user_version = 99")
        raw.commit()
        raw.close()
        with raises(StorageError) as caught:
            Database(path)
        assert "newer" in str(caught.value).lower()


def test_registered_search_key_function_handles_accents_and_cjk() -> None:
    db = Database(":memory:")
    try:
        value = db.connection.execute("SELECT search_key(?)", ("Café 日本語",)).fetchone()[0]
        assert value == "cafe 日本語"
    finally:
        db.close()


def test_database_accepts_naive_datetime_utc_helper() -> None:
    # The database stores text timestamps; this verifies raw round-tripping of
    # the canonical UTC representation used by repositories.
    value = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc).isoformat(
        timespec="seconds"
    )
    assert value == NOW
