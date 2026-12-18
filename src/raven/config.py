"""Settings, read from environment variables.

In development, keep them in a ``.env`` file (never committed) and run
``uv run --env-file .env raven ...``. In production, Docker Compose passes them in.
"""

import os


class ConfigError(RuntimeError):
    pass


def db_path() -> str:
    return os.environ.get("RAVEN_DB", "data/raven.db")


def discord_token() -> str:
    token = os.environ.get("DISCORD_TOKEN", "").strip()
    if not token:
        raise ConfigError("DISCORD_TOKEN is not set (see .env.example)")
    return token
