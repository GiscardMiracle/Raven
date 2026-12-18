"""Discord settings of each project, and read cursors (tables ``discord_*``)."""

import sqlite3
from dataclasses import dataclass

from raven.core.errors import NotFound


@dataclass(frozen=True, slots=True)
class ChannelRule:
    channel_id: str
    can_read: bool
    can_write: bool


def set_guild(conn: sqlite3.Connection, project_id: int, guild_id: str) -> None:
    conn.execute(
        """
        INSERT INTO discord_projects (project_id, guild_id) VALUES (?, ?)
        ON CONFLICT (project_id) DO UPDATE SET guild_id = excluded.guild_id
        """,
        (project_id, guild_id),
    )


def guild_id(conn: sqlite3.Connection, project_id: int) -> str | None:
    row = conn.execute(
        "SELECT guild_id FROM discord_projects WHERE project_id = ?", (project_id,)
    ).fetchone()
    return row[0] if row else None


def set_channel(
    conn: sqlite3.Connection,
    project_id: int,
    channel_id: str,
    *,
    can_read: bool = True,
    can_write: bool = False,
) -> None:
    conn.execute(
        """
        INSERT INTO discord_channels (project_id, channel_id, can_read, can_write)
        VALUES (?, ?, ?, ?)
        ON CONFLICT (project_id, channel_id)
        DO UPDATE SET can_read = excluded.can_read, can_write = excluded.can_write
        """,
        (project_id, channel_id, int(can_read), int(can_write)),
    )


def remove_channel(conn: sqlite3.Connection, project_id: int, channel_id: str) -> None:
    cursor = conn.execute(
        "DELETE FROM discord_channels WHERE project_id = ? AND channel_id = ?",
        (project_id, channel_id),
    )
    if cursor.rowcount == 0:
        raise NotFound(f"Channel {channel_id} is not configured for this project")


def clear_channels(conn: sqlite3.Connection, project_id: int) -> None:
    conn.execute("DELETE FROM discord_channels WHERE project_id = ?", (project_id,))


def channel_rules(conn: sqlite3.Connection, project_id: int) -> list[ChannelRule]:
    rows = conn.execute(
        "SELECT channel_id, can_read, can_write FROM discord_channels WHERE project_id = ?",
        (project_id,),
    )
    return [ChannelRule(row[0], bool(row[1]), bool(row[2])) for row in rows]


def get_cursor(
    conn: sqlite3.Connection, person_id: int, project_id: int, channel_id: str
) -> str | None:
    row = conn.execute(
        """
        SELECT last_message_id FROM discord_cursors
        WHERE person_id = ? AND project_id = ? AND channel_id = ?
        """,
        (person_id, project_id, channel_id),
    ).fetchone()
    return row[0] if row else None


def advance_cursor(
    conn: sqlite3.Connection, person_id: int, project_id: int, channel_id: str, message_id: str
) -> None:
    """Remember the last message seen. The cursor only moves forward.

    Snowflakes are compared as integers: they grow with time, and they fit in
    SQLite's 64-bit INTEGER.
    """
    conn.execute(
        """
        INSERT INTO discord_cursors (person_id, project_id, channel_id, last_message_id)
        VALUES (?, ?, ?, ?)
        ON CONFLICT (person_id, project_id, channel_id) DO UPDATE
        SET last_message_id = excluded.last_message_id
        WHERE CAST(excluded.last_message_id AS INTEGER) > CAST(last_message_id AS INTEGER)
        """,
        (person_id, project_id, channel_id, message_id),
    )
