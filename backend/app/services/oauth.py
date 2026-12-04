import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx
import jwt
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import OAuthAccount

YOUTUBE_FORCE_SSL_SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105
GOOGLE_REVOKE_URL = "https://oauth2.googleapis.com/revoke"


class OAuthError(Exception):
    """Raised when Google OAuth configuration, state, or token exchange fails."""


@dataclass(slots=True)
class OAuthTokens:
    access_token: str
    refresh_token: str | None
    expires_at: datetime | None


def _get_fernet() -> Fernet:
    key = get_settings().token_encryption_key.strip()
    if not key:
        raise OAuthError("TOKEN_ENCRYPTION_KEY is not configured")
    try:
        return Fernet(key.encode("utf-8"))
    except ValueError as exc:
        raise OAuthError("TOKEN_ENCRYPTION_KEY is invalid") from exc


def encrypt_token(plaintext: str) -> str:
    """Encrypt an OAuth token using Fernet authenticated encryption."""
    return _get_fernet().encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_token(ciphertext: str) -> str:
    """Decrypt an OAuth token."""
    try:
        return _get_fernet().decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise OAuthError("Stored OAuth token could not be decrypted") from exc


def create_oauth_state(user_id: int) -> str:
    """Create a short-lived signed OAuth state token bound to the admin user."""
    settings = get_settings()
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "type": "oauth_state",
        "nonce": secrets.token_urlsafe(16),
        "iat": now,
        "exp": now + timedelta(minutes=10),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def verify_oauth_state(state: str, expected_user_id: int) -> None:
    """Verify the signed OAuth state token."""
    settings = get_settings()
    try:
        payload = jwt.decode(
            state,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["sub", "type", "exp", "iat"]},
        )
    except jwt.PyJWTError as exc:
        raise OAuthError("Invalid or expired OAuth state") from exc

    if payload.get("type") != "oauth_state" or payload.get("sub") != str(expected_user_id):
        raise OAuthError("OAuth state does not match current admin")


def build_oauth_redirect_uri() -> str:
    settings = get_settings()
    return f"{settings.public_base_url.rstrip('/')}/api/oauth/youtube/callback"


def build_google_auth_url(state: str) -> str:
    settings = get_settings()
    if not settings.google_client_id:
        raise OAuthError("GOOGLE_CLIENT_ID is not configured")

    params = httpx.QueryParams(
        {
            "client_id": settings.google_client_id,
            "redirect_uri": build_oauth_redirect_uri(),
            "response_type": "code",
            "scope": YOUTUBE_FORCE_SSL_SCOPE,
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
        }
    )
    return f"{GOOGLE_AUTH_URL}?{params}"


async def exchange_code_for_tokens(
    code: str,
    client: httpx.AsyncClient | None = None,
) -> OAuthTokens:
    settings = get_settings()
    if not settings.google_client_id or not settings.google_client_secret:
        raise OAuthError("Google OAuth client credentials are not configured")

    data = {
        "code": code,
        "client_id": settings.google_client_id,
        "client_secret": settings.google_client_secret,
        "redirect_uri": build_oauth_redirect_uri(),
        "grant_type": "authorization_code",
    }
    try:
        if client is not None:
            resp = await client.post(GOOGLE_TOKEN_URL, data=data, timeout=15.0)
        else:
            async with httpx.AsyncClient(timeout=15.0) as owned_client:
                resp = await owned_client.post(GOOGLE_TOKEN_URL, data=data)
    except httpx.HTTPError as exc:
        raise OAuthError(f"OAuth token exchange network error: {exc}") from exc

    if resp.status_code >= 400:
        raise OAuthError(f"OAuth token exchange failed: HTTP {resp.status_code}")

    payload = resp.json()
    access_token = payload.get("access_token")
    if not access_token:
        raise OAuthError("OAuth token response missing access_token")
    expires_in = payload.get("expires_in")
    expires_at = (
        datetime.now(UTC) + timedelta(seconds=int(expires_in))
        if expires_in is not None
        else None
    )
    return OAuthTokens(
        access_token=access_token,
        refresh_token=payload.get("refresh_token"),
        expires_at=expires_at,
    )


