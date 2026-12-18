import sqlite3

import pytest

from raven.core import audit, people, projects


def test_record_and_read_back(conn):
    alice = people.create_person(conn, "Alice")
    project = projects.create_project(conn, "demo", "Demo")
    audit.record(
        conn,
        actor_type="person",
        actor_id=alice.id,
        project_id=project.id,
        action="mcp.send_message",
        target="123",
        status="ok",
    )
    audit.record(conn, actor_type="system", action="startup", status="ok")
    latest, first = audit.recent(conn)
    assert (latest.action, latest.actor_name, latest.project_slug) == ("startup", None, None)
    assert (first.actor_name, first.project_slug, first.target) == ("Alice", "demo", "123")


def test_filter_by_project(conn):
    a = projects.create_project(conn, "alpha", "Alpha")
    b = projects.create_project(conn, "beta", "Beta")
    for project in (a, b, a):
        audit.record(conn, actor_type="system", project_id=project.id, action="x", status="ok")
    assert [e.project_slug for e in audit.recent(conn, project_id=a.id)] == ["alpha", "alpha"]
    assert len(audit.recent(conn, limit=1)) == 1


def test_status_is_checked(conn):
    with pytest.raises(sqlite3.IntegrityError):
        audit.record(conn, actor_type="system", action="x", status="maybe")
