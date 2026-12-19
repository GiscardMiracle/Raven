"""Settings, read from environment variables.

In development, keep them in a ``.env`` file (never committed) and run
``uv run --env-file .env raven ...``. In production, Docker Compose passes them in.
"""

import os
from dataclasses import dataclass


class ConfigError(RuntimeError):
    pass


def db_path() -> str:
    return os.environ.get("RAVEN_DB", "data/raven.db")


def discord_token() -> str:
    token = os.environ.get("DISCORD_TOKEN", "").strip()
    if not token:
        raise ConfigError("DISCORD_TOKEN is not set (see .env.example)")
    return token


def public_url() -> str | None:
    return os.environ.get("RAVEN_PUBLIC_URL", "").strip().rstrip("/") or None


def forwarded_allow_ips() -> str:
    """Proxies trusted to set X-Forwarded-For (the real client IP), comma-separated, or *."""
    return os.environ.get("RAVEN_FORWARDED_ALLOW_IPS", "127.0.0.1").strip()


def docs_dir() -> str:
    """Folder of the Markdown guides served on /docs/."""
    return os.environ.get("RAVEN_DOCS", "docs")


def secret_key() -> str | None:
    """Key that encrypts TOTP secrets. Without it, the admin page is disabled."""
    return os.environ.get("RAVEN_SECRET_KEY", "").strip() or None


def require_secret_key() -> str:
    key = secret_key()
    if key is None:
        raise ConfigError("RAVEN_SECRET_KEY is not set (generate one with `raven gen-secret`)")
    return key


@dataclass(frozen=True, slots=True)
class Settings:
    db_path: str
    discord_token: str
    public_url: str | None = None
    secret_key: str | None = None
    docs_dir: str = "docs"

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            db_path=db_path(),
            discord_token=discord_token(),
            public_url=public_url(),
            secret_key=secret_key(),
            docs_dir=docs_dir(),
        )
