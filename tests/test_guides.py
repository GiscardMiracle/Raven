"""Public guides on /docs/."""

import html
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from raven.admin.security import SecretBox
from raven.app import create_app
from raven.config import Settings
from raven.guides import GUIDES, render_markdown, rewrite_link, slugify

REPO_DOCS = Path(__file__).parents[1] / "docs"


def client(docs_dir, **settings) -> TestClient:
    app = create_app(Settings(db_path=":memory:", discord_token="fake", docs_dir=str(docs_dir), **settings))
    return TestClient(app, base_url="https://raven.example.com", follow_redirects=False)


@pytest.fixture
def site():
    with client(REPO_DOCS, public_url="https://raven.test") as c:
        yield c


def test_every_guide_of_the_repository_is_served(site):
    index = site.get("/docs/")
    assert index.status_code == 200
    for guide in GUIDES:
        assert f'href="/docs/{guide.name}"' in index.text
        page = site.get(f"/docs/{guide.name}")
        assert page.status_code == 200
        assert "<table>" in page.text or "<pre>" in page.text


def test_root_and_bare_docs_redirect(site):
    assert site.get("/").headers["location"] == "/docs/"
    assert site.get("/docs").headers["location"].endswith("/docs/")


def test_examples_use_this_instance_url(site):
    page = html.unescape(site.get("/docs/using-raven").text)
    assert "https://raven.test/p/my-app/mcp" in page
    assert "raven.example.com" not in page
    # The self-hosting guide stays generic: it explains how to pick your own domain.
    assert "raven.example.com" in site.get("/docs/self-hosting").text


def test_links_between_guides_stay_on_the_site(site):
    page = site.get("/docs/self-hosting").text
    assert 'href="/docs/managing-projects"' in page
    assert 'href="#other-reverse-proxies"' in page and 'id="other-reverse-proxies"' in page
    assert 'href="https://github.com/GiscardMiracle/Raven/blob/main/deploy/Caddyfile.example"' in page


def test_security_headers(site):
    response = site.get("/docs/using-raven")
    assert "default-src 'none'" in response.headers["content-security-policy"]
    assert response.headers["x-content-type-options"] == "nosniff"


def test_unknown_guide(site):
    assert site.get("/docs/nope").status_code == 404
    assert site.get("/docs/../README").status_code == 404


def test_admin_link_only_when_admin_is_enabled(tmp_path):
    with client(REPO_DOCS) as c:
        assert 'href="/admin/"' not in c.get("/docs/").text
    with client(REPO_DOCS, secret_key=SecretBox.generate_key()) as c:
        assert 'href="/admin/"' in c.get("/docs/").text


def test_missing_docs_folder_does_not_break_the_app(tmp_path):
    with client(tmp_path / "missing") as c:
        assert c.get("/healthz").text == "ok"
        assert "No guide" in c.get("/docs/").text
        assert c.get("/docs/using-raven").status_code == 404


def test_raw_html_is_escaped(tmp_path):
    (tmp_path / "using-raven.md").write_text("# Hi\n\n<script>alert(1)</script>\n\n[x](javascript:alert(1))")
    with client(tmp_path) as c:
        page = c.get("/docs/using-raven").text
    assert "<script>alert" not in page
    assert "href=\"javascript:" not in page


@pytest.mark.parametrize(
    ("href", "expected"),
    [
        ("using-raven.md", "/docs/using-raven"),
        ("self-hosting.md#network", "/docs/self-hosting#network"),
        ("#network", "#network"),
        ("https://example.com/a.md", "https://example.com/a.md"),
        ("../LICENSE", "https://github.com/GiscardMiracle/Raven/blob/main/LICENSE"),
        ("other.md", "https://github.com/GiscardMiracle/Raven/blob/main/docs/other.md"),
    ],
)
def test_rewrite_link(href, expected):
    assert rewrite_link(href) == expected


def test_slugify_matches_github():
    assert slugify("6. Configure the reverse proxy") == "6-configure-the-reverse-proxy"
    assert slugify("What's new") == "whats-new"


def test_render_markdown_tables_and_code():
    out = render_markdown("| a | b |\n|---|---|\n| 1 | 2 |\n\n```sh\nls\n```\n")
    assert "<table>" in out and '<code class="language-sh">ls' in out
