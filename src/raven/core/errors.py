"""Errors raised by the core, independent of HTTP or the CLI."""


class NotFound(LookupError):
    """The requested row does not exist."""


class Conflict(ValueError):
    """The operation clashes with existing data (duplicate slug, disabled person...)."""
