"""Admin sessions: an argon2id password check and a signed, expiring session cookie.

The cookie holds no secret: {"iat", "exp", "v"} plus an HMAC-SHA256 signature with
SESSION_SECRET. "v" is derived from ADMIN_PASSWORD_HASH, so changing the password ends every
existing session. Sessions are stateless: sign-out deletes the cookie in that browser.
"""

import base64
import hashlib
import hmac
import json
from dataclasses import dataclass
from datetime import UTC, datetime

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app import clock
from app.config import Settings

SESSION_COOKIE = "testpulse_session"
CSRF_HEADER = "x-testpulse-csrf"
DISABLED = "Admin actions are disabled on this server"
INVALID = "Invalid credentials"
MAX_PASSWORD_LENGTH = 1024

_hasher = PasswordHasher()  # argon2id with the library's current recommended parameters


def admin_enabled(settings: Settings) -> bool:
    return bool((settings.ADMIN_PASSWORD_HASH or "").strip())


def verify_password(settings: Settings, password: str) -> bool:
    if not admin_enabled(settings) or len(password) > MAX_PASSWORD_LENGTH:
        return False
    try:
        return _hasher.verify(settings.ADMIN_PASSWORD_HASH.strip(), password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _sign(settings: Settings, body: str) -> str:
    key = (settings.SESSION_SECRET or "").encode()
    return _b64(hmac.new(key, body.encode("ascii"), hashlib.sha256).digest())


def _version(settings: Settings) -> str:
    return hashlib.sha256((settings.ADMIN_PASSWORD_HASH or "").encode()).hexdigest()[:16]


@dataclass(frozen=True)
class Session:
    expires_at: datetime


def create_session(settings: Settings) -> tuple[str, Session]:
    now = int(clock.utcnow().timestamp())
    expires = now + int(settings.SESSION_MAX_AGE_HOURS * 3600)
    body = _b64(json.dumps({"iat": now, "exp": expires, "v": _version(settings)}).encode())
    return f"{body}.{_sign(settings, body)}", Session(datetime.fromtimestamp(expires, UTC))


def read_session(settings: Settings, token: str | None) -> Session | None:
    """The session if the cookie is genuine, unexpired and for the current password."""
    if not token or not admin_enabled(settings) or not settings.SESSION_SECRET:
        return None
    body, _, signature = token.partition(".")
    if not body or not hmac.compare_digest(signature, _sign(settings, body)):
        return None
    try:
        payload = json.loads(_unb64(body))
        expires = int(payload["exp"])
        version = payload["v"]
    except (ValueError, KeyError, TypeError):
        return None
    if version != _version(settings) or expires <= clock.utcnow().timestamp():
        return None
    return Session(datetime.fromtimestamp(expires, UTC))
