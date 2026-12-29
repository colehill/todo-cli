"""SQLite repositories for categories and tasks.

Repositories contain SQL and row mapping only.  Domain validation and
multi-step workflows live in :mod:`todo_cli.service`.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime

from .database import Database
from .errors import (
    CategoryAlreadyExistsError,
    CategoryNotFoundError,
)
from .models import (
    Category,
    CategoryCount,
    Priority,
    SortOption,
    Task,
    TaskFilter,
)
from .validation import (
    escape_like,
    fold_text,
    format_timestamp,
    parse_iso_date,
    parse_timestamp,
    search_tokens,
)

_CATEGORY_SELECT = """
SELECT
    c.id,
    c.name,
    c.created_at,
    (SELECT COUNT(*) FROM tasks t WHERE t.category_id = c.id) AS task_count
FROM categories c
"""

_TASK_SELECT = """
SELECT t.*, c.name AS category_name
FROM tasks t
LEFT JOIN categories c ON c.id = t.category_id
"""

_PRIORITY_RANK_SQL = """
CASE t.priority
    WHEN 'urgent' THEN 4
    WHEN 'high' THEN 3
    WHEN 'medium' THEN 2
    ELSE 1
END
""".strip()

_ORDER_BY = {
    SortOption.CREATED_DESC: "t.created_at DESC, t.id DESC",
    SortOption.CREATED_ASC: "t.created_at ASC, t.id ASC",
    SortOption.UPDATED_DESC: "t.updated_at DESC, t.id DESC",
    SortOption.DUE_ASC: (
        "(t.due_date IS NULL) ASC, t.due_date ASC, "
        f"{_PRIORITY_RANK_SQL} DESC, t.id ASC"
    ),
    SortOption.DUE_DESC: (
        "(t.due_date IS NULL) ASC, t.due_date DESC, "
        f"{_PRIORITY_RANK_SQL} DESC, t.id ASC"
    ),
    SortOption.PRIORITY_DESC: (
        f"{_PRIORITY_RANK_SQL} DESC, (t.due_date IS NULL) ASC, "
        "t.due_date ASC, t.id ASC"
    ),
    SortOption.PRIORITY_ASC: (
        f"{_PRIORITY_RANK_SQL} ASC, (t.due_date IS NULL) ASC, "
        "t.due_date ASC, t.id ASC"
    ),
    SortOption.TITLE_ASC: "search_key(t.title) ASC, t.id ASC",
    SortOption.TITLE_DESC: "search_key(t.title) DESC, t.id DESC",
}


def _row_to_category(row: sqlite3.Row) -> Category:
    return Category(
        id=int(row["id"]),
        name=str(row["name"]),
        created_at=parse_timestamp(row["created_at"], field_name="Category timestamp"),
        task_count=int(row["task_count"]),
    )


def _row_to_task(row: sqlite3.Row) -> Task:
    raw_due_date = row["due_date"]
    raw_completed_at = row["completed_at"]
    return Task(
        id=int(row["id"]),
        title=str(row["title"]),
        description=str(row["description"]),
        category_id=int(row["category_id"]) if row["category_id"] is not None else None,
        category_name=(
            str(row["category_name"]) if row["category_name"] is not None else None
        ),
        priority=Priority(str(row["priority"])),
        due_date=parse_iso_date(raw_due_date) if raw_due_date is not None else None,
        completed=bool(row["completed"]),
        completed_at=(
            parse_timestamp(raw_completed_at, field_name="Completed timestamp")
            if raw_completed_at is not None
            else None
        ),
        created_at=parse_timestamp(row["created_at"], field_name="Created timestamp"),
        updated_at=parse_timestamp(row["updated_at"], field_name="Updated timestamp"),
    )


class CategoryRepository:
    """CRUD operations for categories."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def _fetch_one(self, where_clause: str, params: tuple[object, ...]) -> Category | None:
        row = self._database.connection.execute(
            f"{_CATEGORY_SELECT} WHERE {where_clause}", params
        ).fetchone()
        return _row_to_category(row) if row is not None else None

    def create(self, name: str, created_at: datetime) -> Category:
        with self._database.transaction() as conn:
            try:
                cursor = conn.execute(
                    "INSERT INTO categories (name, name_key, created_at) VALUES (?, ?, ?)",
                    (name, fold_text(name), format_timestamp(created_at)),
                )
            except sqlite3.IntegrityError as exc:
                raise CategoryAlreadyExistsError(
                    f"Category {name!r} already exists."
                ) from exc
            category_id = int(cursor.lastrowid)
            category = self._fetch_one("c.id = ?", (category_id,))
            if category is None:  # pragma: no cover - defensive invariant
                raise RuntimeError("Created category could not be reloaded.")
            return category

    def get_or_create(
        self, name: str, created_at: datetime
    ) -> tuple[Category, bool]:
        with self._database.transaction() as conn:
            existing = self._fetch_one("c.name_key = ?", (fold_text(name),))
            if existing is not None:
                return existing, False
            try:
                cursor = conn.execute(
                    "INSERT INTO categories (name, name_key, created_at) VALUES (?, ?, ?)",
                    (name, fold_text(name), format_timestamp(created_at)),
                )
            except sqlite3.IntegrityError:
                existing = self._fetch_one("c.name_key = ?", (fold_text(name),))
                if existing is not None:
                    return existing, False
                raise
            category_id = int(cursor.lastrowid)
            created = self._fetch_one("c.id = ?", (category_id,))
            if created is None:  # pragma: no cover - defensive invariant
                raise RuntimeError("Created category could not be reloaded.")
            return created, True

    def get(self, category_id: int) -> Category | None:
        return self._fetch_one("c.id = ?", (category_id,))

    def find_by_name(self, name: str) -> Category | None:
        return self._fetch_one("c.name_key = ?", (fold_text(name),))

    def list(self) -> list[Category]:
        rows = self._database.connection.execute(
            f"{_CATEGORY_SELECT} ORDER BY c.name_key ASC, c.id ASC"
        ).fetchall()
        return [_row_to_category(row) for row in rows]

    def rename(self, category_id: int, new_name: str) -> Category:
        with self._database.transaction() as conn:
            existing = self._fetch_one("c.id = ?", (category_id,))
            if existing is None:
                raise CategoryNotFoundError(f"Category #{category_id} was not found.")
            try:
                conn.execute(
                    "UPDATE categories SET name = ?, name_key = ? WHERE id = ?",
                    (new_name, fold_text(new_name), category_id),
                )
            except sqlite3.IntegrityError as exc:
                raise CategoryAlreadyExistsError(
                    f"Category {new_name!r} already exists."
                ) from exc
            updated = self._fetch_one("c.id = ?", (category_id,))
            if updated is None:  # pragma: no cover - defensive invariant
                raise RuntimeError("Renamed category could not be reloaded.")
            return updated

    def delete(self, category_id: int) -> int:
        """Delete a category and return how many tasks became uncategorized."""

        with self._database.transaction() as conn:
            existing = self._fetch_one("c.id = ?", (category_id,))
            if existing is None:
                raise CategoryNotFoundError(f"Category #{category_id} was not found.")
            affected = int(
                conn.execute(
                    "SELECT COUNT(*) FROM tasks WHERE category_id = ?", (category_id,)
                ).fetchone()[0]
            )
            conn.execute("DELETE FROM categories WHERE id = ?", (category_id,))
            return affected

    def count(self) -> int:
        row = self._database.connection.execute(
            "SELECT COUNT(*) FROM categories"
        ).fetchone()
        return int(row[0])

    def delete_all(self) -> int:
        with self._database.transaction() as conn:
            existing = int(
                conn.execute("SELECT COUNT(*) FROM categories").fetchone()[0]
            )
            conn.execute("DELETE FROM categories")
            return existing


