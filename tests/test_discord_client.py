"""Discord client tests, against a fake Discord (httpx.MockTransport): no network."""

import json

import httpx
import pytest

from raven.connectors.discord import client as discord
from raven.connectors.discord.client import DiscordClient, DiscordError

GUILD = "1548285504594903050"
CHANNEL = "1548285505098219591"
MESSAGE = "1548300000000000001"

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


def api_message(id_, content="hello", **extra):
    return {
        "id": id_,
        "channel_id": CHANNEL,
        "author": {"id": "1", "username": "alice", "global_name": "Alice"},
        "content": content,
        "timestamp": "2026-12-18T21:00:00+00:00",
        "attachments": [],
        **extra,
    }


def fake_discord(handler):
    """Build a client whose requests go to `handler` instead of discord.com."""
    requests = []

    def record(request):
        requests.append(request)
        return handler(request)

    return DiscordClient("fake-token", transport=httpx.MockTransport(record)), requests


async def test_sends_bot_token_and_user_agent():
    client, requests = fake_discord(lambda r: httpx.Response(200, json={"id": "1"}))
    await client.current_user()
    assert requests[0].headers["Authorization"] == "Bot fake-token"
    assert requests[0].headers["User-Agent"].startswith("DiscordBot (")


async def test_text_channels_are_filtered_and_sorted():
    channels = [
        {"id": "3", "name": "voice", "type": 2, "position": 0},
        {"id": "2", "name": "news", "type": 5, "position": 2},
        {"id": "1", "name": "general", "type": 0, "position": 1, "topic": "chat"},
        {"id": "4", "name": "Category", "type": 4, "position": 0},
    ]
    client, _ = fake_discord(lambda r: httpx.Response(200, json=channels))
    result = await client.text_channels(GUILD)
    assert [(c.name, c.kind) for c in result] == [("general", "text"), ("news", "announcement")]
    assert result[0].topic == "chat"


async def test_messages_are_returned_oldest_first():
    data = [api_message("300"), api_message("100"), api_message("200")]
    client, requests = fake_discord(lambda r: httpx.Response(200, json=data))
    result = await client.messages(CHANNEL, limit=3, after=MESSAGE)
    assert [m.id for m in result] == ["100", "200", "300"]
    assert requests[0].url.params["after"] == MESSAGE
    assert requests[0].url.params["limit"] == "3"


async def test_message_parsing():
    data = api_message(
        MESSAGE,
        message_reference={"message_id": "42"},
        attachments=[{"filename": "plan.pdf", "url": "https://cdn.example/plan.pdf"}],
    )
    message = discord.Message.from_api(data)
    assert message.author_name == "Alice"
    assert message.reply_to_id == "42"
    assert message.attachments[0].filename == "plan.pdf"
    assert message.mentions == ()


def test_mentions_are_parsed():
    data = api_message(MESSAGE, mentions=[{"id": "7", "username": "bob", "global_name": None}])
    assert discord.Message.from_api(data).mentions == (("7", "bob"),)


async def test_send_message_blocks_mass_mentions_and_replies():
    client, requests = fake_discord(lambda r: httpx.Response(200, json=api_message(MESSAGE)))
    await client.send_message(CHANNEL, "hi @everyone", reply_to="1548299999999999999")
    payload = json.loads(requests[0].content)
    assert payload["allowed_mentions"] == {"parse": ["users"], "replied_user": True}
    assert payload["content"] == "hi @\u200beveryone"
    assert payload["message_reference"]["message_id"] == "1548299999999999999"


@pytest.mark.parametrize("content", ["", "   ", "x" * 2001])
async def test_send_message_rejects_bad_content(content):
    client, requests = fake_discord(lambda r: httpx.Response(200))
    with pytest.raises(ValueError):
        await client.send_message(CHANNEL, content)
    assert requests == []


@pytest.mark.parametrize("bad_id", ["abc", "123", f"{CHANNEL}/../../guilds/{GUILD}", "", "1" * 21])
async def test_ids_are_validated_before_any_request(bad_id):
    client, requests = fake_discord(lambda r: httpx.Response(200, json=[]))
    with pytest.raises(ValueError):
        await client.messages(bad_id)
    assert requests == []


async def test_limit_is_bounded():
    client, _ = fake_discord(lambda r: httpx.Response(200, json=[]))
    for limit in (0, 101):
        with pytest.raises(ValueError):
            await client.messages(CHANNEL, limit=limit)


async def test_errors_carry_discord_code():
    body = {"message": "Missing Access", "code": 50001}
    client, _ = fake_discord(lambda r: httpx.Response(403, json=body))
    with pytest.raises(DiscordError) as info:
        await client.messages(CHANNEL)
    assert (info.value.status, info.value.code) == (403, 50001)


async def test_short_rate_limit_is_retried_once(monkeypatch):
    slept = []

    async def fake_sleep(seconds):
        slept.append(seconds)

    monkeypatch.setattr(discord.asyncio, "sleep", fake_sleep)
    responses = iter([httpx.Response(429, json={"retry_after": 0.5}), httpx.Response(200, json=[])])
    client, requests = fake_discord(lambda r: next(responses))
    assert await client.messages(CHANNEL) == []
    assert slept == [0.5]
    assert len(requests) == 2


async def test_long_rate_limit_is_not_retried():
    client, requests = fake_discord(lambda r: httpx.Response(429, json={"retry_after": 60}))
    with pytest.raises(DiscordError) as info:
        await client.messages(CHANNEL)
    assert info.value.status == 429
    assert len(requests) == 1


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("@everyone", "@\u200beveryone"),
        ("hey @here and @everyone!", "hey @\u200bhere and @\u200beveryone!"),
        ("mail me at alice@example.com", "mail me at alice@example.com"),
        ("<@1548285504594903050>", "<@1548285504594903050>"),
    ],
)
def test_neutralize_mass_mentions(text, expected):
    assert discord.neutralize_mass_mentions(text) == expected
