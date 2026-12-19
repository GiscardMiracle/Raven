"""Public guides on /docs/, rendered from the Markdown files of the repository's docs/ folder.

The same files are read on GitHub and on the site, so there is a single source to keep
up to date. Raw HTML in the Markdown is escaped, never rendered.
"""

import logging
import posixpath
import re
from dataclasses import dataclass
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markdown_it import MarkdownIt
from markdown_it.token import Token
from markupsafe import Markup
from starlette.requests import Request
from starlette.responses import HTMLResponse, PlainTextResponse, Response
from starlette.routing import Mount, Route, Router
from starlette.staticfiles import StaticFiles

from raven.admin.base import SecurityHeaders

log = logging.getLogger(__name__)

HERE = Path(__file__).parent
REPOSITORY = "https://github.com/GiscardMiracle/Raven"
EXAMPLE_URL = "https://raven.example.com"


@dataclass(frozen=True, slots=True)
class Guide:
    name: str
    title: str
    summary: str
    personalized: bool  # examples use this instance's URL instead of raven.example.com


GUIDES = (
    Guide("using-raven", "Using Raven", "For team members: connect Claude Code and use it.", True),
    Guide(
        "managing-projects",
        "Managing projects",
        "For the admin: projects, channels, people and keys.",
        True,
    ),
    Guide("self-hosting", "Self-hosting", "Deploy your own Raven instance.", False),
)
_BY_NAME = {g.name: g for g in GUIDES}


def slugify(text: str) -> str:
    """Heading anchor, as GitHub makes them: "6. Configure the proxy" -> "6-configure-the-proxy"."""
    text = re.sub(r"[^\w\- ]", "", text.strip().lower())
    return text.replace(" ", "-")


def rewrite_link(href: str) -> str:
    """Links between guides stay on the site, other repository files point to GitHub."""
    if re.match(r"[a-z][a-z0-9+.-]*:", href, re.I) or href.startswith(("#", "/")):
        return href
    path, _, anchor = href.partition("#")
    suffix = f"#{anchor}" if anchor else ""
    if "/" not in path and path.endswith(".md") and path[:-3] in _BY_NAME:
        return f"/docs/{path[:-3]}{suffix}"
    return f"{REPOSITORY}/blob/main/{posixpath.normpath(posixpath.join('docs', path))}{suffix}"


def _add_anchors_and_links(tokens: list[Token]) -> None:
    for i, token in enumerate(tokens):
        if token.type == "heading_open" and i + 1 < len(tokens):
            token.attrSet("id", slugify(tokens[i + 1].content))
        for child in token.children or ():
            if child.type == "link_open":
                href = rewrite_link(str(child.attrGet("href") or ""))
                child.attrSet("href", href)
                if href.startswith("http"):
                    child.attrSet("rel", "noopener noreferrer")


def render_markdown(source: str) -> str:
    md = MarkdownIt("commonmark", {"html": False}).enable("table")
    tokens = md.parse(source)
    _add_anchors_and_links(tokens)
    return md.renderer.render(tokens, md.options, {})


def _title_and_body(html: str, fallback: str) -> tuple[str, str]:
    """Split the first <h1> out, so the page template places it."""
    match = re.match(r"\s*<h1[^>]*>(.*?)</h1>\s*", html, re.S)
    if not match:
        return fallback, html
    return re.sub(r"<[^>]+>", "", match[1]), html[match.end() :]


class GuideSite:
    def __init__(self, docs_dir: str | Path, *, public_url: str | None, admin_enabled: bool):
        self.public_url = public_url
        self.admin_enabled = admin_enabled
        self.env = Environment(
            loader=FileSystemLoader(HERE / "templates"), autoescape=select_autoescape()
        )
        self.pages: dict[str, tuple[Guide, str, str]] = {}
        for guide in GUIDES:
            path = Path(docs_dir) / f"{guide.name}.md"
            try:
                source = path.read_text(encoding="utf-8")
            except OSError:
                log.warning("Guide not found, /docs/%s is disabled: %s", guide.name, path)
                continue
            if guide.personalized and public_url:
                source = source.replace(EXAMPLE_URL, public_url)
                source = source.replace("https://<your-domain>", public_url)
            title, body = _title_and_body(render_markdown(source), guide.title)
            self.pages[guide.name] = (guide, title, body)

    def _render(self, template: str, **context) -> HTMLResponse:
        html = self.env.get_template(template).render(
            admin_enabled=self.admin_enabled, public_url=self.public_url, **context
        )
        return HTMLResponse(html)

    async def index(self, request: Request) -> Response:
        guides = [g for g in GUIDES if g.name in self.pages]
        return self._render("index.html", guides=guides)

    async def guide(self, request: Request) -> Response:
        page = self.pages.get(request.path_params["name"])
        if page is None:
            return PlainTextResponse("Not Found", status_code=404)
        guide, title, body = page
        return self._render("guide.html", guide=guide, title=title, body=Markup(body))

    def routes(self) -> list:
        return [
            Mount(
                "/docs",
                app=SecurityHeaders(
                    Router(
                        routes=[
                            Route("/", self.index),
                            Mount("/static", StaticFiles(directory=HERE / "static")),
                            Route("/{name:str}", self.guide),
                        ]
                    )
                ),
            ),
        ]
