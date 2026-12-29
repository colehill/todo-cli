"""Domain-specific exceptions for the todo application.

All errors raised intentionally by the application derive from
:class:`TodoError`.  The CLI catches that base class, reports a concise
message on stderr, and exits with status 1.
"""


class TodoError(Exception):
    """Base class for all expected application errors."""


class ValidationError(TodoError):
    """Raised when user input fails domain validation."""


class InvalidPriorityError(ValidationError):
    """Raised when a priority value is not recognized."""


class InvalidDateError(ValidationError):
    """Raised when a due date or timestamp cannot be parsed."""


class NotFoundError(TodoError):
    """Base class for lookups that cannot be satisfied."""


class TaskNotFoundError(NotFoundError):
    """Raised when a task ID does not exist."""


class CategoryNotFoundError(NotFoundError):
    """Raised when a category name or ID does not exist."""


class ConflictError(TodoError):
    """Raised when an operation conflicts with existing data."""


class CategoryAlreadyExistsError(ConflictError):
    """Raised when creating or renaming a category would create a duplicate."""


class ImportValidationError(ValidationError):
    """Raised when an import document is malformed or inconsistent."""


class StorageError(TodoError):
    """Raised when the database or an export file cannot be accessed."""