async def refresh_access_token(
    refresh_token: str,
    client: httpx.AsyncClient | None = None,
) -> OAuthTokens:
    settings = get_settings()
    if not settings.google_client_id or not settings.google_client_secret:
        raise OAuthError("Google OAuth client credentials are not configured")

    data = {
        "refresh_token": refresh_token,
        "client_id": settings.google_client_id,
        "client_secret": settings.google_client_secret,
        "grant_type": "refresh_token",
    }
    try:
        if client is not None:
            resp = await client.post(GOOGLE_TOKEN_URL, data=data, timeout=15.0)
        else:
            async with httpx.AsyncClient(timeout=15.0) as owned_client:
                resp = await owned_client.post(GOOGLE_TOKEN_URL, data=data)
    except httpx.HTTPError as exc:
        raise OAuthError(f"OAuth token refresh network error: {exc}") from exc

    if resp.status_code >= 400:
        raise OAuthError(f"OAuth token refresh failed: HTTP {resp.status_code}")

    payload = resp.json()
    access_token = payload.get("access_token")
    if not access_token:
        raise OAuthError("OAuth refresh response missing access_token")
    expires_in = payload.get("expires_in")
    expires_at = (
        datetime.now(UTC) + timedelta(seconds=int(expires_in))
        if expires_in is not None
        else None
    )
    return OAuthTokens(
        access_token=access_token,
        refresh_token=payload.get("refresh_token"),
        expires_at=expires_at,
    )


async def fetch_authorized_channel(
    access_token: str,
    client: httpx.AsyncClient | None = None,
) -> tuple[str, str]:
    """Fetch the authenticated user's YouTube channel ID and title."""
    settings = get_settings()
    url = f"{settings.youtube_api_base_url.rstrip('/')}/channels"
    headers = {"Authorization": f"Bearer {access_token}"}
    params = {"part": "snippet", "mine": "true"}
    try:
        if client is not None:
            resp = await client.get(url, headers=headers, params=params, timeout=15.0)
        else:
            async with httpx.AsyncClient(timeout=15.0) as owned_client:
                resp = await owned_client.get(url, headers=headers, params=params)
    except httpx.HTTPError as exc:
        raise OAuthError(f"YouTube channel lookup network error: {exc}") from exc

    if resp.status_code >= 400:
        raise OAuthError(f"YouTube channel lookup failed: HTTP {resp.status_code}")

    items = resp.json().get("items") or []
    if not items:
        raise OAuthError("Connected Google account has no YouTube channel")
    item = items[0]
    channel_id = item.get("id") or ""
    title = (item.get("snippet") or {}).get("title") or channel_id
    if not channel_id:
        raise OAuthError("Connected YouTube channel missing ID")
    return channel_id, title


async def revoke_google_token(
    token: str,
    client: httpx.AsyncClient | None = None,
) -> None:
    """Best-effort token revocation with Google OAuth."""
    try:
        if client is not None:
            await client.post(GOOGLE_REVOKE_URL, params={"token": token}, timeout=10.0)
        else:
            async with httpx.AsyncClient(timeout=10.0) as owned_client:
                await owned_client.post(GOOGLE_REVOKE_URL, params={"token": token})
    except httpx.HTTPError:
        pass


async def get_valid_access_token(db: AsyncSession, account: OAuthAccount) -> str:
    """Return a valid decrypted access token, refreshing and persisting if expired."""
    now = datetime.now(UTC)
    if account.token_expires_at is None or account.token_expires_at > now + timedelta(seconds=60):
        return decrypt_token(account.encrypted_access_token)

    if not account.encrypted_refresh_token:
        raise OAuthError("YouTube authorization expired and no refresh token is stored")

    refresh_tok = decrypt_token(account.encrypted_refresh_token)
    tokens = await refresh_access_token(refresh_tok)
    account.encrypted_access_token = encrypt_token(tokens.access_token)
    if tokens.refresh_token:
        account.encrypted_refresh_token = encrypt_token(tokens.refresh_token)
    account.token_expires_at = tokens.expires_at
    await db.commit()
    return tokens.access_token
