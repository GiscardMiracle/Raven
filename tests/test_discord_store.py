import pytest

from raven.connectors.discord import store
from raven.core import people, projects
from raven.core.errors import NotFound


@pytest.fixture
def project(conn):
    return projects.create_project(conn, "demo", "Demo")


def test_guild(conn, project):
    assert store.guild_id(conn, project.id) is None
    store.set_guild(conn, project.id, "111")
    store.set_guild(conn, project.id, "222")
    assert store.guild_id(conn, project.id) == "222"


def test_channel_rules(conn, project):
    store.set_channel(conn, project.id, "10", can_write=True)
    store.set_channel(conn, project.id, "20")
    store.set_channel(conn, project.id, "10", can_write=False)
    rules = {r.channel_id: r for r in store.channel_rules(conn, project.id)}
    assert rules["10"] == store.ChannelRule("10", can_read=True, can_write=False)
    assert rules["20"].can_read and not rules["20"].can_write


def test_remove_channel(conn, project):
    store.set_channel(conn, project.id, "10")
    store.remove_channel(conn, project.id, "10")
    assert store.channel_rules(conn, project.id) == []
    with pytest.raises(NotFound):
        store.remove_channel(conn, project.id, "10")


def test_cursor_only_moves_forward(conn, project):
    alice = people.create_person(conn, "Alice")
    args = (alice.id, project.id, "10")
    assert store.get_cursor(conn, *args) is None
    store.advance_cursor(conn, *args, "1548300000000000005")
    store.advance_cursor(conn, *args, "1548300000000000003")
    assert store.get_cursor(conn, *args) == "1548300000000000005"
    # "9..." > "1..." as text, but not as a number: the comparison must be numeric.
    store.advance_cursor(conn, *args, "954830000000000000")
    assert store.get_cursor(conn, *args) == "1548300000000000005"
    store.advance_cursor(conn, *args, "1548300000000000009")
    assert store.get_cursor(conn, *args) == "1548300000000000009"


def test_cursors_are_per_person(conn, project):
    alice = people.create_person(conn, "Alice")
    bob = people.create_person(conn, "Bob")
    store.advance_cursor(conn, alice.id, project.id, "10", "1548300000000000005")
    assert store.get_cursor(conn, bob.id, project.id, "10") is None


def test_clear_channels(conn, project):
    store.set_channel(conn, project.id, "10")
    store.set_channel(conn, project.id, "20")
    store.clear_channels(conn, project.id)
    assert store.channel_rules(conn, project.id) == []
