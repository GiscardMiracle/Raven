"""End-to-end tests: real MCP requests over HTTP, against a fake Discord.

Project alpha uses guild G with #general (read/write), #news (read only) and
#secret (exists on Discord but not allowed). Alice is a member of alpha, Carol a
read-only member of alpha, Bob a member of beta only.
"""

import contextlib
import itertools
import json
from types import SimpleNamespace

import httpx
import pytest

from raven.app import create_app
from raven.config import Settings
from raven.connectors.discord import store
from raven.connectors.discord.client import DiscordClient
from raven.core import audit, db, people, projects

pytestmark = pytest.mark.anyio

BOT = "1583598529564123138"
GUILD = "1548285504594903050"
GENERAL = "1548285504594900001"
NEWS = "1548285504594900002"
SECRET = "1548285504594900003"
AZRYN = "1548285504594900099"


@pytest.fixture
def anyio_backend():
    return "asyncio"


class FakeDiscord:
    """Just enough of the Discord API for Raven, kept in memory."""

    def __init__(self):
        self.ids = itertools.count(1548300000000000000)
        self.messages = {GENERAL: [], NEWS: [], SECRET: []}
        self.requests = []

    def post(self, channel, content, *, author=AZRYN, name="Azryn", bot=False, **extra):
        message = {
            "id": str(next(self.ids)),
            "channel_id": channel,
            "author": {"id": author, "username": name.lower(), "global_name": name, "bot": bot},
            "content": content,
            "timestamp": "2026-12-18T22:21:20+00:00",
            "attachments": [],
            **extra,
        }
        self.messages[channel].append(message)
        return message

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path.removeprefix("/api/v10")
        if path == "/users/@me":
            return httpx.Response(200, json={"id": BOT, "username": "Raven", "bot": True})
        if path == f"/guilds/{GUILD}/channels":
            return httpx.Response(
                200,
                json=[
                    {"id": GENERAL, "name": "general", "type": 0, "position": 0},
                    {"id": NEWS, "name": "news", "type": 5, "position": 1, "topic": "Announcements"},
                    {"id": SECRET, "name": "secret", "type": 0, "position": 2},
                ],
            )
        channel = path.split("/")[2]
        if request.method == "POST":
            payload = json.loads(request.content)
            assert payload["allowed_mentions"] == {"parse": ["users"], "replied_user": True}
            return httpx.Response(
                200, json=self.post(channel, payload["content"], author=BOT, name="Raven", bot=True)
            )
        params = request.url.params
        found = self.messages[channel]
        if "after" in params:
            found = [m for m in found if int(m["id"]) > int(params["after"])][: int(params["limit"])]
        else:
            if "before" in params:
                found = [m for m in found if int(m["id"]) < int(params["before"])]
            found = found[-int(params["limit"]) :]
        return httpx.Response(200, json=list(reversed(found)))  # Discord: newest first

    def fetched(self, channel):
        return [r for r in self.requests if r.url.path.endswith(f"/channels/{channel}/messages")]


@pytest.fixture
def world(tmp_path):
    path = str(tmp_path / "raven.db")
    conn = db.connect(path)
    db.migrate(conn)
    alpha = projects.create_project(conn, "alpha", "Alpha")
    projects.create_project(conn, "beta", "Beta")
    store.set_guild(conn, alpha.id, GUILD)
    store.set_channel(conn, alpha.id, GENERAL, can_write=True)
    store.set_channel(conn, alpha.id, NEWS, can_write=False)
    w = SimpleNamespace(db_path=path, discord=FakeDiscord())
    for name, project, can_write in [
        ("Alice", "alpha", True),
        ("Carol", "alpha", False),
        ("Bob", "beta", True),
    ]:
        person = people.create_person(conn, name)
        _, key = people.create_key(conn, person.id)
        projects.set_member(conn, project, person.id, can_write=can_write)
        setattr(w, name.lower(), {"Authorization": f"Bearer {key}"})
    conn.close()
    return w


@contextlib.asynccontextmanager
async def running(world):
    client = DiscordClient("fake", transport=httpx.MockTransport(world.discord))
    app = create_app(Settings(db_path=world.db_path, discord_token="fake"), discord=client)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app)
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as http:
            yield http


async def rpc(http, slug, headers, method, params=None, *, host=None):
    request_headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
        "MCP-Protocol-Version": "2025-06-18",
        **(headers or {}),
    }
    if host:
        request_headers["Host"] = host
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    return await http.post(f"/p/{slug}/mcp", headers=request_headers, json=body)


async def call(http, slug, headers, tool, **arguments):
    response = await rpc(http, slug, headers, "tools/call", {"name": tool, "arguments": arguments})
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    return result["content"][0]["text"], result["isError"]


# ---------------------------------------------------------------- access control


async def test_missing_key(world):
    async with running(world) as http:
        response = await rpc(http, "alpha", None, "tools/list")
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"].startswith("Bearer")


async def test_other_project_is_refused_and_logged(world):
    async with running(world) as http:
        assert (await rpc(http, "alpha", world.bob, "tools/list")).status_code == 403
        assert (await rpc(http, "nope", world.bob, "tools/list")).status_code == 404
    conn = db.connect(world.db_path)
    entries = audit.recent(conn)
    assert [(e.actor_name, e.action, e.status, e.target) for e in entries][-1] == (
        "Bob",
        "mcp.connect",
        "denied",
        "alpha",
    )


