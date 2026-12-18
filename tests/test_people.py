import pytest

from raven.core import keys, people
from raven.core.errors import Conflict, NotFound


def test_create_and_get_person(conn):
    alice = people.create_person(conn, "  Alice  ", note="team lead")
    assert alice.display_name == "Alice"
    assert alice.active
    assert people.get_person(conn, alice.id) == alice


@pytest.mark.parametrize("name", ["Giscard", "Jean-Marc", "Zoé", "O'Brien", "Ana Maria", "J.R", "A"])
def test_valid_display_names(name):
    assert people.validate_display_name(name) == name


@pytest.mark.parametrize(
    "name",
    ["", "   ", "[Bob]", "@everyone", "<@123>", "**bold**", "a_b", "x" * 33, "-Alice", "Alice\nBob"],
)
def test_invalid_display_names(conn, name):
    with pytest.raises(ValueError):
        people.create_person(conn, name)


def test_get_unknown_person(conn):
    with pytest.raises(NotFound):
        people.get_person(conn, 42)


def test_disable_person_is_idempotent(conn):
    alice = people.create_person(conn, "Alice")
    people.disable_person(conn, alice.id)
    first = people.get_person(conn, alice.id).disabled_at
    people.disable_person(conn, alice.id)
    assert people.get_person(conn, alice.id).disabled_at == first is not None


def test_create_key_stores_only_the_hash(conn):
    alice = people.create_person(conn, "Alice")
    api_key, plaintext = people.create_key(conn, alice.id, label="laptop")
    assert api_key.label == "laptop"
    assert api_key.hint == plaintext[-4:]
    stored = conn.execute("SELECT * FROM api_keys WHERE id = ?", (api_key.id,)).fetchone()
    assert stored["key_hash"] == keys.hash_key(plaintext)
    assert plaintext not in [str(value) for value in tuple(stored)]


def test_disabled_person_cannot_get_a_key(conn):
    alice = people.create_person(conn, "Alice")
    people.disable_person(conn, alice.id)
    with pytest.raises(Conflict):
        people.create_key(conn, alice.id)


def test_several_keys_per_person(conn):
    alice = people.create_person(conn, "Alice")
    people.create_key(conn, alice.id, label="laptop")
    people.create_key(conn, alice.id, label="desktop")
    assert [k.label for k in people.list_keys(conn, alice.id)] == ["laptop", "desktop"]


def test_revoke_key(conn):
    alice = people.create_person(conn, "Alice")
    api_key, _ = people.create_key(conn, alice.id)
    people.revoke_key(conn, api_key.id)
    people.revoke_key(conn, api_key.id)
    assert not people.list_keys(conn, alice.id)[0].active


def test_revoke_unknown_key(conn):
    with pytest.raises(NotFound):
        people.revoke_key(conn, 42)
