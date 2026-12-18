"""The MCP server, and the HTTP endpoint that guards it: /p/<slug>/mcp."""

import logging

from mcp.server.mcpserver import MCPServer
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import Receive, Scope, Send

from raven.connectors.discord import tools as discord_tools
from raven.core import audit
from raven.core.auth import AuthError, authenticate
from raven.mcp_server.context import ACCESS_SCOPE_KEY, Services

log = logging.getLogger(__name__)

REQUESTS_PER_MINUTE = 120


def build_mcp_server(services: Services, transport_security: TransportSecuritySettings) -> MCPServer:
    mcp = MCPServer("raven", instructions=discord_tools.INSTRUCTIONS)
    discord_tools.register(mcp, services)
    # Stateless: every HTTP request stands alone, no session kept in memory.
    # JSON responses: one plain JSON answer per request, no event stream needed.
    mcp.streamable_http_app(
        stateless_http=True, json_response=True, transport_security=transport_security
    )
    return mcp


class ProjectEndpoint:
    """ASGI app for /p/{slug}/mcp: authenticate, rate limit, then hand over to MCP."""

    def __init__(self, session_manager: StreamableHTTPSessionManager, services: Services):
        self._session_manager = session_manager
        self._services = services

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        slug = scope["path_params"]["slug"]
        header = Request(scope).headers.get("authorization")
        try:
            with self._services.db() as conn:
                access = authenticate(conn, slug, header)
        except AuthError as exc:
            await self._refuse(exc, slug, scope, receive, send)
            return

        if not self._services.limiter.allow(("http", access.key_id), REQUESTS_PER_MINUTE):
            response = JSONResponse(
                {"error": "Too many requests"}, status_code=429, headers={"Retry-After": "60"}
            )
            await response(scope, receive, send)
            return

        scope[ACCESS_SCOPE_KEY] = access
        await self._session_manager.handle_request(scope, receive, send)

    async def _refuse(
        self, exc: AuthError, slug: str, scope: Scope, receive: Receive, send: Send
    ) -> None:
        if exc.person_id is not None:
            # A valid key used on the wrong project: worth keeping a trace.
            with self._services.db() as conn:
                audit.record(
                    conn,
                    actor_type="person",
                    actor_id=exc.person_id,
                    action="mcp.connect",
                    target=slug,
                    status="denied",
                    detail=exc.reason,
                )
        log.info("Refused MCP request on %r: %s %s", slug, exc.status, exc.reason)
        headers = {"WWW-Authenticate": 'Bearer realm="raven"'} if exc.status == 401 else None
        response = JSONResponse({"error": exc.reason}, status_code=exc.status, headers=headers)
        await response(scope, receive, send)