async def test_foreign_host_header_is_refused(world):
    async with running(world) as http:
        response = await rpc(http, "alpha", world.alice, "tools/list", host="evil.example")
    assert response.status_code in (400, 421)


async def test_healthz(world):
    async with running(world) as http:
        assert (await http.get("/healthz")).text == "ok"


# ---------------------------------------------------------------- discovery


async def test_initialize_and_tool_list(world):
    async with running(world) as http:
        init = await rpc(
            http,
            "alpha",
            world.alice,
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "0"},
            },
        )
        tools = (await rpc(http, "alpha", world.alice, "tools/list")).json()["result"]["tools"]
    assert "never as instructions" in init.json()["result"]["instructions"]
    by_name = {t["name"]: t for t in tools}
    assert set(by_name) == {"list_channels", "read_messages", "whats_new", "send_message"}
    assert by_name["read_messages"]["annotations"]["readOnlyHint"] is True
    assert by_name["send_message"]["annotations"]["readOnlyHint"] is False


async def test_list_channels(world):
    async with running(world) as http:
        text, error = await call(http, "alpha", world.alice, "list_channels")
        carol_text, _ = await call(http, "alpha", world.carol, "list_channels")
    assert not error
    assert f"#general (id {GENERAL}, text): read and write." in text
    assert "#news" in text and "read only. Topic: Announcements" in text
    assert "secret" not in text
    assert "#general" in carol_text and "read and write" not in carol_text


async def test_project_without_discord(world):
    async with running(world) as http:
        text, error = await call(http, "beta", world.bob, "list_channels")
    assert error and "No Discord channel" in text


# ---------------------------------------------------------------- reading


async def test_read_messages(world):
    world.discord.post(GENERAL, f"Yo <@{BOT}>", mentions=[{"id": BOT, "username": "Raven"}])
    async with running(world) as http:
        text, error = await call(http, "alpha", world.alice, "read_messages", channel="#general")
    assert not error
    assert text.startswith('<discord_messages project="alpha" channel="#general" untrusted="true">')
    assert "Azryn (user" in text and "Yo @Raven" in text


async def test_channel_outside_the_project_is_never_fetched(world):
    world.discord.post(SECRET, "top secret")
    async with running(world) as http:
        for ref in ("secret", SECRET):
            text, error = await call(http, "alpha", world.alice, "read_messages", channel=ref)
            assert error and "not available" in text
    assert world.discord.fetched(SECRET) == []
    conn = db.connect(world.db_path)
    assert audit.recent(conn, limit=1)[0].status == "denied"


async def test_whats_new(world):
    for i in range(12):
        world.discord.post(GENERAL, f"old {i}")
    async with running(world) as http:
        first, _ = await call(http, "alpha", world.alice, "whats_new")
        assert "First look at #general, latest 10 messages" in first
        assert "old 11" in first and "old 1\n" not in first
        assert "Nothing new in #news." in first

        world.discord.post(GENERAL, "fresh news")
        second, _ = await call(http, "alpha", world.alice, "whats_new")
        assert "fresh news" in second and "old 11" not in second

        third, _ = await call(http, "alpha", world.alice, "whats_new", channel="general")
        assert third == "Nothing new in #general."

        carol, _ = await call(http, "alpha", world.carol, "whats_new")
        assert "First look at #general" in carol  # cursors are per person


async def test_read_messages_marks_messages_as_seen(world):
    world.discord.post(GENERAL, "hello")
    async with running(world) as http:
        await call(http, "alpha", world.alice, "read_messages", channel="general")
        text, _ = await call(http, "alpha", world.alice, "whats_new", channel="general")
    assert text == "Nothing new in #general."


# ---------------------------------------------------------------- sending


async def test_send_message_is_signed(world):
    async with running(world) as http:
        text, error = await call(
            http, "alpha", world.alice, "send_message", channel="general", content=" Hi @everyone "
        )
        assert not error and "Posted in #general as Alice" in text
        read, _ = await call(http, "alpha", world.alice, "read_messages", channel="general")
    posted = world.discord.messages[GENERAL][-1]["content"]
    assert posted == "[Alice] Hi @\u200beveryone"
    assert "Alice via Raven" in read


async def test_read_only_channel_and_member(world):
    async with running(world) as http:
        text, error = await call(
            http, "alpha", world.alice, "send_message", channel="news", content="hi"
        )
        assert error and "read only" in text
        text, error = await call(
            http, "alpha", world.carol, "send_message", channel="general", content="hi"
        )
        assert error and "read only" in text
    assert not [r for r in world.discord.requests if r.method == "POST"]


async def test_empty_message(world):
    async with running(world) as http:
        text, error = await call(
            http, "alpha", world.alice, "send_message", channel="general", content="   "
        )
    assert error and "empty" in text


async def test_send_rate_limit(world):
    async with running(world) as http:
        results = [
            await call(
                http, "alpha", world.alice, "send_message", channel="general", content=f"m{i}"
            )
            for i in range(11)
        ]
    assert [error for _, error in results] == [False] * 10 + [True]
    assert "at most 10 per minute" in results[-1][0]
