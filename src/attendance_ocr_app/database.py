"""Database selection and connection helpers for student roster storage."""

from contextlib import contextmanager
import os
from pathlib import Path
import sqlite3
from typing import Iterator, Literal

import psycopg
from dotenv import load_dotenv

from attendance_ocr_app.utilities.app_paths import get_app_root

PROJECT_ROOT = get_app_root()
load_dotenv(PROJECT_ROOT / ".env")

SQLITE_DB_PATH = PROJECT_ROOT / "data" / "student_roster.sqlite"
DATABASE_URL_ENV = "DATABASE_URL"

DatabaseConnection = sqlite3.Connection | psycopg.Connection
DatabaseBackend = Literal["sqlite", "postgresql"]


def is_postgresql_configured() -> bool:
    """Return whether a PostgreSQL connection URL is configured."""
    return bool(os.environ.get(DATABASE_URL_ENV))


def is_postgresql_connection(connection: DatabaseConnection) -> bool:
    """Identify a PostgreSQL connection, with SQLite as the other supported backend."""
    return not isinstance(connection, sqlite3.Connection)


def sql_placeholder(connection: DatabaseConnection) -> str:
    """Return the parameter placeholder syntax required by a database driver."""
    return "%s" if is_postgresql_connection(connection) else "?"


@contextmanager
def database_connection(
    *,
    backend: DatabaseBackend | None = None,
    sqlite_path: Path | None = None,
) -> Iterator[DatabaseConnection]:
    """Open the configured database and commit or roll back the transaction.

    SQLite is used when ``DATABASE_URL`` is unset. A configured URL selects
    PostgreSQL unless a caller explicitly requests SQLite. Connection errors
    are propagated rather than falling back to another backend.

    Args:
        backend: Explicit backend selection. When omitted, ``DATABASE_URL``
            selects PostgreSQL and its absence selects SQLite.
        sqlite_path: Optional SQLite database path, primarily for callers that
            need to supply a test or application database path. Ignored for
            PostgreSQL.

    Yields:
        An open SQLite or PostgreSQL connection.
    """
    database_url = os.environ.get(DATABASE_URL_ENV)
    selected_backend = backend or (
        "postgresql" if database_url else "sqlite"
    )
    if selected_backend not in ("sqlite", "postgresql"):
        raise ValueError(f"Unsupported database backend: {selected_backend!r}.")
    if selected_backend == "postgresql":
        if not database_url:
            raise ValueError(
                f"{DATABASE_URL_ENV} must be set to connect to PostgreSQL."
            )
        connection: DatabaseConnection = psycopg.connect(database_url)
    else:
        connection = sqlite3.connect(sqlite_path or SQLITE_DB_PATH)
        connection.execute("PRAGMA foreign_keys = ON")

    try:
        yield connection
    except BaseException:
        connection.rollback()
        raise
    else:
        connection.commit()
    finally:
        connection.close()
