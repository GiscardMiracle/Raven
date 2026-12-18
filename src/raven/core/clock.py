"""Timestamps, in the same format as the SQL defaults: ISO 8601 UTC, to the second.

That format sorts in time order as plain text, so SQL can compare timestamps directly.
"""

from datetime import UTC, datetime, timedelta


def now(offset_seconds: float = 0) -> str:
    """The current time, optionally shifted by `offset_seconds` (negative for the past)."""
    moment = datetime.now(UTC) + timedelta(seconds=offset_seconds)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")
