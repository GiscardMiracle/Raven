"""What MCP tools need at run time: shared services, and who is calling."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError

from raven.connectors.discord.client import DiscordClient
from raven.core import db
from raven.core.auth import Access
from raven.core.ratelimit import RateLimiter

# Key under which the endpoint stores the Access of an authenticated request in the
# ASGI scope. The MCP SDK hands that same scope to tools through ctx.request_context.
ACCESS_SCOPE_KEY = "raven.access"


@dataclass
class Services:
    db_path: str
    discord: DiscordClient
    limiter: RateLimiter = field(default_factory=RateLimiter)
    _bot_user_id: str | None = None

    @contextmanager
    def db(self) -> Iterator[sqlite3.Connection]:
        conn = db.connect(self.db_path)
        try:
            yield conn
        finally:
            conn.close()

    async def bot_user_id(self) -> str:
        """ID of the bot account, fetched once then cached."""
        if self._bot_user_id is None:
            self._bot_user_id = (await self.discord.current_user())["id"]
        return self._bot_user_id


def current_access(ctx: Context) -> Access:
    access = ctx.request_context.request.scope.get(ACCESS_SCOPE_KEY)
    if not isinstance(access, Access):
        # Cannot happen behind ProjectEndpoint; refuse rather than guess.
        raise ToolError("Request is not authenticated")
    return access
