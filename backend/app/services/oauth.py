from base64 import urlsafe_b64encode
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256

import httpx
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select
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


def build_oauth_redirect_uri() -> str:
    settings = get_settings()
    return f"{settings.public_base_url.rstrip('/')}/api/oauth/youtube/callback"


def build_google_auth_url(state: str, verifier: str) -> str:
    settings = get_settings()
    if not settings.google_client_id or not settings.google_client_secret:
        raise OAuthError("Google OAuth client credentials are not configured")

    challenge = urlsafe_b64encode(sha256(verifier.encode("ascii")).digest()).decode("ascii")
    params = httpx.QueryParams(
        {
            "client_id": settings.google_client_id,
            "redirect_uri": build_oauth_redirect_uri(),
            "response_type": "code",
            "scope": YOUTUBE_FORCE_SSL_SCOPE,
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
            "code_challenge": challenge.rstrip("="),
            "code_challenge_method": "S256",
        }
    )
    return f"{GOOGLE_AUTH_URL}?{params}"


async def exchange_code_for_tokens(
    code: str,
    client: httpx.AsyncClient | None = None,
    *,
    verifier: str,
) -> OAuthTokens:
    settings = get_settings()
    if not settings.google_client_id or not settings.google_client_secret:
        raise OAuthError("Google OAuth client credentials are not configured")

    data = {
        "code": code,
        "code_verifier": verifier,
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

    return _parse_tokens(resp)


def _parse_tokens(resp: httpx.Response) -> OAuthTokens:
    try:
        payload = resp.json()
        access_token = payload["access_token"]
        refresh_token = payload.get("refresh_token")
        expires_in = payload.get("expires_in")
        scope = payload.get("scope")
        if not isinstance(access_token, str) or not access_token:
            raise ValueError("Invalid access token")
        if refresh_token is not None and not isinstance(refresh_token, str):
            raise ValueError("Invalid refresh token")
        if scope is not None:
            if not isinstance(scope, str) or YOUTUBE_FORCE_SSL_SCOPE not in scope.split():
                raise OAuthError("Required YouTube permission was declined")
        expires_at = (
            datetime.now(UTC) + timedelta(seconds=int(expires_in))
            if expires_in is not None
            else None
        )
    except (ValueError, KeyError, TypeError, OverflowError) as exc:
        raise OAuthError("Invalid Google token response") from exc
    return OAuthTokens(access_token, refresh_token or None, expires_at)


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

    return _parse_tokens(resp)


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

    try:
        items = resp.json()["items"]
        if not isinstance(items, list) or len(items) != 1:
            raise OAuthError("Google must authorize exactly one YouTube channel")
        item = items[0]
        channel_id = item["id"]
        title = (item.get("snippet") or {}).get("title") or channel_id
        if not isinstance(channel_id, str) or not 0 < len(channel_id) <= 64:
            raise ValueError("Invalid channel ID")
        if not isinstance(title, str) or not 0 < len(title) <= 255:
            raise ValueError("Invalid channel title")
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise OAuthError("Invalid YouTube channel response") from exc
    return channel_id, title


async def revoke_google_token(
    token: str,
    client: httpx.AsyncClient | None = None,
) -> bool:
    """Revoke the supplied credential without putting it in a URL."""
    try:
        if client is not None:
            response = await client.post(GOOGLE_REVOKE_URL, data={"token": token}, timeout=10.0)
        else:
            async with httpx.AsyncClient(timeout=10.0) as owned_client:
                response = await owned_client.post(GOOGLE_REVOKE_URL, data={"token": token})
    except httpx.HTTPError:
        return False
    return response.is_success


async def get_valid_access_token(
    db: AsyncSession,
    account: OAuthAccount,
    *,
    workspace_id: int | None = None,
    commit: bool = True,
) -> str:
    """Refresh only the current credentials for the expected workspace and identity."""
    channel_id = account.posting_channel_id
    account = await db.scalar(
        select(OAuthAccount)
        .where(OAuthAccount.id == account.id, OAuthAccount.workspace_id == workspace_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if account is None or account.posting_channel_id != channel_id:
        raise OAuthError("YouTube authorization changed. Reconnect in Settings.")

    now = datetime.now(UTC)
    if account.token_expires_at is None or account.token_expires_at > now + timedelta(seconds=60):
        token = decrypt_token(account.encrypted_access_token)
        # Release the credential row before the caller makes a provider request.
        if commit:
            await db.commit()
        return token

    if not account.encrypted_refresh_token:
        raise OAuthError("YouTube authorization expired and no refresh token is stored")

    refresh_tok = decrypt_token(account.encrypted_refresh_token)
    tokens = await refresh_access_token(refresh_tok)
    account.encrypted_access_token = encrypt_token(tokens.access_token)
    if tokens.refresh_token:
        account.encrypted_refresh_token = encrypt_token(tokens.refresh_token)
    account.token_expires_at = tokens.expires_at
    if commit:
        await db.commit()
    return tokens.access_token
