from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_authenticated_user, require_csrf
from app.config import get_settings
from app.db import get_db
from app.models import User, Workspace, YouTubeOAuthAttempt
from app.schemas import LoginRequest, LoginResponse, StatusResponse, UserResponse
from app.security import (
    LoginRateLimiter,
    create_access_token,
    generate_csrf_token,
    token_digest,
    verify_account_password,
)

router = APIRouter(prefix="/auth", tags=["auth"])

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

    settings = get_settings()
    max_age = settings.jwt_expire_minutes * 60
    display_name = user.username or user.email or ""
    access_token = create_access_token(
        user_id=user.id, username=display_name, session_version=user.session_version
    )
    csrf_token = generate_csrf_token()

    response.set_cookie(
        key=settings.access_cookie_name,
        value=access_token,
        httponly=True,
        secure=settings.is_cookie_secure,
        samesite="lax",
        path="/",
        max_age=max_age,
    )
    response.set_cookie(
        key=settings.csrf_cookie_name,
        value=csrf_token,
        httponly=False,
        secure=settings.is_cookie_secure,
        samesite="lax",
        path="/",
        max_age=max_age,
    )
    return LoginResponse(id=user.id, username=display_name, csrf_token=csrf_token)


@router.post("/logout", response_model=StatusResponse)
async def logout(
    response: Response,
    request: Request,
    user: Annotated[User, Depends(get_authenticated_user)],
    _csrf: Annotated[None, Depends(require_csrf)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> StatusResponse:
    """Clear admin session and CSRF cookies."""
    settings = get_settings()
    await db.execute(
        delete(YouTubeOAuthAttempt).where(
            YouTubeOAuthAttempt.user_id == user.id,
            YouTubeOAuthAttempt.session_digest
            == token_digest(request.cookies[settings.access_cookie_name]),
        )
    )
    await db.commit()
    response.delete_cookie(
        key=settings.access_cookie_name,
        path="/",
        secure=settings.is_cookie_secure,
        samesite="lax",
    )
    response.delete_cookie(
        key=settings.csrf_cookie_name,
        path="/",
        secure=settings.is_cookie_secure,
        samesite="lax",
    )
    return StatusResponse(status="logged_out")


@router.get("/me", response_model=UserResponse)
async def me(
    user: Annotated[User, Depends(get_authenticated_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> UserResponse:
    """Return the currently authenticated account and setup capabilities."""
    workspace_id = await db.scalar(select(Workspace.id).where(Workspace.owner_user_id == user.id))
    return UserResponse(
        id=user.id,
        username=user.username or user.email or "",
        workspace_id=workspace_id,
        can_enroll_email=(
            workspace_id is not None and user.username is not None and user.email is None
        ),
        is_superadmin=user.is_superadmin,
    )
