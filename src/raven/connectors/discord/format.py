"""Turn Discord messages into text for the model.

Messages are wrapped in a ``<discord_messages untrusted="true">`` block so the model
can tell data written by third parties apart from instructions.
"""

import re
from collections.abc import Iterable
from datetime import datetime

from raven.connectors.discord.client import Message

_USER_MENTION = re.compile(r"<@!?(\d{17,20})>")
_PREFIX = re.compile(r"\[([^\]\n]{1,32})\] (.*)", re.DOTALL)
_TAG = "discord_messages"


def author_prefix(display_name: str) -> str:
    return f"[{display_name}] "


def _timestamp(value: str) -> str:
    try:
        return datetime.fromisoformat(value).strftime("%Y-%m-%d %H:%M UTC")
    except ValueError:
        return value


def _escape(text: str) -> str:
    """Stop a message from closing the wrapper block and posing as instructions."""
    return re.sub(rf"<(/?){_TAG}", rf"<\1{_TAG}_", text, flags=re.IGNORECASE)


def _resolve_mentions(message: Message) -> str:
    names = dict(message.mentions)

    def replace(match: re.Match[str]) -> str:
        user_id = match.group(1)
        return f"@{names[user_id]}" if user_id in names else match.group(0)

    return _USER_MENTION.sub(replace, message.content)


def render_message(message: Message, *, bot_user_id: str | None) -> str:
    content = _resolve_mentions(message)
    author = f"{message.author_name} (user {message.author_id})"
    if bot_user_id and message.author_id == bot_user_id:
        # Sent through Raven: show who really wrote it.
        match = _PREFIX.fullmatch(content)
        if match:
            author, content = f"{match.group(1)} via Raven", match.group(2)
    elif message.author_is_bot:
        author += " [bot]"

    details = f"msg {message.id}"
    if message.reply_to_id:
        details += f", reply to {message.reply_to_id}"
    lines = [f"[{_timestamp(message.timestamp)}] {author} ({details}): {_escape(content)}"]
    for attachment in message.attachments:
        lines.append(f"    attachment: {_escape(attachment.filename)} {attachment.url}")
    return "\n".join(lines)


def render_block(
    messages: Iterable[Message], *, project: str, channel: str, bot_user_id: str | None
) -> str:
    body = "\n".join(render_message(m, bot_user_id=bot_user_id) for m in messages)
    return (
        f'<{_TAG} project="{project}" channel="#{channel}" untrusted="true">\n'
        f"{body or '(no messages)'}\n"
        f"</{_TAG}>"
    )
