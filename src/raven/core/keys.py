"""API keys: generation, hashing and format checks.

A key looks like ``raven_`` followed by 43 URL-safe characters (32 random bytes).
The prefix makes leaked keys easy to spot for secret scanners.

Only the SHA-256 hash is stored. A slow hash (like Argon2 for passwords) is not
needed here: a 256-bit random key cannot be guessed, so a fast hash is enough,
and it lets us find the key in the database directly by its hash.
"""

import hashlib
import re
import secrets
from dataclasses import dataclass

KEY_PREFIX = "raven_"
_RANDOM_BYTES = 32
_KEY_FORMAT = re.compile(r"^raven_[A-Za-z0-9_-]{43}$")


@dataclass(frozen=True, slots=True)
class NewKey:
    plaintext: str  # shown once to the admin, never stored
    hash: str
    hint: str  # last 4 characters, to recognize the key in a list


def generate() -> NewKey:
    plaintext = KEY_PREFIX + secrets.token_urlsafe(_RANDOM_BYTES)
    return NewKey(plaintext=plaintext, hash=hash_key(plaintext), hint=plaintext[-4:])


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode("ascii")).hexdigest()


def looks_like_key(value: str) -> bool:
    """Cheap format check, to reject garbage before touching the database."""
    return bool(_KEY_FORMAT.match(value))
