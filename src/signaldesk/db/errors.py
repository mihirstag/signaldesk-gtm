"""Database-specific exceptions for application-level error handling."""


class DatabaseError(RuntimeError):
    """Raised when a database operation cannot be completed safely."""


class MigrationError(DatabaseError):
    """Raised when a database migration cannot be discovered or applied."""
