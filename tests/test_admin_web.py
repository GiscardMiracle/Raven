"""Admin pages through HTTP: login, session cookie, CSRF, throttling, headers."""

import re

import pyotp
import pytest
from starlette.testclient import TestClient

from raven.admin import accounts, security
from raven.admin.routes import COOKIE
from raven.app import create_app
from raven.config import Settings
from raven.core import audit, db

PASSWORD = "a very long password"


@pytest.fixture
def site(tmp_path):
    key = security.SecretBox.generate_key()
    path = str(tmp_path / "raven.db")
    conn = db.connect(path)
    db.migrate(conn)
    secret = security.new_totp_secret()
    _, codes = accounts.create_admin(conn, security.SecretBox(key), "giscard", PASSWORD, secret)
    conn.close()
    app = create_app(Settings(db_path=path, discord_token="fake", secret_key=key))
    # https: the session cookie is Secure, the client would not send it back over http.
    with TestClient(app, base_url="https://testserver", follow_redirects=False) as client:
        client.totp = pyotp.TOTP(secret)
        client.recovery_codes = codes
        client.db_path = path
        yield client


def login(client, password=PASSWORD, code=None, username="giscard"):
    data = {"username": username, "password": password, "code": code or client.totp.now()}
    return client.post("/admin/login", data=data)


def csrf_of(page):
    return re.search(r'name="csrf" value="([0-9a-f]+)"', page.text).group(1)


def test_dashboard_requires_login(site):
    response = site.get("/admin/")
    assert response.status_code == 303
    assert response.headers["location"] == "/admin/login"


def test_login_sets_a_strict_cookie(site):
    response = login(site)
    assert response.status_code == 303
    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f"{COOKIE}=")
    for flag in ("HttpOnly", "Secure", "SameSite=strict", "Path=/"):
        assert flag.lower() in cookie.lower()
    page = site.get("/admin/")
    assert page.status_code == 200
    assert "Dashboard" in page.text and "admin.login" in page.text


def test_wrong_credentials(site):
    for response in (login(site, password="wrong password!!"), login(site, code="000000")):
        assert response.status_code == 401
        assert "Invalid username, password or code." in response.text
        assert COOKIE not in response.headers.get("set-cookie", "")


def test_recovery_code_login(site):
    assert login(site, code=site.recovery_codes[0]).status_code == 303


def test_throttling_after_five_failures(site):
    for _ in range(5):
        login(site, code="000000")
    response = login(site)  # right credentials, but blocked
    assert response.status_code == 429
    conn = db.connect(site.db_path)
    assert audit.recent(conn, limit=1)[0].detail.startswith("throttled")


def test_logout_needs_csrf_and_ends_the_session(site):
    login(site)
    assert site.post("/admin/logout", data={"csrf": "forged"}).status_code == 403
    assert site.get("/admin/").status_code == 200
    csrf = csrf_of(site.get("/admin/"))
    assert site.post("/admin/logout", data={"csrf": csrf}).status_code == 303
    assert site.get("/admin/").status_code == 303


def test_stolen_cookie_is_useless_after_logout(site):
    login(site)
    token = site.cookies.get(COOKIE)
    site.post("/admin/logout", data={"csrf": csrf_of(site.get("/admin/"))})
    site.cookies.set(COOKIE, token, domain="testserver")
    assert site.get("/admin/").status_code == 303


def test_security_headers(site):
    response = site.get("/admin/login")
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"


def test_static_css(site):
    assert site.get("/admin/static/admin.css").status_code == 200


def test_admin_is_disabled_without_secret_key(tmp_path):
    app = create_app(Settings(db_path=str(tmp_path / "r.db"), discord_token="fake"))
    with TestClient(app, base_url="https://testserver") as client:
        assert client.get("/admin/login").status_code == 404
