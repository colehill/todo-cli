"""SQLite connection management, schema creation, and transactions."""

from __future__ import annotations

import sqlite3
import unicodedata
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from .errors import StorageError


def _sqlite_search_key(value: object) -> str:
    """SQLite helper mirroring :func:`todo_cli.validation.search_key`."""

    if value is None:
        return ""
    decomposed = unicodedata.normalize("NFKD", str(value))
    without_marks = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return without_marks.casefold().strip()


_SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS categories (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL CHECK (length(trim(name)) > 0),
        name_key TEXT NOT NULL UNIQUE,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL CHECK (length(trim(title)) > 0),
        description TEXT NOT NULL DEFAULT '',
        category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
        priority TEXT NOT NULL DEFAULT 'medium'
            CHECK (priority IN ('low', 'medium', 'high', 'urgent')),
        due_date TEXT,
        completed INTEGER NOT NULL DEFAULT 0 CHECK (completed IN (0, 1)),
        completed_at TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        CHECK (
            (completed = 0 AND completed_at IS NULL)
            OR (completed = 1 AND completed_at IS NOT NULL)
        )
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_tasks_completed ON tasks(completed)",
    "CREATE INDEX IF NOT EXISTS idx_tasks_due_date ON tasks(due_date)",
    "CREATE INDEX IF NOT EXISTS idx_tasks_category_id ON tasks(category_id)",
    "CREATE INDEX IF NOT EXISTS idx_tasks_priority ON tasks(priority)",
    "CREATE INDEX IF NOT EXISTS idx_tasks_created_at ON tasks(created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_tasks_completed_due ON tasks(completed, due_date)",
)


class Database:
    """Own a configured SQLite connection and initialize the schema.

    Passing ``":memory:"`` creates an in-memory database.  File databases are
    created automatically, including parent directories, and use WAL mode for
    better concurrent read behavior.
    """

    SCHEMA_VERSION = 1

    def __init__(self, path: str | Path) -> None:
        raw_path = str(path)
        self._is_memory = raw_path == ":memory:"
        self._uri = raw_path.startswith("file:")
        if self._is_memory or self._uri:
            self._path = raw_path
        else:
            path_obj = Path(raw_path).expanduser()
            try:
                path_obj.parent.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise StorageError(
                    f"Could not create database directory {path_obj.parent}: {exc}"
                ) from exc
            self._path = str(path_obj)
        self._closed = False
        self._tx_depth = 0
        try:
            self._connection = sqlite3.connect(
                self._path,
                isolation_level=None,
                timeout=5.0,
                uri=self._uri,
            )
        except sqlite3.Error as exc:
            raise StorageError(
                f"Could not open database {self._path}: {exc}"
            ) from exc
        self._connection.row_factory = sqlite3.Row
        self._connection.create_function(
            "search_key", 1, _sqlite_search_key, deterministic=True
        )
        try:
            self._configure()
            self.initialize()
        except Exception:
            self._connection.close()
            self._closed = True
            raise

    @property
    def path(self) -> str:
        return self._path

    @property
    def is_memory(self) -> bool:
        return self._is_memory

    @property
    def connection(self) -> sqlite3.Connection:
        if self._closed:
            raise StorageError("Database connection is closed.")
        return self._connection

    @property
    def schema_version(self) -> int:
        row = self.connection.execute("PRAGMA user_version").fetchone()
        return int(row[0])

    def _configure(self) -> None:
        conn = self.connection
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA busy_timeout = 5000")
            if not self._is_memory:
                conn.execute("PRAGMA journal_mode = WAL")
                conn.execute("PRAGMA synchronous = NORMAL")
        except sqlite3.Error as exc:
            raise StorageError(f"Could not configure SQLite: {exc}") from exc

    def initialize(self) -> None:
        """Create or validate the database schema."""

        version = self.schema_version
        if version > self.SCHEMA_VERSION:
            raise StorageError(
                f"Database schema version {version} is newer than supported "
                f"version {self.SCHEMA_VERSION}."
            )
        if version == self.SCHEMA_VERSION:
            return
        try:
            with self.transaction() as conn:
                for statement in _SCHEMA_STATEMENTS:
                    conn.execute(statement)
                conn.execute(f"PRAGMA user_version = {self.SCHEMA_VERSION}")
        except sqlite3.Error as exc:
            raise StorageError(f"Could not initialize database schema: {exc}") from exc

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Run a write transaction, supporting nested savepoints.

        The outer transaction uses ``BEGIN IMMEDIATE`` so concurrent writers
        fail early rather than halfway through an operation.  Nested calls use
        savepoints, allowing repository methods to be reused inside a larger
        service transaction such as import.
        """

        conn = self.connection
        if self._tx_depth == 0:
            try:
                conn.execute("BEGIN IMMEDIATE")
            except sqlite3.Error as exc:
                raise StorageError(f"Could not begin transaction: {exc}") from exc
            self._tx_depth = 1
            try:
                yield conn
            except BaseException:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            else:
                try:
                    conn.execute("COMMIT")
                except sqlite3.Error as exc:
                    try:
                        conn.execute("ROLLBACK")
                    except sqlite3.Error:
                        pass
                    raise StorageError(
                        f"Could not commit transaction: {exc}"
                    ) from exc
            finally:
                self._tx_depth = 0
            return

        depth = self._tx_depth
        savepoint = f"todo_sp_{depth}"
        try:
            conn.execute(f"SAVEPOINT {savepoint}")
        except sqlite3.Error as exc:
            raise StorageError(f"Could not create savepoint: {exc}") from exc
        self._tx_depth = depth + 1
        try:
            yield conn
        except BaseException:
            try:
                conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
                conn.execute(f"RELEASE SAVEPOINT {savepoint}")
            except sqlite3.Error:
                pass
            raise
        else:
            try:
                conn.execute(f"RELEASE SAVEPOINT {savepoint}")
            except sqlite3.Error as exc:
                try:
                    conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
                    conn.execute(f"RELEASE SAVEPOINT {savepoint}")
                except sqlite3.Error:
                    pass
                raise StorageError(f"Could not release savepoint: {exc}") from exc
        finally:
            self._tx_depth = depth

    def close(self) -> None:
        if self._closed:
            return
        if self._tx_depth > 0:
            try:
                self._connection.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            self._tx_depth = 0
        self._connection.close()
        self._closed = True

    def __enter__(self) -> "Database":
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()
