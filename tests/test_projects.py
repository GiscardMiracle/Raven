import pytest

from raven.core import people, projects
from raven.core.errors import Conflict, NotFound


def test_create_and_get_project(conn):
    project = projects.create_project(conn, "network-lab", " Network lab ")
    assert project.name == "Network lab"
    assert project.active
    assert projects.get_project(conn, "network-lab") == project


@pytest.mark.parametrize("slug", ["A", "x", "Upper", "with space", "a_b", "é-t-é", "a" * 41])
def test_invalid_slugs(conn, slug):
    with pytest.raises(ValueError):
        projects.create_project(conn, slug, "test")


def test_duplicate_slug(conn):
    projects.create_project(conn, "demo", "Demo")
    with pytest.raises(Conflict):
        projects.create_project(conn, "demo", "Other")


def test_get_unknown_project(conn):
    with pytest.raises(NotFound):
        projects.get_project(conn, "nope")


def test_members(conn):
    projects.create_project(conn, "demo", "Demo")
    alice = people.create_person(conn, "Alice")
    bob = people.create_person(conn, "Bob")
    projects.set_member(conn, "demo", alice.id)
    projects.set_member(conn, "demo", bob.id, can_write=False)
    members = projects.list_members(conn, "demo")
    assert [(m.display_name, m.can_write) for m in members] == [("Alice", True), ("Bob", False)]


def test_set_member_updates_rights(conn):
    projects.create_project(conn, "demo", "Demo")
    alice = people.create_person(conn, "Alice")
    projects.set_member(conn, "demo", alice.id)
    projects.set_member(conn, "demo", alice.id, can_write=False)
    assert [m.can_write for m in projects.list_members(conn, "demo")] == [False]


def test_remove_member(conn):
    projects.create_project(conn, "demo", "Demo")
    alice = people.create_person(conn, "Alice")
    projects.set_member(conn, "demo", alice.id)
    projects.remove_member(conn, "demo", alice.id)
    assert projects.list_members(conn, "demo") == []
    with pytest.raises(NotFound):
        projects.remove_member(conn, "demo", alice.id)


def test_cannot_join_archived_project(conn):
    projects.create_project(conn, "demo", "Demo")
    alice = people.create_person(conn, "Alice")
    projects.archive_project(conn, "demo")
    with pytest.raises(Conflict):
        projects.set_member(conn, "demo", alice.id)


def test_unknown_person_cannot_join(conn):
    projects.create_project(conn, "demo", "Demo")
    with pytest.raises(NotFound):
        projects.set_member(conn, "demo", 42)


def test_person_projects_and_counts(conn):
    alpha = projects.create_project(conn, "alpha", "Alpha")
    projects.create_project(conn, "beta", "Beta")
    alice = people.create_person(conn, "Alice")
    bob = people.create_person(conn, "Bob")
    projects.set_member(conn, "beta", alice.id, can_write=False)
    projects.set_member(conn, "alpha", alice.id)
    projects.set_member(conn, "alpha", bob.id)
    assert [(p.slug, w) for p, w in projects.person_projects(conn, alice.id)] == [
        ("alpha", True),
        ("beta", False),
    ]
    assert projects.member_counts(conn)[alpha.id] == 2
