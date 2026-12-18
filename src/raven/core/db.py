"""SQLite connection and schema migrations.

Migrations are ``NNN_name.sql`` files in ``core/migrations``, applied in order.
The number of the last applied migration is stored in ``PRAGMA user_version``,
a free integer that SQLite reserves in the database file header.
"""

import re
import sqlite3
from importlib import resources
from pathlib import Path

_MIGRATION_NAME = re.compile(r"^(\d{3})_[a-z0-9_]+\.sql$")


def connect(path: str | Path) -> sqlite3.Connection:
    """Open the database and set the options that matter.

    ``autocommit=True``: Python no longer opens transactions behind our back.
    We write ``BEGIN`` / ``COMMIT`` ourselves when we want one.
    """
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, autocommit=True)
    conn.row_factory = sqlite3.Row  # access columns by name: row["slug"]
    conn.execute("PRAGMA foreign_keys = ON")  # off by default in SQLite!
    conn.execute("PRAGMA journal_mode = WAL")  # readers do not block on writers
    conn.execute("PRAGMA busy_timeout = 5000")  # wait up to 5 s if the database is locked
    return conn


def _available_migrations() -> list[tuple[int, str, str]]:
    """Return (number, name, SQL) for every migration shipped with the package, sorted."""
    found = []
    for entry in resources.files("raven.core.migrations").iterdir():
        match = _MIGRATION_NAME.match(entry.name)
        if match:
            found.append((int(match.group(1)), entry.name, entry.read_text(encoding="utf-8")))
    found.sort()
    numbers = [number for number, _, _ in found]
    if numbers != list(range(1, len(numbers) + 1)):
        raise RuntimeError(f"Migration numbers are not sequential: {numbers}")
    return found


def schema_version(conn: sqlite3.Connection) -> int:
    return conn.execute("PRAGMA user_version").fetchone()[0]


def migrate(conn: sqlite3.Connection) -> list[str]:
    """Apply missing migrations and return the names of those applied.

    Each migration runs in its own transaction together with the ``user_version``
    update: either everything succeeds, or nothing changes.
    """
    current = schema_version(conn)
    applied = []
    for number, name, sql in _available_migrations():
        if number <= current:
            continue
        try:
            conn.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {number};\nCOMMIT;")
        except sqlite3.Error as exc:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise RuntimeError(f"Migration {name} failed: {exc}") from exc
        applied.append(name)
    return applied
