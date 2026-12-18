"""Shared plumbing of the admin site: rendering, audit, session and CSRF checks."""

from collections.abc import Awaitable, Callable
from functools import wraps
from pathlib import Path
from typing import TypeVar

from starlette.datastructures import FormData, MutableHeaders
from starlette.requests import Request
from starlette.responses import RedirectResponse, Response
from starlette.templating import Jinja2Templates
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from raven.admin import accounts, security
from raven.admin.security import SecretBox
from raven.config import Settings
from raven.core import audit
from raven.mcp_server.context import Services

# The __Host- prefix makes browsers enforce Secure, Path=/ and no Domain attribute,
# so no other site or subdomain can set or overwrite this cookie.
COOKIE = "__Host-raven_admin"
HERE = Path(__file__).parent

# Messages shown after a redirect (?done=<code>). Only these fixed texts can appear,
# so a crafted link cannot display arbitrary text on the admin page.
NOTICES = {
    "project-created": "Project created.",
    "project-archived": "Project archived. Nobody can reach it any more.",
    "guild-set": "Discord server saved.",
    "channels-saved": "Channels saved.",
    "member-saved": "Member saved.",
    "member-removed": "Member removed.",
    "person-created": "Person created. Now give them a key and add them to a project.",
    "person-disabled": "Person disabled. All their keys stopped working.",
    "key-revoked": "Key revoked.",
}


class SecurityHeaders:
    """Strict browser security headers on every admin response."""

    HEADERS = {
        "Content-Security-Policy": (
            "default-src 'none'; style-src 'self'; img-src 'self' data:; "
            "form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
        ),
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "Cache-Control": "no-store",
    }

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in self.HEADERS.items():
                    headers.setdefault(name, value)
            await send(message)

        await self.app(scope, receive, send_with_headers)


class BaseSite:
    def __init__(self, services: Services, box: SecretBox, settings: Settings) -> None:
        self.services = services
        self.box = box
        self.settings = settings
        self.templates = Jinja2Templates(directory=HERE / "templates")

    def render(
        self, request: Request, template: str, status_code: int = 200, **context
    ) -> Response:
        token = getattr(request.state, "session_token", None)
        context.setdefault("admin", getattr(request.state, "admin", None))
        context.setdefault("notice", NOTICES.get(request.query_params.get("done", "")))
        context["csrf"] = security.csrf_token(token) if token else ""
        return self.templates.TemplateResponse(
            request, template, context, status_code=status_code
        )

    def audit(self, request: Request, action: str, status: str = "ok", **fields) -> None:
        admin = getattr(request.state, "admin", None)
        with self.services.db() as conn:
            audit.record(
                conn,
                actor_type="admin",
                actor_id=fields.pop("actor_id", admin.id if admin else None),
                action=action,
                status=status,
                **fields,
            )

    @staticmethod
    def redirect(url: str, done: str | None = None) -> RedirectResponse:
        return RedirectResponse(f"{url}?done={done}" if done else url, status_code=303)


Site = TypeVar("Site", bound=BaseSite)


def login_required(
    handler: Callable[[Site, Request], Awaitable[Response]],
) -> Callable[[Site, Request], Awaitable[Response]]:
    """Redirect to the login page without a live session; check CSRF on POST.

    On POST, the parsed form is available as ``request.state.form``.
    """

    @wraps(handler)
    async def wrapper(self: Site, request: Request) -> Response:
        token = request.cookies.get(COOKIE)
        admin = None
        if token:
            with self.services.db() as conn:
                admin = accounts.session_admin(conn, token)
        if admin is None:
            return RedirectResponse("/admin/login", status_code=303)
        request.state.admin = admin
        request.state.session_token = token
        if request.method == "POST":
            form: FormData = await request.form()
            if not security.check_csrf(token, form.get("csrf")):
                return Response("Invalid CSRF token", status_code=403)
            request.state.form = form
        return await handler(self, request)

    return wrapper
