"""Timestamps, in the same format as the SQL defaults: ISO 8601 UTC, to the second."""

from datetime import UTC, datetime


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
