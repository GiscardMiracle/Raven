import sqlite3

import pytest

from raven.core import db

EXPECTED_TABLES = {
    "admins",
    "admin_recovery",
    "admin_sessions",
    "people",
    "api_keys",
    "projects",
    "memberships",
    "discord_projects",
    "discord_channels",
    "discord_cursors",
    "audit_log",
}


@pytest.fixture
def conn(tmp_path):
    conn = db.connect(tmp_path / "test.db")
    db.migrate(conn)
    yield conn
    conn.close()


def test_all_tables_exist(conn):
    rows = conn.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")
    assert {row["name"] for row in rows} == EXPECTED_TABLES


def test_foreign_keys_are_enforced(conn):
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO memberships (person_id, project_id) VALUES (999, 999)")


def test_strict_tables_reject_wrong_types(conn):
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO audit_log (actor_type, actor_id, action, status)"
            " VALUES ('person', 'not-a-number', 'test', 'ok')"
        )


@pytest.mark.parametrize("slug", ["Upper-Case", "with space", "x", "accentué", "a/b"])
def test_invalid_project_slugs_are_rejected(conn, slug):
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO projects (slug, name) VALUES (?, 'test')", (slug,))


def test_valid_project_slug(conn):
    conn.execute("INSERT INTO projects (slug, name) VALUES ('network-project-2', 'Network')")


@pytest.mark.parametrize("value", [2, -1])
def test_booleans_must_be_zero_or_one(conn, value):
    conn.execute("INSERT INTO people (display_name) VALUES ('Alice')")
    conn.execute("INSERT INTO projects (slug, name) VALUES ('demo', 'Demo')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO memberships (person_id, project_id, can_write) VALUES (1, 1, ?)",
            (value,),
        )
