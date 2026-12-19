"""Admin screens: projects, their Discord server, channels and members."""

from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from raven.admin.base import BaseSite, login_required
from raven.connectors.discord import store
from raven.connectors.discord.client import DiscordError
from raven.core import people, projects
from raven.core.errors import Conflict, NotFound

# View Channels (1024) + Send Messages (2048) + Read Message History (65536)
BOT_PERMISSIONS = 1024 + 2048 + 65536


class ProjectPages(BaseSite):
    def mcp_url(self, slug: str) -> str:
        base = self.settings.public_url or "http://localhost:8000"
        return f"{base}/p/{slug}/mcp"

    def mcp_command(self, slug: str) -> str:
        # Single quotes keep ${RAVEN_KEY} literal in every shell, so the key never lands in
        # the Claude Code config: Claude Code expands the variable on each connection.
        return (
            f"claude mcp add --transport http --scope local discord {self.mcp_url(slug)} "
            "--header 'Authorization: Bearer ${RAVEN_KEY}'"
        )

    # ------------------------------------------------------------ list and create

    async def _projects_page(self, request: Request, status_code: int = 200, **extra) -> Response:
        with self.services.db() as conn:
            all_projects = projects.list_projects(conn)
            counts = projects.member_counts(conn)
        return self.render(
            request,
            "projects.html",
            status_code=status_code,
            projects=all_projects,
            counts=counts,
            **extra,
        )

    @login_required
    async def projects_list(self, request: Request) -> Response:
        return await self._projects_page(request)

    @login_required
    async def project_create(self, request: Request) -> Response:
        form = request.state.form
        slug = str(form.get("slug", "")).strip().lower()
        name = str(form.get("name", "")).strip()
        try:
            if not name:
                raise ValueError("Name is required")
            with self.services.db() as conn:
                project = projects.create_project(conn, slug, name)
        except (ValueError, Conflict) as exc:
            return await self._projects_page(
                request, 400, error=str(exc), form={"slug": slug, "name": name}
            )
        self.audit(request, "admin.project.create", project_id=project.id, target=slug)
        return self.redirect(f"/admin/projects/{slug}", "project-created")

    # ------------------------------------------------------------ detail

    @login_required
    async def project_detail(self, request: Request) -> Response:
        return await self._project_page(request, request.path_params["slug"])

    async def _project_page(
        self, request: Request, slug: str, status_code: int = 200, error: str | None = None
    ) -> Response:
        with self.services.db() as conn:
            try:
                project = projects.get_project(conn, slug)
            except NotFound:
                return self.render(request, "message.html", 404, message="No such project.")
            guild_id = store.guild_id(conn, project.id)
            rules = {r.channel_id: r for r in store.channel_rules(conn, project.id)}
            members = projects.list_members(conn, slug)
            member_ids = {m.person_id for m in members}
            candidates = [p for p in people.list_people(conn) if p.active and p.id not in member_ids]

        guilds, channels, discord_error = [], [], None
        try:
            guilds = await self.services.discord.guilds()
            if guild_id:
                channels = await self.services.discord.text_channels(guild_id)
        except DiscordError as exc:
            discord_error = exc.message

        def mode(channel_id: str) -> str:
            rule = rules.get(channel_id)
            if rule is None:
                return "none"
            return "write" if rule.can_write else "read"

        visible = {c.id for c in channels}
        channel_rows = [(c.id, f"#{c.name}", c.kind, mode(c.id)) for c in channels] + [
            (cid, "(not visible to the bot)", "", mode(cid)) for cid in rules if cid not in visible
        ]
        return self.render(
            request,
            "project.html",
            status_code=status_code,
            error=error,
            project=project,
            guild_id=guild_id,
            guild_name=next((g.name for g in guilds if g.id == guild_id), None),
            guilds=guilds,
            channel_rows=channel_rows,
            members=members,
            candidates=candidates,
            discord_error=discord_error,
            mcp_command=self.mcp_command(slug),
        )

    def _active_project(self, slug: str) -> projects.Project:
        with self.services.db() as conn:
            project = projects.get_project(conn, slug)
        if not project.active:
            raise Conflict("This project is archived")
        return project

    # ------------------------------------------------------------ Discord settings

    @login_required
    async def project_guild(self, request: Request) -> Response:
        slug = request.path_params["slug"]
        guild_id = str(request.state.form.get("guild_id", ""))
        try:
            project = self._active_project(slug)
            guilds = {g.id for g in await self.services.discord.guilds()}
            if guild_id not in guilds:
                raise ValueError("The bot is not a member of that server")
            with self.services.db() as conn:
                if store.guild_id(conn, project.id) != guild_id:
                    # Channels of the previous server mean nothing on the new one.
                    store.clear_channels(conn, project.id)
                    store.set_guild(conn, project.id, guild_id)
        except (ValueError, Conflict, NotFound, DiscordError) as exc:
            return await self._project_page(request, slug, 400, error=str(exc))
        self.audit(request, "admin.project.guild", project_id=project.id, target=guild_id)
        return self.redirect(f"/admin/projects/{slug}", "guild-set")

    @login_required
    async def project_channels(self, request: Request) -> Response:
        slug = request.path_params["slug"]
        form = request.state.form
        try:
            project = self._active_project(slug)
            with self.services.db() as conn:
                guild_id = store.guild_id(conn, project.id)
                configured = {r.channel_id for r in store.channel_rules(conn, project.id)}
            if guild_id is None:
                raise ValueError("Choose a Discord server first")
            # Only channels the bot really sees on that server can be added, whatever
            # the submitted form contains.
            visible = {c.id for c in await self.services.discord.text_channels(guild_id)}
            summary = []
            with self.services.db() as conn:
                for channel_id in sorted(visible | configured):
                    choice = form.get(f"ch_{channel_id}", "none")
                    if choice in ("read", "write") and channel_id in visible:
                        store.set_channel(
                            conn, project.id, channel_id, can_read=True, can_write=choice == "write"
                        )
                        summary.append(f"{channel_id}:{choice}")
                    elif choice == "none" and channel_id in configured:
                        store.remove_channel(conn, project.id, channel_id)
        except (ValueError, Conflict, NotFound, DiscordError) as exc:
            return await self._project_page(request, slug, 400, error=str(exc))
        self.audit(
            request,
            "admin.project.channels",
            project_id=project.id,
            target=slug,
            detail=" ".join(summary) or "none",
        )
        return self.redirect(f"/admin/projects/{slug}", "channels-saved")

    # ------------------------------------------------------------ members

    @login_required
    async def member_set(self, request: Request) -> Response:
        slug = request.path_params["slug"]
        form = request.state.form
        try:
            project = self._active_project(slug)
            person_id = int(form.get("person_id", ""))
            can_write = form.get("rights") == "write"
            with self.services.db() as conn:
                if not people.get_person(conn, person_id).active:
                    raise Conflict("That person is disabled")
                projects.set_member(conn, slug, person_id, can_write=can_write)
        except (ValueError, Conflict, NotFound) as exc:
            return await self._project_page(request, slug, 400, error=str(exc))
        self.audit(
            request,
            "admin.member.set",
            project_id=project.id,
            target=str(person_id),
            detail="write" if can_write else "read",
        )
        return self.redirect(f"/admin/projects/{slug}", "member-saved")

    @login_required
    async def member_remove(self, request: Request) -> Response:
        slug = request.path_params["slug"]
        person_id = request.path_params["person_id"]
        try:
            with self.services.db() as conn:
                project = projects.get_project(conn, slug)
                projects.remove_member(conn, slug, person_id)
        except NotFound as exc:
            return await self._project_page(request, slug, 400, error=str(exc))
        self.audit(request, "admin.member.remove", project_id=project.id, target=str(person_id))
        return self.redirect(f"/admin/projects/{slug}", "member-removed")

    @login_required
    async def project_archive(self, request: Request) -> Response:
        slug = request.path_params["slug"]
        try:
            with self.services.db() as conn:
                project = projects.get_project(conn, slug)
                projects.archive_project(conn, slug)
        except NotFound:
            return self.render(request, "message.html", 404, message="No such project.")
        self.audit(request, "admin.project.archive", project_id=project.id, target=slug)
        return self.redirect(f"/admin/projects/{slug}", "project-archived")

    # ------------------------------------------------------------ bot invitation

    @login_required
    async def invite(self, request: Request) -> Response:
        link, error = None, None
        try:
            application_id = await self.services.bot_user_id()
            link = (
                f"https://discord.com/oauth2/authorize?client_id={application_id}"
                f"&scope=bot&permissions={BOT_PERMISSIONS}&integration_type=0"
            )
        except DiscordError as exc:
            error = exc.message
        return self.render(request, "invite.html", link=link, discord_error=error)

    def project_routes(self) -> list[Route]:
        return [
            Route("/projects", self.projects_list, methods=["GET"]),
            Route("/projects", self.project_create, methods=["POST"]),
            Route("/projects/{slug}", self.project_detail, methods=["GET"]),
            Route("/projects/{slug}/guild", self.project_guild, methods=["POST"]),
            Route("/projects/{slug}/channels", self.project_channels, methods=["POST"]),
            Route("/projects/{slug}/members", self.member_set, methods=["POST"]),
            Route(
                "/projects/{slug}/members/{person_id:int}/remove",
                self.member_remove,
                methods=["POST"],
            ),
            Route("/projects/{slug}/archive", self.project_archive, methods=["POST"]),
            Route("/invite", self.invite, methods=["GET"]),
        ]