class TaskRepository:
    """CRUD, filtering, sorting, and aggregate queries for tasks."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def _fetch_one(self, where_clause: str, params: tuple[object, ...]) -> Task | None:
        row = self._database.connection.execute(
            f"{_TASK_SELECT} WHERE {where_clause}", params
        ).fetchone()
        return _row_to_task(row) if row is not None else None

    def create(
        self,
        *,
        title: str,
        description: str,
        category_id: int | None,
        priority: Priority,
        due_date: date | None,
        completed: bool,
        completed_at: datetime | None,
        created_at: datetime,
        updated_at: datetime,
    ) -> Task:
        with self._database.transaction() as conn:
            cursor = conn.execute(
                """
                INSERT INTO tasks (
                    title, description, category_id, priority, due_date,
                    completed, completed_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    title,
                    description,
                    category_id,
                    priority.value,
                    due_date.isoformat() if due_date is not None else None,
                    int(completed),
                    format_timestamp(completed_at) if completed_at is not None else None,
                    format_timestamp(created_at),
                    format_timestamp(updated_at),
                ),
            )
            task_id = int(cursor.lastrowid)
            task = self._fetch_one("t.id = ?", (task_id,))
            if task is None:  # pragma: no cover - defensive invariant
                raise RuntimeError("Created task could not be reloaded.")
            return task

    def get(self, task_id: int) -> Task | None:
        return self._fetch_one("t.id = ?", (task_id,))

    def update(
        self,
        task_id: int,
        *,
        title: str,
        description: str,
        category_id: int | None,
        priority: Priority,
        due_date: date | None,
        updated_at: datetime,
    ) -> Task | None:
        with self._database.transaction() as conn:
            cursor = conn.execute(
                """
                UPDATE tasks
                SET title = ?, description = ?, category_id = ?, priority = ?,
                    due_date = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    title,
                    description,
                    category_id,
                    priority.value,
                    due_date.isoformat() if due_date is not None else None,
                    format_timestamp(updated_at),
                    task_id,
                ),
            )
            if cursor.rowcount == 0:
                return None
            return self._fetch_one("t.id = ?", (task_id,))

    def set_completed(
        self,
        task_id: int,
        *,
        completed: bool,
        completed_at: datetime | None,
        updated_at: datetime,
    ) -> Task | None:
        with self._database.transaction() as conn:
            cursor = conn.execute(
                """
                UPDATE tasks
                SET completed = ?, completed_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    int(completed),
                    format_timestamp(completed_at) if completed_at is not None else None,
                    format_timestamp(updated_at),
                    task_id,
                ),
            )
            if cursor.rowcount == 0:
                return None
            return self._fetch_one("t.id = ?", (task_id,))

    def delete(self, task_id: int) -> bool:
        with self._database.transaction() as conn:
            cursor = conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
            return cursor.rowcount > 0

    def clear_completed(self) -> int:
        with self._database.transaction() as conn:
            cursor = conn.execute("DELETE FROM tasks WHERE completed = 1")
            return int(cursor.rowcount)

    def count(self) -> int:
        row = self._database.connection.execute(
            "SELECT COUNT(*) FROM tasks"
        ).fetchone()
        return int(row[0])

    def delete_all(self) -> int:
        with self._database.transaction() as conn:
            existing = int(conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0])
            conn.execute("DELETE FROM tasks")
            return existing

    def list(self, filters: TaskFilter, *, today: date) -> list[Task]:
        conditions: list[str] = []
        params: list[object] = []

        if filters.completed is not None:
            conditions.append("t.completed = ?")
            params.append(int(filters.completed))
        if filters.category is not None:
            conditions.append("c.name_key = ?")
            params.append(fold_text(filters.category))
        if filters.uncategorized:
            conditions.append("t.category_id IS NULL")
        if filters.priority is not None:
            conditions.append("t.priority = ?")
            params.append(filters.priority.value)
        if filters.due_after is not None:
            conditions.append("t.due_date IS NOT NULL AND t.due_date >= ?")
            params.append(filters.due_after.isoformat())
        if filters.due_before is not None:
            conditions.append("t.due_date IS NOT NULL AND t.due_date <= ?")
            params.append(filters.due_before.isoformat())
        if filters.overdue_only:
            conditions.append(
                "t.completed = 0 AND t.due_date IS NOT NULL AND t.due_date < ?"
            )
            params.append(today.isoformat())

        for token in search_tokens(filters.query):
            pattern = f"%{escape_like(token)}%"
            conditions.append(
                "("
                "search_key(t.title) LIKE ? ESCAPE '\\' "
                "OR search_key(t.description) LIKE ? ESCAPE '\\' "
                "OR search_key(COALESCE(c.name, '')) LIKE ? ESCAPE '\\'"
                ")"
            )
            params.extend((pattern, pattern, pattern))

        sql = _TASK_SELECT
        if conditions:
            sql += " WHERE " + " AND ".join(conditions)
        sql += " ORDER BY " + _ORDER_BY[filters.sort]
        if filters.limit is not None:
            sql += " LIMIT ? OFFSET ?"
            params.extend((filters.limit, filters.offset))
        elif filters.offset:
            sql += " LIMIT -1 OFFSET ?"
            params.append(filters.offset)

        rows = self._database.connection.execute(sql, tuple(params)).fetchall()
        return [_row_to_task(row) for row in rows]

    def summary_counts(self, *, today: date) -> dict[str, int]:
        row = self._database.connection.execute(
            """
            SELECT
                COUNT(*) AS total,
                COALESCE(SUM(CASE WHEN completed = 0 THEN 1 ELSE 0 END), 0) AS pending,
                COALESCE(SUM(CASE WHEN completed = 1 THEN 1 ELSE 0 END), 0) AS completed,
                COALESCE(SUM(CASE
                    WHEN completed = 0 AND due_date IS NOT NULL AND due_date < ?
                    THEN 1 ELSE 0 END), 0) AS overdue,
                COALESCE(SUM(CASE
                    WHEN completed = 0 AND due_date = ?
                    THEN 1 ELSE 0 END), 0) AS due_today
            FROM tasks
            """,
            (today.isoformat(), today.isoformat()),
        ).fetchone()
        return {
            "total": int(row["total"]),
            "pending": int(row["pending"]),
            "completed": int(row["completed"]),
            "overdue": int(row["overdue"]),
            "due_today": int(row["due_today"]),
        }

    def count_by_priority(self) -> dict[str, int]:
        counts = {priority.value: 0 for priority in Priority}
        rows = self._database.connection.execute(
            "SELECT priority, COUNT(*) AS count FROM tasks GROUP BY priority"
        ).fetchall()
        for row in rows:
            counts[str(row["priority"])] = int(row["count"])
        return counts

    def count_by_category(self) -> list[CategoryCount]:
        rows = self._database.connection.execute(
            """
            SELECT c.name AS category, COUNT(t.id) AS count
            FROM tasks t
            LEFT JOIN categories c ON c.id = t.category_id
            GROUP BY c.id, c.name, c.name_key
            ORDER BY CASE WHEN c.name IS NULL THEN 1 ELSE 0 END,
                     c.name_key ASC
            """
        ).fetchall()
        return [
            CategoryCount(
                category=str(row["category"]) if row["category"] is not None else None,
                count=int(row["count"]),
            )
            for row in rows
        ]

    def all(self) -> list[Task]:
        rows = self._database.connection.execute(
            f"{_TASK_SELECT} ORDER BY t.id ASC"
        ).fetchall()
        return [_row_to_task(row) for row in rows]
