"""Minimal async client for the Discord REST API (v10).

Only what Raven needs: list guilds and channels, read and send messages.
No Gateway (WebSocket) connection: plain HTTPS requests only.
"""

import asyncio
import re
from dataclasses import dataclass
from typing import Any

import httpx

API_BASE = "https://discord.com/api/v10"
USER_AGENT = "DiscordBot (https://github.com/GiscardMiracle/Raven, 0.1.0)"
MAX_MESSAGE_LENGTH = 2000
MAX_FETCH = 100

# Channel types Raven can read from and post to.
# https://discord.com/developers/docs/resources/channel#channel-object-channel-types
TEXT_CHANNEL_TYPES = {0: "text", 5: "announcement"}

# Never let a message ping @everyone, @here or a role. Mentioning a person still works.
SAFE_MENTIONS = {"parse": ["users"], "replied_user": True}

# SAFE_MENTIONS stops the notification, but Discord apps still render "@everyone" as a
# highlighted mention. A zero-width space after the "@" makes it plain text.
_MASS_MENTION = re.compile(r"@(everyone|here)")
_ZERO_WIDTH_SPACE = "\u200b"

# Wait at most this long when Discord asks us to slow down, then retry once.
MAX_RETRY_AFTER = 5.0

_SNOWFLAKE = re.compile(r"\d{17,20}")


class DiscordError(Exception):
    def __init__(self, status: int, message: str, code: int | None = None) -> None:
        super().__init__(f"Discord API error {status}: {message}")
        self.status = status
        self.code = code  # Discord's own error code, e.g. 50001 "Missing Access"
        self.message = message


@dataclass(frozen=True, slots=True)
class Guild:
    id: str
    name: str


@dataclass(frozen=True, slots=True)
class Channel:
    id: str
    name: str
    kind: str  # "text" or "announcement"
    topic: str | None
    position: int
    parent_id: str | None  # category


@dataclass(frozen=True, slots=True)
class Attachment:
    filename: str
    url: str


@dataclass(frozen=True, slots=True)
class Message:
    id: str
    channel_id: str
    author_id: str
    author_name: str
    author_is_bot: bool
    content: str
    timestamp: str
    reply_to_id: str | None
    attachments: tuple[Attachment, ...]
    mentions: tuple[tuple[str, str], ...] = ()  # (user id, display name) of mentioned users

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> "Message":
        author = data["author"]
        reference = data.get("message_reference") or {}
        return cls(
            id=data["id"],
            channel_id=data["channel_id"],
            author_id=author["id"],
            author_name=author.get("global_name") or author["username"],
            author_is_bot=author.get("bot", False),
            content=data.get("content", ""),
            timestamp=data["timestamp"],
            reply_to_id=reference.get("message_id"),
            attachments=tuple(
                Attachment(a["filename"], a["url"]) for a in data.get("attachments", [])
            ),
            mentions=tuple(
                (u["id"], u.get("global_name") or u["username"]) for u in data.get("mentions", [])
            ),
        )


def neutralize_mass_mentions(content: str) -> str:
    return _MASS_MENTION.sub(lambda m: "@" + _ZERO_WIDTH_SPACE + m.group(1), content)


def snowflake(value: str) -> str:
    """Validate a Discord ID before putting it in a URL path.

    Without this, a value like "123/../../guilds/456" could reach another endpoint.
    """
    value = str(value).strip()
    if not _SNOWFLAKE.fullmatch(value):
        raise ValueError(f"Not a valid Discord ID: {value!r}")
    return value


class DiscordClient:
    def __init__(self, token: str, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._http = httpx.AsyncClient(
            base_url=API_BASE,
            headers={"Authorization": f"Bot {token}", "User-Agent": USER_AGENT},
            timeout=10.0,
            transport=transport,
        )

    async def __aenter__(self) -> "DiscordClient":
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        for attempt in range(2):
            response = await self._http.request(method, path, **kwargs)
            if response.status_code == 429 and attempt == 0:
                retry_after = float(response.json().get("retry_after", MAX_RETRY_AFTER + 1))
                if retry_after <= MAX_RETRY_AFTER:
                    await asyncio.sleep(retry_after)
                    continue
            break
        if response.is_success:
            return response.json() if response.content else None
        try:
            body = response.json()
        except ValueError:
            body = {}
        raise DiscordError(
            response.status_code, body.get("message", response.reason_phrase), body.get("code")
        )

    async def current_user(self) -> dict[str, Any]:
        return await self._request("GET", "/users/@me")

    async def guilds(self) -> list[Guild]:
        data = await self._request("GET", "/users/@me/guilds")
        return [Guild(g["id"], g["name"]) for g in data]

    async def text_channels(self, guild_id: str) -> list[Channel]:
        data = await self._request("GET", f"/guilds/{snowflake(guild_id)}/channels")
        channels = [
            Channel(
                id=c["id"],
                name=c["name"],
                kind=TEXT_CHANNEL_TYPES[c["type"]],
                topic=c.get("topic"),
                position=c.get("position", 0),
                parent_id=c.get("parent_id"),
            )
            for c in data
            if c["type"] in TEXT_CHANNEL_TYPES
        ]
        return sorted(channels, key=lambda c: c.position)

    async def messages(
        self,
        channel_id: str,
        *,
        limit: int = 20,
        before: str | None = None,
        after: str | None = None,
    ) -> list[Message]:
        """Fetch messages, oldest first (Discord returns newest first)."""
        if not 1 <= limit <= MAX_FETCH:
            raise ValueError(f"limit must be between 1 and {MAX_FETCH}")
        params: dict[str, Any] = {"limit": limit}
        if before:
            params["before"] = snowflake(before)
        if after:
            params["after"] = snowflake(after)
        data = await self._request(
            "GET", f"/channels/{snowflake(channel_id)}/messages", params=params
        )
        return sorted((Message.from_api(m) for m in data), key=lambda m: int(m.id))

    async def send_message(
        self, channel_id: str, content: str, *, reply_to: str | None = None
    ) -> Message:
        if not content.strip():
            raise ValueError("Message is empty")
        content = neutralize_mass_mentions(content)
        if len(content) > MAX_MESSAGE_LENGTH:
            raise ValueError(
                f"Message is {len(content)} characters long, Discord allows {MAX_MESSAGE_LENGTH}"
            )
        payload: dict[str, Any] = {"content": content, "allowed_mentions": SAFE_MENTIONS}
        if reply_to:
            payload["message_reference"] = {
                "message_id": snowflake(reply_to),
                "fail_if_not_exists": False,
            }
        data = await self._request(
            "POST", f"/channels/{snowflake(channel_id)}/messages", json=payload
        )
        return Message.from_api(data)
