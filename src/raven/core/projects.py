"""Projects and memberships (who belongs to which project, with which rights)."""

import re
import sqlite3
from dataclasses import dataclass

from raven.core import clock
from raven.core.errors import Conflict, NotFound
from raven.core.people import get_person

# Same rule as the CHECK constraint in the schema, repeated here for clear error messages.
_SLUG = re.compile(r"[a-z0-9-]{2,40}")


@dataclass(frozen=True, slots=True)
class Project:
    id: int
    slug: str
    name: str
    created_at: str
    archived_at: str | None

    @property
    def active(self) -> bool:
        return self.archived_at is None


@dataclass(frozen=True, slots=True)
class Member:
    person_id: int
    display_name: str
    can_write: bool
    active: bool  # False if the person is disabled


def _project(row: sqlite3.Row) -> Project:
    return Project(**{field: row[field] for field in Project.__slots__})


def validate_slug(slug: str) -> str:
    if not _SLUG.fullmatch(slug):
        raise ValueError("Slug must be 2 to 40 characters: lowercase letters, digits and -")
    return slug


def create_project(conn: sqlite3.Connection, slug: str, name: str) -> Project:
    try:
        row = conn.execute(
            "INSERT INTO projects (slug, name) VALUES (?, ?) RETURNING *",
            (validate_slug(slug), name.strip()),
        ).fetchone()
    except sqlite3.IntegrityError as exc:
        raise Conflict(f"A project with slug {slug!r} already exists") from exc
    return _project(row)


def get_project(conn: sqlite3.Connection, slug: str) -> Project:
    row = conn.execute("SELECT * FROM projects WHERE slug = ?", (slug,)).fetchone()
    if row is None:
        raise NotFound(f"No project {slug!r}")
    return _project(row)


def list_projects(conn: sqlite3.Connection) -> list[Project]:
    return [_project(row) for row in conn.execute("SELECT * FROM projects ORDER BY slug")]


def archive_project(conn: sqlite3.Connection, slug: str) -> None:
    """Archive a project: nobody can reach it any more. Idempotent."""
    get_project(conn, slug)
    conn.execute(
        "UPDATE projects SET archived_at = coalesce(archived_at, ?) WHERE slug = ?",
        (clock.now(), slug),
    )


def set_member(
    conn: sqlite3.Connection, slug: str, person_id: int, *, can_write: bool = True
) -> None:
    """Add a person to a project, or update their rights if already a member."""
    project = get_project(conn, slug)
    if not project.active:
        raise Conflict(f"Project {slug!r} is archived")
    get_person(conn, person_id)
    conn.execute(
        """
        INSERT INTO memberships (person_id, project_id, can_write) VALUES (?, ?, ?)
        ON CONFLICT (person_id, project_id) DO UPDATE SET can_write = excluded.can_write
        """,
        (person_id, project.id, int(can_write)),
    )


def remove_member(conn: sqlite3.Connection, slug: str, person_id: int) -> None:
    project = get_project(conn, slug)
    cursor = conn.execute(
        "DELETE FROM memberships WHERE person_id = ? AND project_id = ?",
        (person_id, project.id),
    )
    if cursor.rowcount == 0:
        raise NotFound(f"Person {person_id} is not a member of {slug!r}")


def list_members(conn: sqlite3.Connection, slug: str) -> list[Member]:
    project = get_project(conn, slug)
    rows = conn.execute(
        """
        SELECT p.id, p.display_name, m.can_write, p.disabled_at IS NULL AS active
        FROM memberships m JOIN people p ON p.id = m.person_id
        WHERE m.project_id = ?
        ORDER BY p.display_name
        """,
        (project.id,),
    )
    return [Member(row[0], row[1], bool(row[2]), bool(row[3])) for row in rows]


def person_projects(conn: sqlite3.Connection, person_id: int) -> list[tuple[Project, bool]]:
    """Projects of a person, with their write right in each."""
    rows = conn.execute(
        """
        SELECT pr.*, m.can_write FROM memberships m JOIN projects pr ON pr.id = m.project_id
        WHERE m.person_id = ? ORDER BY pr.slug
        """,
        (person_id,),
    )
    return [
        (Project(**{f: row[f] for f in Project.__slots__}), bool(row["can_write"])) for row in rows
    ]


def member_counts(conn: sqlite3.Connection) -> dict[int, int]:
    """Number of members of each project, by project ID."""
    rows = conn.execute("SELECT project_id, count(*) FROM memberships GROUP BY project_id")
    return {row[0]: row[1] for row in rows}
