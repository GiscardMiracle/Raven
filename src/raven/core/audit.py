"""Audit log: who did what, on which project, when, and how it went."""

import sqlite3
from dataclasses import dataclass
from typing import Literal

ActorType = Literal["person", "admin", "system"]
Status = Literal["ok", "denied", "error"]


@dataclass(frozen=True, slots=True)
class Entry:
    id: int
    ts: str
    actor_type: str
    actor_id: int | None
    actor_name: str | None
    project_slug: str | None
    action: str
    target: str | None
    status: str
    detail: str | None


def record(
    conn: sqlite3.Connection,
    *,
    actor_type: ActorType,
    action: str,
    status: Status,
    actor_id: int | None = None,
    project_id: int | None = None,
    target: str | None = None,
    detail: str | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO audit_log (actor_type, actor_id, project_id, action, target, status, detail)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (actor_type, actor_id, project_id, action, target, status, detail),
    )


def recent(
    conn: sqlite3.Connection, *, limit: int = 50, project_id: int | None = None
) -> list[Entry]:
    """Latest entries first. Names are looked up for display (people only)."""
    rows = conn.execute(
        """
        SELECT a.id, a.ts, a.actor_type, a.actor_id,
               CASE WHEN a.actor_type = 'person' THEN p.display_name END AS actor_name,
               pr.slug AS project_slug, a.action, a.target, a.status, a.detail
        FROM audit_log a
        LEFT JOIN people p ON p.id = a.actor_id
        LEFT JOIN projects pr ON pr.id = a.project_id
        WHERE ?1 IS NULL OR a.project_id = ?1
        ORDER BY a.id DESC
        LIMIT ?2
        """,
        (project_id, limit),
    )
    return [Entry(*row) for row in rows]
