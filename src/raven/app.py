"""The Raven web application: MCP endpoints per project, admin page, guides, health check."""

import contextlib
import logging
from collections.abc import AsyncIterator
from urllib.parse import urlsplit

from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse, RedirectResponse
from starlette.routing import Route

from raven.admin.routes import AdminSite
from raven.admin.security import SecretBox
from raven.config import Settings
from raven.connectors.discord.client import DiscordClient
from raven.core import db
from raven.guides import GuideSite
from raven.mcp_server.context import Services
from raven.mcp_server.server import ProjectEndpoint, build_mcp_server

log = logging.getLogger(__name__)


def transport_security(public_url: str | None) -> TransportSecuritySettings:
    """Only accept requests addressed to us (protection against DNS rebinding)."""
    hosts = ["127.0.0.1", "127.0.0.1:*", "localhost", "localhost:*", "[::1]", "[::1]:*"]
    origins = ["http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*"]
    if public_url:
        url = urlsplit(public_url)
        hosts += [url.netloc, f"{url.hostname}:*"]
        origins.append(f"{url.scheme}://{url.netloc}")
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True, allowed_hosts=hosts, allowed_origins=origins
    )


async def healthz(request: Request) -> PlainTextResponse:
    return PlainTextResponse("ok")


async def home(request: Request) -> RedirectResponse:
    return RedirectResponse("/docs/")


def create_app(settings: Settings, *, discord: DiscordClient | None = None) -> Starlette:
    services = Services(
        db_path=settings.db_path, discord=discord or DiscordClient(settings.discord_token)
    )
    mcp = build_mcp_server(services, transport_security(settings.public_url))

    @contextlib.asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        with services.db() as conn:
            db.migrate(conn)
        async with mcp.session_manager.run():
            yield
        await services.discord.aclose()

    routes = [
        Route(
            "/p/{slug}/mcp",
            ProjectEndpoint(mcp.session_manager, services),
            methods=["GET", "POST", "DELETE"],
        ),
        Route("/healthz", healthz),
        Route("/", home),
        *GuideSite(
            settings.docs_dir,
            public_url=settings.public_url,
            admin_enabled=settings.secret_key is not None,
        ).routes(),
    ]
    if settings.secret_key:
        routes.append(AdminSite(services, SecretBox(settings.secret_key), settings).mount())
    else:
        log.warning("RAVEN_SECRET_KEY is not set: the admin page is disabled")

    return Starlette(routes=routes, lifespan=lifespan)
