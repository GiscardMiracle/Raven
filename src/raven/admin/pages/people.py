"""Admin screens: people and their API keys."""

from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from raven.admin.base import BaseSite, login_required
from raven.core import people, projects
from raven.core.errors import Conflict, NotFound


class PeoplePages(BaseSite):
    async def _people_page(self, request: Request, status_code: int = 200, **extra) -> Response:
        with self.services.db() as conn:
            everyone = people.list_people(conn)
            key_counts = dict(
                conn.execute(
                    "SELECT person_id, count(*) FROM api_keys WHERE revoked_at IS NULL"
                    " GROUP BY person_id"
                ).fetchall()
            )
            project_counts = dict(
                conn.execute(
                    "SELECT person_id, count(*) FROM memberships GROUP BY person_id"
                ).fetchall()
            )
        return self.render(
            request,
            "people.html",
            status_code=status_code,
            people=everyone,
            key_counts=key_counts,
            project_counts=project_counts,
            **extra,
        )

    @login_required
    async def people_list(self, request: Request) -> Response:
        return await self._people_page(request)

    @login_required
    async def person_create(self, request: Request) -> Response:
        form = request.state.form
        name = str(form.get("display_name", ""))
        note = str(form.get("note", "")).strip() or None
        try:
            with self.services.db() as conn:
                person = people.create_person(conn, name, note=note)
        except ValueError as exc:
            return await self._people_page(
                request, 400, error=str(exc), form={"display_name": name, "note": note or ""}
            )
        self.audit(request, "admin.person.create", target=str(person.id), detail=person.display_name)
        return self.redirect(f"/admin/people/{person.id}", "person-created")

    @login_required
    async def person_detail(self, request: Request) -> Response:
        return self._person_page(request, request.path_params["person_id"])

    def _person_page(
        self, request: Request, person_id: int, status_code: int = 200, error: str | None = None
    ) -> Response:
        with self.services.db() as conn:
            try:
                person = people.get_person(conn, person_id)
            except NotFound:
                return self.render(request, "message.html", 404, message="No such person.")
            keys = people.list_keys(conn, person_id)
            memberships = projects.person_projects(conn, person_id)
        return self.render(
            request,
            "person.html",
            status_code=status_code,
            error=error,
            person=person,
            keys=keys,
            memberships=memberships,
        )

    @login_required
    async def key_create(self, request: Request) -> Response:
        person_id = request.path_params["person_id"]
        label = str(request.state.form.get("label", "")).strip()[:40] or None
        try:
            with self.services.db() as conn:
                person = people.get_person(conn, person_id)
                api_key, plaintext = people.create_key(conn, person_id, label=label)
                memberships = projects.person_projects(conn, person_id)
        except NotFound:
            return self.render(request, "message.html", 404, message="No such person.")
        except Conflict as exc:
            return self._person_page(request, person_id, 400, error=str(exc))
        self.audit(request, "admin.key.create", target=str(person_id), detail=f"key {api_key.id}")
        # Rendered directly (no redirect) so the key never appears in a URL or history.
        return self.render(
            request,
            "key_created.html",
            person=person,
            api_key=api_key,
            plaintext=plaintext,
            memberships=memberships,
        )

    @login_required
    async def key_revoke(self, request: Request) -> Response:
        person_id = request.path_params["person_id"]
        key_id = request.path_params["key_id"]
        with self.services.db() as conn:
            if key_id not in {k.id for k in people.list_keys(conn, person_id)}:
                return self.render(request, "message.html", 404, message="No such key.")
            people.revoke_key(conn, key_id)
        self.audit(request, "admin.key.revoke", target=str(person_id), detail=f"key {key_id}")
        return self.redirect(f"/admin/people/{person_id}", "key-revoked")

    @login_required
    async def person_disable(self, request: Request) -> Response:
        person_id = request.path_params["person_id"]
        try:
            with self.services.db() as conn:
                people.disable_person(conn, person_id)
        except NotFound:
            return self.render(request, "message.html", 404, message="No such person.")
        self.audit(request, "admin.person.disable", target=str(person_id))
        return self.redirect(f"/admin/people/{person_id}", "person-disabled")

    def people_routes(self) -> list[Route]:
        return [
            Route("/people", self.people_list, methods=["GET"]),
            Route("/people", self.person_create, methods=["POST"]),
            Route("/people/{person_id:int}", self.person_detail, methods=["GET"]),
            Route("/people/{person_id:int}/keys", self.key_create, methods=["POST"]),
            Route(
                "/people/{person_id:int}/keys/{key_id:int}/revoke", self.key_revoke, methods=["POST"]
            ),
            Route("/people/{person_id:int}/disable", self.person_disable, methods=["POST"]),
        ]
