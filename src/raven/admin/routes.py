"""Admin web pages, mounted under /admin."""

from starlette.requests import Request
from starlette.responses import RedirectResponse, Response
from starlette.routing import Mount, Route, Router
from starlette.staticfiles import StaticFiles

from raven.admin import accounts
from raven.admin.base import COOKIE, HERE, SecurityHeaders, login_required
from raven.admin.pages.activity import ActivityPages
from raven.admin.pages.people import PeoplePages
from raven.admin.pages.projects import ProjectPages
from raven.admin.security import LoginThrottle, SecretBox
from raven.config import Settings
from raven.core import audit
from raven.mcp_server.context import Services


class AdminSite(ProjectPages, PeoplePages, ActivityPages):
    def __init__(self, services: Services, box: SecretBox, settings: Settings) -> None:
        super().__init__(services, box, settings)
        self.throttle = LoginThrottle()

    # ------------------------------------------------------------ login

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
        self.audit(request, "admin.logout")
        response = RedirectResponse("/admin/login", status_code=303)
        response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="strict")
        return response

    # ------------------------------------------------------------ dashboard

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

    def routes(self) -> list:
        return [
            Route("/", self.dashboard),
            Route("/login", self.login_page, methods=["GET"]),
            Route("/login", self.login, methods=["POST"]),
            Route("/logout", self.logout, methods=["POST"]),
            *self.project_routes(),
            *self.people_routes(),
            *self.activity_routes(),
            Mount("/static", StaticFiles(directory=HERE / "static"), name="static"),
        ]

    def mount(self) -> Mount:
        return Mount("/admin", app=SecurityHeaders(Router(routes=self.routes())))
