"""Admin management screens through HTTP, with a fake Discord."""

import html
import re

import httpx
import pyotp
import pytest
from starlette.testclient import TestClient

from raven.admin import accounts, security
from raven.app import create_app
from raven.config import Settings
from raven.connectors.discord import store
from raven.connectors.discord.client import DiscordClient
from raven.core import audit, db, people, projects
from raven.core.auth import authenticate

BOT = "1583598529564123138"
GUILD = "1548285504594903050"
OTHER_GUILD = "1548285504594903051"
GENERAL = "1548285504594900001"
NEWS = "1548285504594900002"
FOREIGN = "1548285504594900009"  # a channel of another server


def fake_discord(request: httpx.Request) -> httpx.Response:
    path = request.url.path.removeprefix("/api/v10")
    if path == "/users/@me":
        return httpx.Response(200, json={"id": BOT, "username": "Raven", "bot": True})
    if path == "/users/@me/guilds":
        return httpx.Response(
            200, json=[{"id": GUILD, "name": "Team server"}, {"id": OTHER_GUILD, "name": "Other"}]
        )
    if path == f"/guilds/{GUILD}/channels":
        return httpx.Response(
            200,
            json=[
                {"id": GENERAL, "name": "general", "type": 0, "position": 0},
                {"id": NEWS, "name": "news", "type": 5, "position": 1},
            ],
        )
    if path == f"/guilds/{OTHER_GUILD}/channels":
        return httpx.Response(200, json=[{"id": FOREIGN, "name": "x", "type": 0, "position": 0}])
    return httpx.Response(404, json={"message": "Unknown", "code": 0})


@pytest.fixture
def admin(tmp_path):
    key = security.SecretBox.generate_key()
    path = str(tmp_path / "raven.db")
    conn = db.connect(path)
    db.migrate(conn)
    secret = security.new_totp_secret()
    accounts.create_admin(conn, security.SecretBox(key), "giscard", "a very long password", secret)
    conn.close()
    discord = DiscordClient("fake", transport=httpx.MockTransport(fake_discord))
    app = create_app(
        Settings(
            db_path=path,
            discord_token="fake",
            secret_key=key,
            public_url="https://raven.example.com",
        ),
        discord=discord,
    )
    with TestClient(app, base_url="https://testserver", follow_redirects=False) as client:
        response = client.post(
            "/admin/login",
            data={
                "username": "giscard",
                "password": "a very long password",
                "code": pyotp.TOTP(secret).now(),
            },
        )
        assert response.status_code == 303
        client.db_path = path
        client.csrf = re.search(r'name="csrf" value="([0-9a-f]+)"', client.get("/admin/").text)[1]
        yield client


def post(client, url, **data):
    return client.post(url, data={"csrf": client.csrf, **data})


def conn_of(client):
    return db.connect(client.db_path)


def make_project(client, slug="alpha"):
    assert post(client, "/admin/projects", slug=slug, name="Alpha").status_code == 303


def make_person(client, name="Alice"):
    response = post(client, "/admin/people", display_name=name)
    assert response.status_code == 303
    return int(re.search(r"/admin/people/(\d+)", response.headers["location"])[1])


# ---------------------------------------------------------------- protections


ROUTES = [
    "/admin/projects",
    "/admin/projects/alpha/guild",
    "/admin/projects/alpha/channels",
    "/admin/projects/alpha/members",
    "/admin/projects/alpha/members/1/remove",
    "/admin/projects/alpha/archive",
    "/admin/people",
    "/admin/people/1/keys",
    "/admin/people/1/keys/1/revoke",
    "/admin/people/1/disable",
]


@pytest.mark.parametrize("url", ROUTES)
def test_every_form_needs_the_csrf_token(admin, url):
    assert admin.post(url, data={"csrf": "forged"}).status_code == 403


@pytest.mark.parametrize("url", ["/admin/projects", "/admin/people", "/admin/audit", "/admin/invite"])
def test_pages_need_a_session(admin, url):
    admin.cookies.clear()
    assert admin.get(url).status_code == 303


# ---------------------------------------------------------------- projects


def test_create_project(admin):
    response = post(admin, "/admin/projects", slug="alpha", name="Alpha")
    assert response.headers["location"] == "/admin/projects/alpha?done=project-created"
    page = admin.get("/admin/projects/alpha?done=project-created")
    assert "Project created." in page.text
    command = (
        "claude mcp add --transport http --scope local discord "
        "https://raven.example.com/p/alpha/mcp --header 'Authorization: Bearer ${RAVEN_KEY}'"
    )
    assert command in html.unescape(page.text)


@pytest.mark.parametrize("slug", ["Bad Slug", "a", ""])
def test_invalid_slug(admin, slug):
    response = post(admin, "/admin/projects", slug=slug, name="X")
    assert response.status_code == 400
    assert 'class="error"' in response.text


def test_unknown_notice_codes_show_nothing(admin):
    make_project(admin)
    page = admin.get("/admin/projects/alpha?done=<script>alert(1)</script>")
    assert "alert" not in page.text


