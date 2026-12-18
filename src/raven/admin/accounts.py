"""Admin accounts, logins and sessions (tables ``admins``, ``admin_recovery``, ``admin_sessions``).

Admin accounts are only created from the command line, over SSH on the server:
the web page has no sign-up form at all.
"""

import re
import sqlite3
from dataclasses import dataclass

from raven.admin import security
from raven.admin.security import SecretBox
from raven.core import clock
from raven.core.errors import Conflict, NotFound

SESSION_LIFETIME = 12 * 3600  # seconds
SESSION_IDLE_TIMEOUT = 3600

_USERNAME = re.compile(r"[a-z0-9][a-z0-9_.-]{2,31}")


@dataclass(frozen=True, slots=True)
class Admin:
    id: int
    username: str


def _admin(row: sqlite3.Row) -> Admin:
    return Admin(row["id"], row["username"])


def _get_row(conn: sqlite3.Connection, username: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM admins WHERE username = ?", (username,)).fetchone()
    if row is None:
        raise NotFound(f"No admin named {username!r}")
    return row


def get_admin(conn: sqlite3.Connection, username: str) -> Admin:
    return _admin(_get_row(conn, username))


def _replace_recovery_codes(conn: sqlite3.Connection, admin_id: int) -> list[str]:
    codes = security.new_recovery_codes()
    conn.execute("DELETE FROM admin_recovery WHERE admin_id = ?", (admin_id,))
    conn.executemany(
        "INSERT INTO admin_recovery (admin_id, code_hash) VALUES (?, ?)",
        [(admin_id, security.hash_recovery_code(code)) for code in codes],
    )
    return codes


def create_admin(
    conn: sqlite3.Connection, box: SecretBox, username: str, password: str, totp_secret: str
) -> tuple[Admin, list[str]]:
    """Create an admin. Returns it with its recovery codes, shown once."""
    if not _USERNAME.fullmatch(username):
        raise ValueError("Username must be 3 to 32 characters: a-z, 0-9, _ . -")
    password_hash = security.hash_password(password)
    try:
        conn.execute("BEGIN")
        row = conn.execute(
            "INSERT INTO admins (username, password_hash, totp_secret_enc) VALUES (?, ?, ?)"
            " RETURNING *",
            (username, password_hash, box.encrypt(totp_secret)),
        ).fetchone()
        codes = _replace_recovery_codes(conn, row["id"])
        conn.execute("COMMIT")
    except sqlite3.IntegrityError as exc:
        conn.execute("ROLLBACK")
        raise Conflict(f"Admin {username!r} already exists") from exc
    return _admin(row), codes


def reset_totp(
    conn: sqlite3.Connection, box: SecretBox, username: str, totp_secret: str
) -> list[str]:
    """New TOTP secret and recovery codes (lost phone). Logs out every session."""
    admin_id = _get_row(conn, username)["id"]
    conn.execute("BEGIN")
    conn.execute(
        "UPDATE admins SET totp_secret_enc = ?, totp_last_step = 0 WHERE id = ?",
        (box.encrypt(totp_secret), admin_id),
    )
    codes = _replace_recovery_codes(conn, admin_id)
    conn.execute("DELETE FROM admin_sessions WHERE admin_id = ?", (admin_id,))
    conn.execute("COMMIT")
    return codes


def set_password(conn: sqlite3.Connection, username: str, password: str) -> None:
    """Change the password. Logs out every session."""
    admin_id = _get_row(conn, username)["id"]
    password_hash = security.hash_password(password)
    conn.execute("UPDATE admins SET password_hash = ? WHERE id = ?", (password_hash, admin_id))
    conn.execute("DELETE FROM admin_sessions WHERE admin_id = ?", (admin_id,))


def verify_login(
    conn: sqlite3.Connection,
    box: SecretBox,
    username: str,
    password: str,
    code: str,
    *,
    now: float | None = None,
) -> Admin | None:
    """Check username, password and second factor (TOTP code or recovery code)."""
    row = conn.execute("SELECT * FROM admins WHERE username = ?", (username,)).fetchone()
    if not security.verify_password(row["password_hash"] if row else None, password):
        return None
    assert row is not None

    secret = box.decrypt(row["totp_secret_enc"])
    step = security.match_totp(secret, code, last_step=row["totp_last_step"], now=now)
    if step is not None:
        # The WHERE clause makes this safe even if two logins race with the same code.
        cursor = conn.execute(
            "UPDATE admins SET totp_last_step = ? WHERE id = ? AND totp_last_step < ?",
            (step, row["id"], step),
        )
        return _admin(row) if cursor.rowcount == 1 else None

    if security.looks_like_recovery_code(code):
        cursor = conn.execute(
            "UPDATE admin_recovery SET used_at = ?"
            " WHERE admin_id = ? AND code_hash = ? AND used_at IS NULL",
            (clock.now(), row["id"], security.hash_recovery_code(code)),
        )
        if cursor.rowcount == 1:
            return _admin(row)
    return None


def remaining_recovery_codes(conn: sqlite3.Connection, admin_id: int) -> int:
    return conn.execute(
        "SELECT count(*) FROM admin_recovery WHERE admin_id = ? AND used_at IS NULL", (admin_id,)
    ).fetchone()[0]


# ---------------------------------------------------------------- sessions


def create_session(conn: sqlite3.Connection, admin_id: int) -> str:
    """Start a session and return its token, for the cookie. Only its hash is stored."""
    token = security.new_session_token()
    conn.execute(
        "INSERT INTO admin_sessions (id_hash, admin_id, expires_at) VALUES (?, ?, ?)",
        (security.hash_token(token), admin_id, clock.now(SESSION_LIFETIME)),
    )
    return token


def session_admin(conn: sqlite3.Connection, token: str) -> Admin | None:
    """The admin of a live session, or None. Refreshes the idle timer."""
    conn.execute(
        "DELETE FROM admin_sessions WHERE expires_at <= ? OR last_seen_at <= ?",
        (clock.now(), clock.now(-SESSION_IDLE_TIMEOUT)),
    )
    id_hash = security.hash_token(token)
    row = conn.execute(
        "SELECT a.id, a.username FROM admin_sessions s JOIN admins a ON a.id = s.admin_id"
        " WHERE s.id_hash = ?",
        (id_hash,),
    ).fetchone()
    if row is None:
        return None
    conn.execute(
        "UPDATE admin_sessions SET last_seen_at = ? WHERE id_hash = ?", (clock.now(), id_hash)
    )
    return _admin(row)


def delete_session(conn: sqlite3.Connection, token: str) -> None:
    conn.execute("DELETE FROM admin_sessions WHERE id_hash = ?", (security.hash_token(token),))
