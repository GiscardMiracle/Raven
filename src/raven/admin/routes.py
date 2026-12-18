"""Admin web pages, mounted under /admin."""

import logging
from collections.abc import Awaitable, Callable
from functools import wraps
from pathlib import Path

from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.responses import RedirectResponse, Response
from starlette.routing import Mount, Route, Router
from starlette.staticfiles import StaticFiles
from starlette.templating import Jinja2Templates
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from raven.admin import accounts, security
from raven.admin.security import LoginThrottle, SecretBox
from raven.core import audit
from raven.mcp_server.context import Services

log = logging.getLogger(__name__)

# The __Host- prefix makes browsers enforce Secure, Path=/ and no Domain attribute,
# so no other site or subdomain can set or overwrite this cookie.
COOKIE = "__Host-raven_admin"
_HERE = Path(__file__).parent

Handler = Callable[[Request], Awaitable[Response]]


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


class AdminSite:
    def __init__(self, services: Services, box: SecretBox) -> None:
        self.services = services
        self.box = box
        self.throttle = LoginThrottle()
        self.templates = Jinja2Templates(directory=_HERE / "templates")

    # ------------------------------------------------------------ helpers

    def render(self, request: Request, template: str, status_code: int = 200, **context) -> Response:
        token = getattr(request.state, "session_token", None)
        context.setdefault("admin", getattr(request.state, "admin", None))
        context["csrf"] = security.csrf_token(token) if token else ""
        return self.templates.TemplateResponse(request, template, context, status_code=status_code)

    def audit(self, request: Request, action: str, status: str, **fields) -> None:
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
    def login_required(handler: Callable) -> Callable:
        """Redirect to the login page without a live session; check CSRF on POST."""

        @wraps(handler)
        async def wrapper(self: "AdminSite", request: Request) -> Response:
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
                form = await request.form()
                if not security.check_csrf(token, form.get("csrf")):
                    return Response("Invalid CSRF token", status_code=403)
            return await handler(self, request)

        return wrapper

    # ------------------------------------------------------------ pages

    async def login_page(self, request: Request) -> Response:
        return self.render(request, "login.html")

    async def login(self, request: Request) -> Response:
        form = await request.form()
        username = str(form.get("username", "")).strip().lower()
        password = str(form.get("password", ""))
        code = str(form.get("code", ""))
        ip = request.client.host if request.client else "unknown"

        if self.throttle.blocked(("ip", ip), ("user", username)):
            self.audit(request, "admin.login", "denied", target=username, detail=f"throttled, {ip}")
            return self.render(
                request,
                "login.html",
                status_code=429,
                error="Too many failed attempts. Try again in 15 minutes.",
            )

        with self.services.db() as conn:
            admin = accounts.verify_login(conn, self.box, username, password, code)
            token = accounts.create_session(conn, admin.id) if admin else None

        if admin is None or token is None:
            self.throttle.record_failure(("ip", ip), ("user", username))
            self.audit(request, "admin.login", "denied", target=username, detail=ip)
            return self.render(
                request, "login.html", status_code=401, error="Invalid username, password or code."
            )

        self.audit(request, "admin.login", "ok", actor_id=admin.id, detail=ip)
        response = RedirectResponse("/admin/", status_code=303)
        response.set_cookie(
            COOKIE,
            token,
            max_age=accounts.SESSION_LIFETIME,
            path="/",
            secure=True,
            httponly=True,
            samesite="strict",
        )
        return response

    @login_required
    async def logout(self, request: Request) -> Response:
        with self.services.db() as conn:
            accounts.delete_session(conn, request.state.session_token)
        self.audit(request, "admin.logout", "ok")
        response = RedirectResponse("/admin/login", status_code=303)
        response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="strict")
        return response

    @login_required
    async def dashboard(self, request: Request) -> Response:
        with self.services.db() as conn:
            counts = conn.execute(
                """
                SELECT
                  (SELECT count(*) FROM projects WHERE archived_at IS NULL),
                  (SELECT count(*) FROM people WHERE disabled_at IS NULL),
                  (SELECT count(*) FROM api_keys WHERE revoked_at IS NULL)
                """
            ).fetchone()
            recovery_left = accounts.remaining_recovery_codes(conn, request.state.admin.id)
            entries = audit.recent(conn, limit=15)
        return self.render(
            request,
            "dashboard.html",
            projects=counts[0],
            people=counts[1],
            keys=counts[2],
            recovery_left=recovery_left,
            entries=entries,
        )

    # ------------------------------------------------------------ routing

    def mount(self) -> Mount:
        router = Router(
            routes=[
                Route("/", self.dashboard),
                Route("/login", self.login_page, methods=["GET"]),
                Route("/login", self.login, methods=["POST"]),
                Route("/logout", self.logout, methods=["POST"]),
                Mount("/static", StaticFiles(directory=_HERE / "static"), name="static"),
            ]
        )
        return Mount("/admin", app=SecurityHeaders(router))
