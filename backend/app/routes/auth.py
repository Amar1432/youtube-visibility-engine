from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import (
    clear_session_cookies,
    get_authenticated_user,
    require_csrf,
    resolve_active_user_from_token,
    set_session_cookies,
)
from app.config import get_settings
from app.db import get_db
from app.models import GoogleLoginAttempt, User, Workspace, YouTubeOAuthAttempt
from app.schemas import LoginRequest, LoginResponse, StatusResponse, UserResponse
from app.security import (
    LoginRateLimiter,
    token_digest,
    verify_account_password,
)

router = APIRouter(prefix="/auth", tags=["auth"])
_NO_CACHE = {"Cache-Control": "no-store"}

_settings = get_settings()
login_rate_limiter = LoginRateLimiter(
    max_attempts=_settings.login_rate_limit_max_attempts,
    window_seconds=_settings.login_rate_limit_window_seconds,
)


@router.post("/login", response_model=LoginResponse)
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> LoginResponse:
    """Authenticate the admin and set session + CSRF cookies."""
    client_ip = request.client.host if request.client else "unknown"
    retry_after = login_rate_limiter.check_and_record(client_ip)
    if retry_after is not None:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many login attempts. Try again later.",
            headers={"Retry-After": str(retry_after)},
        )

    identity = (
        User.email == payload.email
        if payload.email is not None
        else User.username == (payload.username or "").strip()
    )
    result = await db.execute(select(User).where(identity))
    user = result.scalar_one_or_none()

    password_valid = await verify_account_password(
        payload.password,
        user.password_hash if user is not None else None,
    )
    if (
        user is None
        or not user.is_active
        or not password_valid
        or ((payload.email is not None or user.username is None) and user.email_verified_at is None)
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials",
        )

    response.headers.update(_NO_CACHE)
    display_name, csrf_token, expires_in = set_session_cookies(response, user)
    return LoginResponse(
        id=user.id,
        username=display_name,
        csrf_token=csrf_token,
        expires_in=expires_in,
    )


@router.post("/refresh", response_model=LoginResponse)
async def refresh_session_tokens(
    request: Request,
    response: Response,
    _csrf: Annotated[None, Depends(require_csrf)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> LoginResponse | JSONResponse:
    """Renew the short-lived access JWT and roll the refresh window when valid."""
    settings = get_settings()
    refresh_token = request.cookies.get(settings.refresh_cookie_name)
    if not refresh_token:
        err = JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content={"detail": "Not authenticated"},
            headers=_NO_CACHE,
        )
        clear_session_cookies(err)
        return err

    try:
        user, _ = await resolve_active_user_from_token(refresh_token, db, kind="refresh")
    except HTTPException as exc:
        err = JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.detail},
            headers=_NO_CACHE,
        )
        clear_session_cookies(err)
        return err

    response.headers.update(_NO_CACHE)
    display_name, csrf_token, expires_in = set_session_cookies(response, user)
    return LoginResponse(
        id=user.id,
        username=display_name,
        csrf_token=csrf_token,
        expires_in=expires_in,
    )


async def _get_logout_user(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> User:
    """Allow logging out using either the access cookie or a still-valid refresh cookie."""
    settings = get_settings()
    access_token = request.cookies.get(settings.access_cookie_name)
    if access_token:
        try:
            user, _ = await resolve_active_user_from_token(access_token, db, kind="access")
            return user
        except HTTPException:
            pass
    refresh_token = request.cookies.get(settings.refresh_cookie_name)
    if refresh_token:
        user, _ = await resolve_active_user_from_token(refresh_token, db, kind="refresh")
        return user
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")


@router.post("/logout", response_model=StatusResponse)
async def logout(
    response: Response,
    request: Request,
    user: Annotated[User, Depends(_get_logout_user)],
    _csrf: Annotated[None, Depends(require_csrf)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> StatusResponse:
    """Clear admin session, refresh, and CSRF cookies."""
    settings = get_settings()
    access_token = request.cookies.get(settings.access_cookie_name)
    if access_token:
        await db.execute(
            delete(GoogleLoginAttempt).where(
                GoogleLoginAttempt.user_id == user.id,
                GoogleLoginAttempt.session_digest == token_digest(access_token),
            )
        )
        await db.execute(
            delete(YouTubeOAuthAttempt).where(
                YouTubeOAuthAttempt.user_id == user.id,
                YouTubeOAuthAttempt.session_digest == token_digest(access_token),
            )
        )
        await db.commit()
    response.headers.update(_NO_CACHE)
    clear_session_cookies(response)
    return StatusResponse(status="logged_out")


@router.get("/me", response_model=UserResponse)
async def me(
    request: Request,
    response: Response,
    user: Annotated[User, Depends(get_authenticated_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> UserResponse:
    """Return the currently authenticated account and setup capabilities."""
    workspace_id = await db.scalar(select(Workspace.id).where(Workspace.owner_user_id == user.id))
    exp = getattr(request.state, "access_token_exp", None)
    if exp is not None:
        expires_in = max(0, int(exp - datetime.now(UTC).timestamp()))
        response.headers["X-Session-Expires-In"] = str(expires_in)
    response.headers.update(_NO_CACHE)
    return UserResponse(
        id=user.id,
        username=user.username or user.email or "",
        workspace_id=workspace_id,
        can_enroll_email=(
            workspace_id is not None and user.username is not None and user.email is None
        ),
        is_superadmin=user.is_superadmin,
    )