def test_set_guild_and_channels(admin):
    make_project(admin)
    assert post(admin, "/admin/projects/alpha/guild", guild_id=GUILD).status_code == 303
    page = admin.get("/admin/projects/alpha")
    assert "#general" in page.text and "#news" in page.text

    response = post(
        admin,
        "/admin/projects/alpha/channels",
        **{f"ch_{GENERAL}": "write", f"ch_{NEWS}": "read", f"ch_{FOREIGN}": "write"},
    )
    assert response.status_code == 303
    conn = conn_of(admin)
    project = projects.get_project(conn, "alpha")
    rules = {r.channel_id: r.can_write for r in store.channel_rules(conn, project.id)}
    assert rules == {GENERAL: True, NEWS: False}  # the forged foreign channel was ignored

    post(admin, "/admin/projects/alpha/channels", **{f"ch_{GENERAL}": "none", f"ch_{NEWS}": "read"})
    assert [r.channel_id for r in store.channel_rules(conn, project.id)] == [NEWS]


def test_unknown_guild_is_refused(admin):
    make_project(admin)
    response = post(admin, "/admin/projects/alpha/guild", guild_id="1548285504594909999")
    assert response.status_code == 400
    assert "not a member of that server" in response.text


def test_changing_guild_clears_channels(admin):
    make_project(admin)
    post(admin, "/admin/projects/alpha/guild", guild_id=GUILD)
    post(admin, "/admin/projects/alpha/channels", **{f"ch_{GENERAL}": "write"})
    post(admin, "/admin/projects/alpha/guild", guild_id=OTHER_GUILD)
    conn = conn_of(admin)
    assert store.channel_rules(conn, projects.get_project(conn, "alpha").id) == []


def test_members(admin):
    make_project(admin)
    alice = make_person(admin, "Alice")
    assert post(admin, "/admin/projects/alpha/members", person_id=alice, rights="write").status_code == 303
    post(admin, "/admin/projects/alpha/members", person_id=alice, rights="read")
    conn = conn_of(admin)
    assert [m.can_write for m in projects.list_members(conn, "alpha")] == [False]
    post(admin, f"/admin/projects/alpha/members/{alice}/remove")
    assert projects.list_members(conn, "alpha") == []


def test_archive(admin):
    make_project(admin)
    post(admin, "/admin/projects/alpha/archive")
    alice = make_person(admin)
    response = post(admin, "/admin/projects/alpha/members", person_id=alice, rights="write")
    assert response.status_code == 400
    assert "archived" in response.text


def test_unknown_project(admin):
    assert admin.get("/admin/projects/nope").status_code == 404


# ---------------------------------------------------------------- people and keys


def test_create_person_and_key(admin):
    make_project(admin)
    alice = make_person(admin, "Alice")
    post(admin, "/admin/projects/alpha/members", person_id=alice, rights="write")

    page = post(admin, f"/admin/people/{alice}/keys", label="laptop")
    assert page.status_code == 200
    plaintext = re.search(r"raven_[A-Za-z0-9_-]{43}", page.text)[0]
    assert f"set -Ux RAVEN_KEY {plaintext}" in page.text
    assert authenticate(conn_of(admin), "alpha", f"Bearer {plaintext}").display_name == "Alice"

    detail = admin.get(f"/admin/people/{alice}")
    assert plaintext not in detail.text
    assert plaintext[-4:] in detail.text and "laptop" in detail.text


def test_invalid_person_name(admin):
    response = post(admin, "/admin/people", display_name="[Bob]")
    assert response.status_code == 400
    assert "Display name" in response.text


def test_revoke_key(admin):
    alice = make_person(admin)
    post(admin, f"/admin/people/{alice}/keys")
    key = people.list_keys(conn_of(admin), alice)[0]
    assert post(admin, f"/admin/people/{alice}/keys/{key.id}/revoke").status_code == 303
    assert not people.list_keys(conn_of(admin), alice)[0].active


def test_cannot_revoke_someone_elses_key(admin):
    alice = make_person(admin, "Alice")
    bob = make_person(admin, "Bob")
    post(admin, f"/admin/people/{alice}/keys")
    key = people.list_keys(conn_of(admin), alice)[0]
    assert post(admin, f"/admin/people/{bob}/keys/{key.id}/revoke").status_code == 404
    assert people.list_keys(conn_of(admin), alice)[0].active


def test_disable_person(admin):
    alice = make_person(admin)
    post(admin, f"/admin/people/{alice}/disable")
    assert not people.get_person(conn_of(admin), alice).active
    response = post(admin, f"/admin/people/{alice}/keys")
    assert response.status_code == 400


# ---------------------------------------------------------------- audit and invite


def test_admin_actions_are_audited(admin):
    make_project(admin)
    make_person(admin)
    actions = [e.action for e in audit.recent(conn_of(admin), limit=3)]
    assert actions[:2] == ["admin.person.create", "admin.project.create"]
    page = admin.get("/admin/audit?project=alpha")
    assert "admin.project.create" in page.text and "admin.person.create" not in page.text


def test_invite_link(admin):
    page = admin.get("/admin/invite")
    assert f"client_id={BOT}" in page.text
    assert "permissions=68608" in page.text
