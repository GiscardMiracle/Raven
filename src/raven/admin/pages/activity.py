"""Admin screen: the audit log."""

from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from raven.admin.base import BaseSite, login_required
from raven.core import audit, projects
from raven.core.errors import NotFound

LIMITS = (50, 200, 1000)


class ActivityPages(BaseSite):
    @login_required
    async def audit_log(self, request: Request) -> Response:
        slug = request.query_params.get("project") or None
        try:
            limit = int(request.query_params.get("limit", LIMITS[0]))
        except ValueError:
            limit = LIMITS[0]
        limit = limit if limit in LIMITS else LIMITS[0]
        with self.services.db() as conn:
            all_projects = projects.list_projects(conn)
            try:
                project_id = projects.get_project(conn, slug).id if slug else None
            except NotFound:
                slug, project_id = None, None
            entries = audit.recent(conn, limit=limit, project_id=project_id)
        return self.render(
            request,
            "audit.html",
            entries=entries,
            projects=all_projects,
            selected=slug,
            limit=limit,
            limits=LIMITS,
        )

    def activity_routes(self) -> list[Route]:
        return [Route("/audit", self.audit_log, methods=["GET"])]
