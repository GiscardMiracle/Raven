"""Authentication and authorization of an MCP request.

Checks happen in this order, and the first failure stops everything:

1. ``Authorization: Bearer <key>`` header present and well formed   -> else 401
2. key known, not revoked, and its owner not disabled                -> else 401
3. project exists and is not archived                                -> else 404
4. the key owner is a member of the project                          -> else 403

The key is checked before the project on purpose: without a valid key, every
answer is the same 401, so nobody can probe which project slugs exist.

The key lookup compares SHA-256 hashes inside SQLite. This does not leak timing
information about the key: an attacker cannot choose what the hash of their
guess looks like, so they learn nothing from how long the comparison takes.
"""

import sqlite3
from dataclasses import dataclass

from raven.core import clock, keys


@dataclass(frozen=True, slots=True)
class Access:
    """Who is calling, on which project, with which rights."""

    person_id: int
    display_name: str
    key_id: int
    project_id: int
    project_slug: str
    can_write: bool


class AuthError(Exception):
    def __init__(self, status: int, reason: str, *, person_id: int | None = None) -> None:
        super().__init__(reason)
        self.status = status
        self.reason = reason
        self.person_id = person_id  # set once the key is known to be valid


def bearer_token(authorization: str | None) -> str:
    """Extract the key from an ``Authorization`` header value."""
    if not authorization:
        raise AuthError(401, "Missing Authorization header")
    scheme, _, token = authorization.strip().partition(" ")
    token = token.strip()
    # The scheme is case-insensitive (RFC 9110), the key is not.
    if scheme.lower() != "bearer" or not keys.looks_like_key(token):
        raise AuthError(401, "Invalid Authorization header")
    return token


def authenticate(conn: sqlite3.Connection, slug: str, authorization: str | None) -> Access:
    token = bearer_token(authorization)

    owner = conn.execute(
        """
        SELECT k.id AS key_id, p.id AS person_id, p.display_name
        FROM api_keys k JOIN people p ON p.id = k.person_id
        WHERE k.key_hash = ? AND k.revoked_at IS NULL AND p.disabled_at IS NULL
        """,
        (keys.hash_key(token),),
    ).fetchone()
    if owner is None:
        raise AuthError(401, "Invalid or revoked key")

    conn.execute("UPDATE api_keys SET last_used_at = ? WHERE id = ?", (clock.now(), owner["key_id"]))

    project = conn.execute(
        "SELECT id, slug FROM projects WHERE slug = ? AND archived_at IS NULL", (slug,)
    ).fetchone()
    if project is None:
        raise AuthError(404, f"Unknown project {slug!r}", person_id=owner["person_id"])

    membership = conn.execute(
        "SELECT can_write FROM memberships WHERE person_id = ? AND project_id = ?",
        (owner["person_id"], project["id"]),
    ).fetchone()
    if membership is None:
        raise AuthError(403, f"Not a member of project {slug!r}", person_id=owner["person_id"])

    return Access(
        person_id=owner["person_id"],
        display_name=owner["display_name"],
        key_id=owner["key_id"],
        project_id=project["id"],
        project_slug=project["slug"],
        can_write=bool(membership["can_write"]),
    )
