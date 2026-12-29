"""Application service coordinating validation, repositories, and workflows."""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path
from typing import Callable

from .database import Database
from .errors import (
    CategoryAlreadyExistsError,
    CategoryNotFoundError,
    TaskNotFoundError,
    ValidationError,
)
from .export import (
    ParsedImport,
    build_export_document,
    dump_document,
    parse_export_text,
    read_json_file,
    write_json_atomic,
)
from .models import (
    UNSET,
    Category,
    ImportSummary,
    Priority,
    SortOption,
    Stats,
    Task,
    TaskFilter,
)
from .repositories import CategoryRepository, TaskRepository
from .validation import (
    fold_text,
    normalize_category_name,
    normalize_description,
    normalize_timestamp,
    normalize_title,
    parse_date,
    parse_priority,
    parse_sort,
    parse_task_id,
)


class TodoService:
    """High-level task and category operations.

    The service owns business rules: normalization, category auto-creation on
    task add/edit, completion timestamps, filter validation, and atomic
    import/export.
    """

    def __init__(
        self,
        database: Database,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.database = database
        self._categories = CategoryRepository(database)
        self._tasks = TaskRepository(database)
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    def now(self) -> datetime:
        """Return the current time as timezone-aware UTC."""

        return normalize_timestamp(self._clock())

    def today(self) -> date:
        """Return the UTC calendar date used for due-date calculations."""

        return self.now().date()

    # ------------------------------------------------------------------
    # Categories
    # ------------------------------------------------------------------
    def add_category(self, name: str) -> Category:
        normalized = normalize_category_name(name)
        category, created = self._categories.get_or_create(normalized, self.now())
        if not created:
            raise CategoryAlreadyExistsError(
                f"Category {normalized!r} already exists."
            )
        return category

    def list_categories(self) -> list[Category]:
        return self._categories.list()

    def resolve_category(
        self, identifier: int | str | Category
    ) -> Category:
        """Resolve a category reference.

        Names are matched case-insensitively before falling back to a numeric
        ID, so a category literally named ``"42"`` remains addressable.
        """

        if isinstance(identifier, Category):
            found = self._categories.get(identifier.id)
            if found is None:
                raise CategoryNotFoundError(
                    f"Category #{identifier.id} was not found."
                )
            return found
        if isinstance(identifier, bool):
            raise ValidationError("Category reference must be a name or positive ID.")
        if isinstance(identifier, int):
            if identifier < 1:
                raise CategoryNotFoundError(
                    f"Category #{identifier} was not found."
                )
            found = self._categories.get(identifier)
            if found is None:
                raise CategoryNotFoundError(
                    f"Category #{identifier} was not found."
                )
            return found
        if not isinstance(identifier, str):
            raise ValidationError("Category reference must be a name or positive ID.")
        text = identifier.strip()
        if not text:
            raise ValidationError("Category reference cannot be empty.")
        found = self._categories.find_by_name(text)
        if found is not None:
            return found
        if text.isdigit():
            found = self._categories.get(int(text))
            if found is not None:
                return found
        raise CategoryNotFoundError(f"Category {identifier!r} was not found.")

    def rename_category(
        self, identifier: int | str | Category, new_name: str
    ) -> Category:
        normalized = normalize_category_name(new_name)
        with self.database.transaction():
            category = self.resolve_category(identifier)
            return self._categories.rename(category.id, normalized)

    def delete_category(self, identifier: int | str | Category) -> dict[str, object]:
        with self.database.transaction():
            category = self.resolve_category(identifier)
            affected = self._categories.delete(category.id)
        return {
            "deleted": category.name,
            "category_id": category.id,
            "uncategorized_tasks": affected,
        }

    def _category_for_task(self, reference: str | int | Category) -> Category:
        if isinstance(reference, Category):
            return self.resolve_category(reference)
        if isinstance(reference, bool):
            raise ValidationError("Category must be a name or positive ID.")
        if isinstance(reference, int):
            return self.resolve_category(reference)
        if not isinstance(reference, str):
            raise ValidationError("Category must be a string or positive ID.")
        normalized = normalize_category_name(reference)
        category, _created = self._categories.get_or_create(normalized, self.now())
        return category

    # ------------------------------------------------------------------
    # Tasks
    # ------------------------------------------------------------------
    def add_task(
        self,
        title: str,
        *,
        description: str = "",
        category: str | int | Category | None = None,
        priority: Priority | str = Priority.MEDIUM,
        due_date: object = None,
    ) -> Task:
        normalized_title = normalize_title(title)
        normalized_description = normalize_description(description)
        parsed_priority = parse_priority(priority)
        parsed_due_date = (
            None
            if due_date is None
            else parse_date(due_date, today=self.today())
        )
        now = self.now()
        with self.database.transaction():
            category_obj = (
                self._category_for_task(category)
                if category is not None
                else None
            )
            task = self._tasks.create(
                title=normalized_title,
                description=normalized_description,
                category_id=category_obj.id if category_obj is not None else None,
                priority=parsed_priority,
                due_date=parsed_due_date,
                completed=False,
                completed_at=None,
                created_at=now,
                updated_at=now,
            )
        return task

    def get_task(self, task_id: int | str) -> Task:
        parsed_id = parse_task_id(task_id)
        task = self._tasks.get(parsed_id)
        if task is None:
            raise TaskNotFoundError(f"Task #{parsed_id} was not found.")
        return task

    def _normalize_filter(self, task_filter: TaskFilter) -> TaskFilter:
        today = self.today()

        query = task_filter.query
        if query is not None:
            if not isinstance(query, str):
                raise ValidationError("Search query must be a string.")
            query = query.strip() or None

        category = task_filter.category
        if category is not None:
            if not isinstance(category, str):
                raise ValidationError("Category filter must be a string.")
            category = category.strip()
            if not category:
                raise ValidationError("Category filter cannot be empty.")
        if category is not None and task_filter.uncategorized:
            raise ValidationError(
                "Category filter and uncategorized filter are mutually exclusive."
            )

        priority = (
            None
            if task_filter.priority is None
            else parse_priority(task_filter.priority)
        )
        if task_filter.completed is not None and not isinstance(
            task_filter.completed, bool
        ):
            raise ValidationError("Completed filter must be true, false, or None.")
        if not isinstance(task_filter.overdue_only, bool):
            raise ValidationError("Overdue filter must be a boolean.")

        due_before = (
            None
            if task_filter.due_before is None
            else parse_date(task_filter.due_before, today=today)
        )
        due_after = (
            None
            if task_filter.due_after is None
            else parse_date(task_filter.due_after, today=today)
        )
        if due_after is not None and due_before is not None and due_after > due_before:
            raise ValidationError(
                "The due-after date cannot be later than the due-before date."
            )

        sort = parse_sort(task_filter.sort)

        limit = task_filter.limit
        if limit is not None:
            if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
                raise ValidationError("Limit must be a non-negative integer.")
        offset = task_filter.offset
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValidationError("Offset must be a non-negative integer.")

        return TaskFilter(
            query=query,
            category=category,
            uncategorized=task_filter.uncategorized,
            priority=priority,
            completed=task_filter.completed,
            due_before=due_before,
            due_after=due_after,
            overdue_only=task_filter.overdue_only,
            sort=sort,
            limit=limit,
            offset=offset,
        )

    def list_tasks(self, task_filter: TaskFilter | None = None) -> list[Task]:
        filters = self._normalize_filter(task_filter or TaskFilter())
        return self._tasks.list(filters, today=self.today())

    def search_tasks(
        self,
        query: str,
        *,
        category: str | None = None,
        uncategorized: bool = False,
        priority: Priority | str | None = None,
        completed: bool | None = None,
        sort: SortOption | str = SortOption.CREATED_DESC,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[Task]:
        if not isinstance(query, str) or not query.strip():
            raise ValidationError("Search query cannot be empty.")
        return self.list_tasks(
            TaskFilter(
                query=query,
                category=category,
                uncategorized=uncategorized,
                priority=priority,
                completed=completed,
                sort=sort,
                limit=limit,
                offset=offset,
            )
        )

    def update_task(
        self,
        task_id: int | str,
        *,
        title: object = UNSET,
        description: object = UNSET,
        category: object = UNSET,
        priority: object = UNSET,
        due_date: object = UNSET,
    ) -> Task:
        parsed_id = parse_task_id(task_id)
        if all(
            value is UNSET
            for value in (title, description, category, priority, due_date)
        ):
            raise ValidationError("At least one field must be provided to update.")

        with self.database.transaction():
            existing = self._tasks.get(parsed_id)
            if existing is None:
                raise TaskNotFoundError(f"Task #{parsed_id} was not found.")

            new_title = (
                existing.title if title is UNSET else normalize_title(title)
            )
            new_description = (
                existing.description
                if description is UNSET
                else normalize_description(description)
            )
            new_priority = (
                existing.priority if priority is UNSET else parse_priority(priority)
            )
            if due_date is UNSET:
                new_due_date = existing.due_date
            elif due_date is None:
                new_due_date = None
            else:
                new_due_date = parse_date(due_date, today=self.today())

            if category is UNSET:
                new_category_id = existing.category_id
            elif category is None:
                new_category_id = None
            else:
                new_category_id = self._category_for_task(category).id

            updated = self._tasks.update(
                parsed_id,
                title=new_title,
                description=new_description,
                category_id=new_category_id,
                priority=new_priority,
                due_date=new_due_date,
                updated_at=self.now(),
            )
            if updated is None:  # pragma: no cover - guarded by lookup above
                raise TaskNotFoundError(f"Task #{parsed_id} was not found.")
            return updated

    def complete_task(self, task_id: int | str) -> Task:
        parsed_id = parse_task_id(task_id)
        with self.database.transaction():
            existing = self._tasks.get(parsed_id)
            if existing is None:
                raise TaskNotFoundError(f"Task #{parsed_id} was not found.")
            if existing.completed:
                return existing
            now = self.now()
            updated = self._tasks.set_completed(
                parsed_id,
                completed=True,
                completed_at=now,
                updated_at=now,
            )
            if updated is None:  # pragma: no cover - guarded by lookup above
                raise TaskNotFoundError(f"Task #{parsed_id} was not found.")
            return updated

    def reopen_task(self, task_id: int | str) -> Task:
        parsed_id = parse_task_id(task_id)
        with self.database.transaction():
            existing = self._tasks.get(parsed_id)
            if existing is None:
                raise TaskNotFoundError(f"Task #{parsed_id} was not found.")
            if not existing.completed:
                return existing
            updated = self._tasks.set_completed(
                parsed_id,
                completed=False,
                completed_at=None,
                updated_at=self.now(),
            )
            if updated is None:  # pragma: no cover - guarded by lookup above
                raise TaskNotFoundError(f"Task #{parsed_id} was not found.")
            return updated

    def delete_task(self, task_id: int | str) -> Task:
        parsed_id = parse_task_id(task_id)
        with self.database.transaction():
            task = self._tasks.get(parsed_id)
            if task is None:
                raise TaskNotFoundError(f"Task #{parsed_id} was not found.")
            if not self._tasks.delete(parsed_id):  # pragma: no cover
                raise TaskNotFoundError(f"Task #{parsed_id} was not found.")
            return task

    def clear_completed(self) -> int:
        return self._tasks.clear_completed()

    # ------------------------------------------------------------------
    # Statistics
    # ------------------------------------------------------------------
    def stats(self) -> Stats:
        today = self.today()
        counts = self._tasks.summary_counts(today=today)
        total = counts["total"]
        completed = counts["completed"]
        completion_rate = round(completed * 100.0 / total, 1) if total else 0.0
        return Stats(
            total=total,
            pending=counts["pending"],
            completed=completed,
            overdue=counts["overdue"],
            due_today=counts["due_today"],
            completion_rate=completion_rate,
            by_priority=self._tasks.count_by_priority(),
            by_category=tuple(self._tasks.count_by_category()),
        )

    # ------------------------------------------------------------------
    # Export / import
    # ------------------------------------------------------------------
    def export_data(self) -> dict[str, object]:
        return build_export_document(
            self._categories.list(), self._tasks.all(), exported_at=self.now()
        )

    def export_json_text(self) -> str:
        return dump_document(self.export_data())

    def export_json_file(self, path: str | Path) -> dict[str, object]:
        document = self.export_data()
        write_json_atomic(path, dump_document(document))
        return document

    def import_json_text(
        self,
        text: str,
        *,
        mode: str = "merge",
        dry_run: bool = False,
    ) -> ImportSummary:
        self._validate_import_options(mode, dry_run)
        parsed = parse_export_text(text, now=self.now())
        return self._apply_import(parsed, mode=mode, dry_run=dry_run)

    def import_json_file(
        self,
        path: str | Path,
        *,
        mode: str = "merge",
        dry_run: bool = False,
    ) -> ImportSummary:
        self._validate_import_options(mode, dry_run)
        parsed = parse_export_text(read_json_file(path), now=self.now())
        return self._apply_import(parsed, mode=mode, dry_run=dry_run)

    @staticmethod
    def _validate_import_options(mode: str, dry_run: bool) -> None:
        if mode not in ("merge", "replace"):
            raise ValidationError("Import mode must be 'merge' or 'replace'.")
        if not isinstance(dry_run, bool):
            raise ValidationError("dry_run must be a boolean.")

    def _apply_import(
        self,
        parsed: ParsedImport,
        *,
        mode: str,
        dry_run: bool,
    ) -> ImportSummary:
        if dry_run:
            existing_categories = self._categories.list()
            existing_keys = {fold_text(category.name) for category in existing_categories}
            if mode == "replace":
                return ImportSummary(
                    mode=mode,
                    dry_run=True,
                    categories_created=len(parsed.categories),
                    categories_reused=0,
                    categories_removed=len(existing_categories),
                    tasks_created=len(parsed.tasks),
                    tasks_removed=self._tasks.count(),
                )
            reused = sum(
                1
                for category in parsed.categories
                if fold_text(category.name) in existing_keys
            )
            return ImportSummary(
                mode=mode,
                dry_run=True,
                categories_created=len(parsed.categories) - reused,
                categories_reused=reused,
                categories_removed=0,
                tasks_created=len(parsed.tasks),
                tasks_removed=0,
            )

        with self.database.transaction():
            category_map: dict[str, Category] = {}
            if mode == "replace":
                tasks_removed = self._tasks.delete_all()
                categories_removed = self._categories.delete_all()
                for spec in parsed.categories:
                    created = self._categories.create(spec.name, spec.created_at)
                    category_map[fold_text(spec.name)] = created
                categories_created = len(parsed.categories)
                categories_reused = 0
            else:
                existing_by_key = {
                    fold_text(category.name): category
                    for category in self._categories.list()
                }
                tasks_removed = 0
                categories_removed = 0
                categories_created = 0
                categories_reused = 0
                for spec in parsed.categories:
                    key = fold_text(spec.name)
                    existing = existing_by_key.get(key)
                    if existing is not None:
                        category_map[key] = existing
                        categories_reused += 1
                    else:
                        created = self._categories.create(spec.name, spec.created_at)
                        category_map[key] = created
                        existing_by_key[key] = created
                        categories_created += 1

            for task in parsed.tasks:
                category_id = None
                if task.category is not None:
                    category_id = category_map[fold_text(task.category)].id
                self._tasks.create(
                    title=task.title,
                    description=task.description,
                    category_id=category_id,
                    priority=task.priority,
                    due_date=task.due_date,
                    completed=task.completed,
                    completed_at=task.completed_at,
                    created_at=task.created_at,
                    updated_at=task.updated_at,
                )

        return ImportSummary(
            mode=mode,
            dry_run=False,
            categories_created=categories_created,
            categories_reused=categories_reused,
            categories_removed=categories_removed,
            tasks_created=len(parsed.tasks),
            tasks_removed=tasks_removed,
        )
