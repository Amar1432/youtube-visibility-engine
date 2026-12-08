"""Google OpenID sign-in; independent of YouTube publishing authorization."""

import secrets
from base64 import urlsafe_b64encode
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Annotated

import httpx
import jwt
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_authenticated_user, require_csrf, set_session_cookies
from app.config import get_settings
from app.db import get_db
from app.models import GoogleLoginAttempt, GoogleLoginIdentity, User, Workspace
from app.routes.accounts import _require_account_capacity, _require_registration_open
from app.routes.auth import login_rate_limiter
from app.security import hash_account_password, token_digest
from app.services.oauth import OAuthError, decrypt_token, encrypt_token

router = APIRouter(prefix="/auth/google", tags=["auth"])
DB = Annotated[AsyncSession, Depends(get_db)]
COOKIE = "yve_google_login"
HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


def _callback_url() -> str:
    return f"{get_settings().public_base_url.rstrip('/')}/api/auth/google/callback"


async def _start(request: Request, db: AsyncSession, user: User | None) -> RedirectResponse:
    settings = get_settings()
    retry = login_rate_limiter.check_and_record(
        request.client.host if request.client else "unknown"
    )
    if retry is not None:
        raise HTTPException(429, "Too many login attempts", headers={"Retry-After": str(retry)})
    if not settings.google_client_id or not settings.google_client_secret:
        raise HTTPException(503, "Google sign-in is unavailable")
    state, browser, verifier, nonce = (secrets.token_urlsafe(32) for _ in range(4))
    try:
        encrypted = encrypt_token(verifier)
    except OAuthError as exc:
        raise HTTPException(503, "Google sign-in is unavailable") from exc
    await db.execute(
        delete(GoogleLoginAttempt).where(GoogleLoginAttempt.expires_at < datetime.now(UTC))
    )
    db.add(
        GoogleLoginAttempt(
            state_digest=token_digest(state),
            browser_digest=token_digest(browser),
            encrypted_verifier=encrypted,
            nonce=nonce,
            user_id=user.id if user else None,
            session_digest=token_digest(request.cookies[settings.access_cookie_name])
            if user
            else None,
            expires_at=datetime.now(UTC) + timedelta(minutes=10),
        )
    )
    await db.commit()
    challenge = urlsafe_b64encode(sha256(verifier.encode()).digest()).decode().rstrip("=")
    params = httpx.QueryParams(
        {
            "client_id": settings.google_client_id,
            "redirect_uri": _callback_url(),
            "response_type": "code",
            "scope": "openid email",
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    response = RedirectResponse(
        f"https://accounts.google.com/o/oauth2/v2/auth?{params}", status_code=302, headers=HEADERS
    )
    response.set_cookie(
        COOKIE,
        browser,
        httponly=True,
        secure=settings.is_cookie_secure,
        samesite="lax",
        max_age=600,
        path="/api/auth/google",
    )
    return response


@router.get("/start")
async def login_start(request: Request, db: DB) -> RedirectResponse:
    return await _start(request, db, None)


@router.post("/link")
async def link_start(
    request: Request,
    db: DB,
    user: Annotated[User, Depends(get_authenticated_user)],
    _csrf: Annotated[None, Depends(require_csrf)],
) -> dict[str, str]:
    response = await _start(request, db, user)
    # Transfer the browser-bound cookie to the JSON response.
    from fastapi.responses import JSONResponse

    result = JSONResponse({"authorization_url": response.headers["location"]}, headers=HEADERS)
    for cookie in response.headers.getlist("set-cookie"):
        result.headers.append("set-cookie", cookie)
    return result


async def _google_identity(code: str, verifier: str, nonce: str) -> tuple[str, str]:
    settings = get_settings()
    async with httpx.AsyncClient(timeout=10) as client:
        response = await client.post(
            "https://oauth2.googleapis.com/token",
            data={
                "code": code,
                "client_id": settings.google_client_id,
                "client_secret": settings.google_client_secret,
                "redirect_uri": _callback_url(),
                "grant_type": "authorization_code",
                "code_verifier": verifier,
            },
        )
        response.raise_for_status()
        token = response.json()["id_token"]
        header = jwt.get_unverified_header(token)
        keys = await client.get("https://www.googleapis.com/oauth2/v3/certs")
        keys.raise_for_status()
        key = next((k for k in keys.json()["keys"] if k.get("kid") == header.get("kid")), None)
        if key is None:
            raise ValueError("Unknown Google signing key")
        claims = jwt.decode(
            token,
            jwt.PyJWK.from_dict(key).key,
            algorithms=["RS256"],
            audience=settings.google_client_id,
            issuer=["https://accounts.google.com", "accounts.google.com"],
            options={"require": ["sub", "exp", "iat", "iss", "aud", "nonce"]},
        )
    if claims.get("nonce") != nonce or claims.get("email_verified") is not True:
        raise ValueError("Invalid Google identity")
    subject, raw_email = claims["sub"], claims.get("email")
    if not isinstance(raw_email, str):
        raise ValueError("Invalid Google identity")
    email = raw_email.strip().lower()
    if (
        not isinstance(subject, str)
        or not subject
        or len(subject) > 255
        or not email
        or len(email) > 254
    ):
        raise ValueError("Invalid Google identity")
    return subject, email


def _result(path: str, outcome: str) -> RedirectResponse:
    response = RedirectResponse(f"{path}?google_signin={outcome}", status_code=302, headers=HEADERS)
    response.delete_cookie(
        COOKIE,
        path="/api/auth/google",
        secure=get_settings().is_cookie_secure,
        httponly=True,
        samesite="lax",
    )
    return response


@router.get("/callback")
async def callback(
    request: Request, db: DB, state: str = "", code: str = "", error: str = ""
) -> RedirectResponse:
    browser = request.cookies.get(COOKIE, "")
    if not state or not browser or len(state) > 128 or len(browser) > 128:
        return _result("/", "invalid")
    attempt = await db.scalar(
        select(GoogleLoginAttempt)
        .where(
            GoogleLoginAttempt.state_digest == token_digest(state),
            GoogleLoginAttempt.browser_digest == token_digest(browser),
            GoogleLoginAttempt.expires_at > datetime.now(UTC),
            GoogleLoginAttempt.encrypted_verifier.is_not(None),
        )
        .with_for_update()
    )
    if attempt is None:
        return _result("/", "invalid")
    encrypted_verifier = attempt.encrypted_verifier
    attempt.encrypted_verifier = None
    await db.commit()
    path = "/settings" if attempt.user_id else "/"
    if error or not code or len(code) > 4096:
        return _result(path, "cancelled")
    if attempt.user_id:
        try:
            user = await get_authenticated_user(request, db)
        except HTTPException:
            return _result(path, "session_expired")
        current_token = request.cookies.get(get_settings().access_cookie_name, "")
        if user.id != attempt.user_id or not secrets.compare_digest(
            token_digest(current_token), attempt.session_digest or ""
        ):
            return _result(path, "session_expired")
    try:
        subject, email = await _google_identity(
            code, decrypt_token(encrypted_verifier or ""), attempt.nonce
        )
    except (
        httpx.HTTPError,
        jwt.PyJWTError,
        ValueError,
        KeyError,
        StopIteration,
        OAuthError,
        TypeError,
    ):
        return _result(path, "failed")
    try:
        if attempt.user_id:
            # Recheck the active session after the provider call.
            db.expire_all()
            user = await get_authenticated_user(request, db)
            fence = await db.scalar(
                select(GoogleLoginAttempt)
                .where(
                    GoogleLoginAttempt.state_digest == token_digest(state),
                    GoogleLoginAttempt.expires_at > datetime.now(UTC),
                )
                .with_for_update()
            )
            if fence is None:
                return _result(path, "session_expired")
            identity = await db.get(GoogleLoginIdentity, subject)
            existing = await db.scalar(
                select(GoogleLoginIdentity).where(GoogleLoginIdentity.user_id == user.id)
            )
            if (identity and identity.user_id != user.id) or (
                existing and existing.subject != subject
            ):
                return _result(path, "already_linked")
            if not identity:
                db.add(GoogleLoginIdentity(subject=subject, user_id=user.id))
            await db.commit()
            return _result(path, "linked")
        identity = await db.get(GoogleLoginIdentity, subject)
        if identity:
            user = await db.get(User, identity.user_id)
            if user is None or not user.is_active:
                return _result(path, "failed")
        else:
            if await db.scalar(select(User.id).where(User.email == email)):
                return _result(path, "link_required")
            await _require_registration_open(db)
            await _require_account_capacity(db, lock=True)
            user = User(
                email=email,
                email_verified_at=datetime.now(UTC),
                password_hash=await hash_account_password(secrets.token_urlsafe(48)),
            )
            db.add(user)
            await db.flush()
            db.add_all(
                [
                    Workspace(owner_user_id=user.id),
                    GoogleLoginIdentity(subject=subject, user_id=user.id),
                ]
            )
            await db.commit()
        response = _result("/", "success")
        set_session_cookies(response, user)
        return response
    except (IntegrityError, HTTPException):
        await db.rollback()
        return _result(path, "unavailable")
