"""People (Raven users) and their API keys."""

import re
import sqlite3
from dataclasses import dataclass

from raven.core import clock, keys
from raven.core.errors import Conflict, NotFound

# The display name ends up in the "[Name]" prefix of every Discord message.
# Letters (accents included), digits, spaces, dots, apostrophes and hyphens only:
# no brackets, mentions (@, <>) or Markdown that could fake another author.
_DISPLAY_NAME = re.compile(r"[^\W_](?:[\w .'-]{0,30}[^\W_])?")


@dataclass(frozen=True, slots=True)
class Person:
    id: int
    display_name: str
    note: str | None
    created_at: str
    disabled_at: str | None

    @property
    def active(self) -> bool:
        return self.disabled_at is None


@dataclass(frozen=True, slots=True)
class ApiKey:
    id: int
    person_id: int
    hint: str
    label: str | None
    created_at: str
    last_used_at: str | None
    revoked_at: str | None

    @property
    def active(self) -> bool:
        return self.revoked_at is None


def _person(row: sqlite3.Row) -> Person:
    return Person(**{field: row[field] for field in Person.__slots__})


def _api_key(row: sqlite3.Row) -> ApiKey:
    return ApiKey(**{field: row[field] for field in ApiKey.__slots__})


def validate_display_name(name: str) -> str:
    name = name.strip()
    if not _DISPLAY_NAME.fullmatch(name) or "_" in name:
        raise ValueError(
            "Display name must be 1 to 32 characters: letters, digits, spaces, . ' -"
        )
    return name


def create_person(conn: sqlite3.Connection, display_name: str, note: str | None = None) -> Person:
    row = conn.execute(
        "INSERT INTO people (display_name, note) VALUES (?, ?) RETURNING *",
        (validate_display_name(display_name), note),
    ).fetchone()
    return _person(row)


def get_person(conn: sqlite3.Connection, person_id: int) -> Person:
    row = conn.execute("SELECT * FROM people WHERE id = ?", (person_id,)).fetchone()
    if row is None:
        raise NotFound(f"No person with id {person_id}")
    return _person(row)


def list_people(conn: sqlite3.Connection) -> list[Person]:
    return [_person(row) for row in conn.execute("SELECT * FROM people ORDER BY id")]


def disable_person(conn: sqlite3.Connection, person_id: int) -> None:
    """Disable a person: all their keys stop working at once. Idempotent."""
    get_person(conn, person_id)
    conn.execute(
        "UPDATE people SET disabled_at = coalesce(disabled_at, ?) WHERE id = ?",
        (clock.now(), person_id),
    )


def create_key(
    conn: sqlite3.Connection, person_id: int, label: str | None = None
) -> tuple[ApiKey, str]:
    """Create a key and return it with its plaintext, which is never stored."""
    if not get_person(conn, person_id).active:
        raise Conflict(f"Person {person_id} is disabled")
    new = keys.generate()
    row = conn.execute(
        "INSERT INTO api_keys (person_id, key_hash, hint, label) VALUES (?, ?, ?, ?) RETURNING *",
        (person_id, new.hash, new.hint, label),
    ).fetchone()
    return _api_key(row), new.plaintext


def list_keys(conn: sqlite3.Connection, person_id: int) -> list[ApiKey]:
    rows = conn.execute("SELECT * FROM api_keys WHERE person_id = ? ORDER BY id", (person_id,))
    return [_api_key(row) for row in rows]


def revoke_key(conn: sqlite3.Connection, key_id: int) -> None:
    """Revoke a key. Idempotent."""
    cursor = conn.execute(
        "UPDATE api_keys SET revoked_at = coalesce(revoked_at, ?) WHERE id = ?",
        (clock.now(), key_id),
    )
    if cursor.rowcount == 0:
        raise NotFound(f"No key with id {key_id}")
