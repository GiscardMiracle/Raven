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


@dataclass(frozen=True, slots=True)
class Settings:
    db_path: str
    discord_token: str
    public_url: str | None = None

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(db_path=db_path(), discord_token=discord_token(), public_url=public_url())
