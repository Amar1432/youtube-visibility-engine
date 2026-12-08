import secrets
import time
from collections import defaultdict, deque
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Any

import jwt
from anyio import CapacityLimiter
from anyio.to_thread import run_sync
from pwdlib import PasswordHash

from app.config import get_settings

_password_hash = PasswordHash.recommended()
_PASSWORD_LIMITER = CapacityLimiter(1)
_DUMMY_HASH = _password_hash.hash("dummy-password-for-timing-mitigation")


def hash_password(password: str) -> str:
    """Hash a plaintext password using Argon2."""
    return _password_hash.hash(password)


def verify_password(plain_password: str, password_hash: str | None) -> bool:
    """Verify a password against a stored hash, mitigating timing leaks."""
    if not password_hash:
        _password_hash.verify(plain_password, _DUMMY_HASH)
        return False
    return _password_hash.verify(plain_password, password_hash)


async def hash_account_password(password: str) -> str:
    return await run_sync(hash_password, password, limiter=_PASSWORD_LIMITER)


async def verify_account_password(password: str, password_hash: str | None) -> bool:
    return await run_sync(verify_password, password, password_hash, limiter=_PASSWORD_LIMITER)


def _create_token(
    user_id: int,
    username: str,
    *,
    kind: str,
    expires_delta: timedelta,
    session_version: int = 0,
) -> str:
    """Create a signed JWT token with an explicit type and expiry window."""
    settings = get_settings()
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "username": username,
        "session_version": session_version,
        "jti": secrets.token_urlsafe(24),
        "type": kind,
        "iat": now,
        "exp": now + expires_delta,
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def _decode_token(token: str, *, expected_kind: str) -> dict[str, Any]:
    """Decode and validate a signed JWT against its expected token type."""
    settings = get_settings()
    payload = jwt.decode(
        token,
        settings.jwt_secret,
        algorithms=[settings.jwt_algorithm],
        options={"require": ["sub", "exp", "iat", "type"]},
    )
    if payload.get("type") != expected_kind:
        raise jwt.InvalidTokenError("Unexpected token type")
    return payload


def create_access_token(
    user_id: int,
    username: str,
    expires_delta: timedelta | None = None,
    *,
    session_version: int = 0,
) -> str:
    """Create a signed JWT access token."""
    settings = get_settings()
    return _create_token(
        user_id,
        username,
        kind="access",
        expires_delta=expires_delta or timedelta(minutes=settings.jwt_expire_minutes),
        session_version=session_version,
    )


def create_refresh_token(
    user_id: int,
    username: str,
    expires_delta: timedelta | None = None,
    *,
    session_version: int = 0,
) -> str:
    """Create a longer-lived signed JWT refresh token for sliding session renewal."""
    settings = get_settings()
    return _create_token(
        user_id,
        username,
        kind="refresh",
        expires_delta=expires_delta or timedelta(days=settings.jwt_refresh_expire_days),
        session_version=session_version,
    )


def decode_access_token(token: str) -> dict[str, Any]:
    """Decode and validate a JWT access token."""
    return _decode_token(token, expected_kind="access")


def decode_refresh_token(token: str) -> dict[str, Any]:
    """Decode and validate a JWT refresh token."""
    return _decode_token(token, expected_kind="refresh")


def token_digest(value: str) -> str:
    return sha256(value.encode("utf-8")).hexdigest()


def generate_csrf_token() -> str:
    """Generate a cryptographically random CSRF token."""
    return secrets.token_urlsafe(32)


class LoginRateLimiter:
    """Simple in-memory sliding-window rate limiter for login attempts."""

    def __init__(self, max_attempts: int, window_seconds: int) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._attempts: dict[str, deque[float]] = defaultdict(deque)

    def check_and_record(self, key: str) -> int | None:
        """Record an attempt and return Retry-After seconds if rate-limited."""
        now = time.monotonic()
        cutoff = now - self.window_seconds
        bucket = self._attempts[key]
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

        if len(bucket) >= self.max_attempts:
            retry_after = max(1, int(bucket[0] + self.window_seconds - now) + 1)
            return retry_after

        bucket.append(now)
        return None

    def reset(self) -> None:
        """Clear recorded attempts (for testing)."""
        self._attempts.clear()
