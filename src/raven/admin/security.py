"""Security building blocks of the admin page.

- Passwords: Argon2id, a slow hash designed to resist brute force.
- TOTP (RFC 6238): a 6-digit code computed from a shared secret and the current
  time, every 30 seconds, by both the server and the phone app.
- The TOTP secret is encrypted at rest with Fernet (AES + HMAC), using
  RAVEN_SECRET_KEY, so a leaked database does not leak second factors.
- Recovery codes: single-use, stored as SHA-256 hashes.
- CSRF tokens: derived from the session token with an HMAC, so nothing to store.
"""

import hashlib
import hmac
import secrets
import time
from collections import deque
from collections.abc import Callable, Hashable

import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from cryptography.fernet import Fernet, InvalidToken

MIN_PASSWORD_LENGTH = 12
TOTP_INTERVAL = 30
TOTP_ISSUER = "Raven"
RECOVERY_CODES = 10
_RECOVERY_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # no 0/o, 1/l/i look-alikes

_hasher = PasswordHasher()
# Verified when the username is unknown, so that a wrong username takes as long as
# a wrong password and does not reveal which usernames exist.
_DUMMY_HASH = _hasher.hash(secrets.token_hex(16))


# ---------------------------------------------------------------- passwords


def check_password_strength(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters long")


def hash_password(password: str) -> str:
    check_password_strength(password)
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerificationError, InvalidHashError):
        return False


# ---------------------------------------------------------------- secret box


class SecretBox:
    """Encrypts small secrets with the RAVEN_SECRET_KEY."""

    def __init__(self, key: str) -> None:
        try:
            self._fernet = Fernet(key.encode())
        except ValueError as exc:
            raise ValueError("RAVEN_SECRET_KEY is not a valid key (use `raven gen-secret`)") from exc

    @staticmethod
    def generate_key() -> str:
        return Fernet.generate_key().decode()

    def encrypt(self, value: str) -> str:
        return self._fernet.encrypt(value.encode()).decode()

    def decrypt(self, token: str) -> str:
        try:
            return self._fernet.decrypt(token.encode()).decode()
        except InvalidToken as exc:
            raise ValueError("Cannot decrypt: wrong RAVEN_SECRET_KEY?") from exc


# ---------------------------------------------------------------- TOTP


def new_totp_secret() -> str:
    return pyotp.random_base32()


def provisioning_uri(secret: str, username: str) -> str:
    """The otpauth:// link encoded in the QR code."""
    return pyotp.TOTP(secret, interval=TOTP_INTERVAL).provisioning_uri(
        name=username, issuer_name=TOTP_ISSUER
    )


def match_totp(secret: str, code: str, *, last_step: int, now: float | None = None) -> int | None:
    """Return the time step matched by `code`, or None.

    Accepts the previous, current and next 30-second step to tolerate clock drift,
    but never a step at or before `last_step`: a code can only be used once.
    """
    code = code.strip().replace(" ", "")
    if not (len(code) == 6 and code.isdigit()):
        return None
    totp = pyotp.TOTP(secret, interval=TOTP_INTERVAL)
    current = totp.timecode(time.time() if now is None else now)
    for step in (current - 1, current, current + 1):
        if step > last_step and hmac.compare_digest(totp.generate_otp(step), code):
            return step
    return None


# ---------------------------------------------------------------- recovery codes


def new_recovery_codes() -> list[str]:
    def one() -> str:
        raw = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(10))
        return f"{raw[:5]}-{raw[5:]}"

    return [one() for _ in range(RECOVERY_CODES)]


def hash_recovery_code(code: str) -> str:
    normalized = code.strip().lower().replace("-", "").replace(" ", "")
    return hashlib.sha256(normalized.encode()).hexdigest()


def looks_like_recovery_code(code: str) -> bool:
    normalized = code.strip().lower().replace("-", "").replace(" ", "")
    return len(normalized) == 10 and all(c in _RECOVERY_ALPHABET for c in normalized)


# ---------------------------------------------------------------- sessions and CSRF


def new_session_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def csrf_token(session_token: str) -> str:
    return hmac.new(session_token.encode(), b"raven-csrf", hashlib.sha256).hexdigest()


def check_csrf(session_token: str, submitted: str | None) -> bool:
    return submitted is not None and hmac.compare_digest(csrf_token(session_token), submitted)


# ---------------------------------------------------------------- login throttling


class LoginThrottle:
    """Block a key (IP, username) after too many failed logins in a time window."""

    def __init__(
        self,
        max_failures: int = 5,
        window: float = 15 * 60,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max = max_failures
        self._window = window
        self._clock = clock
        self._failures: dict[Hashable, deque[float]] = {}

    def _recent(self, key: Hashable) -> deque[float]:
        failures = self._failures.setdefault(key, deque())
        while failures and failures[0] <= self._clock() - self._window:
            failures.popleft()
        return failures

    def blocked(self, *keys: Hashable) -> bool:
        return any(len(self._recent(key)) >= self._max for key in keys)

    def record_failure(self, *keys: Hashable) -> None:
        for key in keys:
            self._recent(key).append(self._clock())
