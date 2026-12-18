from types import SimpleNamespace

import pytest

from raven.core import keys, people, projects
from raven.core.auth import AuthError, authenticate, bearer_token


@pytest.fixture
def team(conn):
    """Two projects. Alice is in alpha, Bob in beta, Carol in both (read-only in beta)."""
    projects.create_project(conn, "alpha", "Alpha")
    projects.create_project(conn, "beta", "Beta")
    team = SimpleNamespace()
    for name in ("Alice", "Bob", "Carol"):
        person = people.create_person(conn, name)
        _, plaintext = people.create_key(conn, person.id)
        setattr(team, name.lower(), SimpleNamespace(person=person, header=f"Bearer {plaintext}"))
    projects.set_member(conn, "alpha", team.alice.person.id)
    projects.set_member(conn, "beta", team.bob.person.id)
    projects.set_member(conn, "alpha", team.carol.person.id)
    projects.set_member(conn, "beta", team.carol.person.id, can_write=False)
    return team


def status_of(conn, slug, header):
    with pytest.raises(AuthError) as info:
        authenticate(conn, slug, header)
    return info.value.status


def test_member_gets_access(conn, team):
    access = authenticate(conn, "alpha", team.alice.header)
    assert access.display_name == "Alice"
    assert access.project_slug == "alpha"
    assert access.can_write


def test_read_only_membership(conn, team):
    assert authenticate(conn, "alpha", team.carol.header).can_write
    assert not authenticate(conn, "beta", team.carol.header).can_write


def test_projects_are_isolated(conn, team):
    assert status_of(conn, "beta", team.alice.header) == 403
    assert status_of(conn, "alpha", team.bob.header) == 403


@pytest.mark.parametrize(
    "header",
    [None, "", "Bearer", "Bearer ", "Basic abc", "Bearer not-a-key", "Token raven_" + "a" * 43],
)
def test_malformed_headers(conn, team, header):
    assert status_of(conn, "alpha", header) == 401


def test_unknown_key(conn, team):
    assert status_of(conn, "alpha", f"Bearer {keys.generate().plaintext}") == 401


def test_scheme_is_case_insensitive(conn, team):
    token = bearer_token(team.alice.header)
    assert authenticate(conn, "alpha", f"bearer {token}").person_id == team.alice.person.id


def test_revoked_key(conn, team):
    key_id = people.list_keys(conn, team.alice.person.id)[0].id
    people.revoke_key(conn, key_id)
    assert status_of(conn, "alpha", team.alice.header) == 401


def test_disabled_person(conn, team):
    people.disable_person(conn, team.alice.person.id)
    assert status_of(conn, "alpha", team.alice.header) == 401


def test_removed_member(conn, team):
    projects.remove_member(conn, "alpha", team.alice.person.id)
    assert status_of(conn, "alpha", team.alice.header) == 403


def test_archived_or_unknown_project(conn, team):
    projects.archive_project(conn, "alpha")
    assert status_of(conn, "alpha", team.alice.header) == 404
    assert status_of(conn, "nope", team.alice.header) == 404


def test_project_existence_is_hidden_without_a_valid_key(conn, team):
    fake = f"Bearer {keys.generate().plaintext}"
    assert status_of(conn, "alpha", fake) == status_of(conn, "nope", fake) == 401


def test_last_used_is_recorded(conn, team):
    assert people.list_keys(conn, team.alice.person.id)[0].last_used_at is None
    authenticate(conn, "alpha", team.alice.header)
    assert people.list_keys(conn, team.alice.person.id)[0].last_used_at is not None


def test_errors_after_a_valid_key_name_the_person(conn, team):
    with pytest.raises(AuthError) as info:
        authenticate(conn, "beta", team.alice.header)
    assert info.value.person_id == team.alice.person.id
    with pytest.raises(AuthError) as info:
        authenticate(conn, "alpha", None)
    assert info.value.person_id is None
