from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user, require_admin_write
from app.config import get_settings
from app.db import get_db
from app.models import User
from app.schemas import LoginRequest, LoginResponse, StatusResponse, UserResponse
from app.security import (
    LoginRateLimiter,
    create_access_token,
    generate_csrf_token,
    verify_password,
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

    username = payload.username.strip()
    result = await db.execute(select(User).where(User.username == username))
    user = result.scalar_one_or_none()

    password_valid = verify_password(
        payload.password,
        user.password_hash if user is not None else None,
    )
    if user is None or not user.is_active or not password_valid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials",
        )

    settings = get_settings()
    max_age = settings.jwt_expire_minutes * 60
    access_token = create_access_token(user_id=user.id, username=user.username)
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
    return LoginResponse(id=user.id, username=user.username, csrf_token=csrf_token)


@router.post("/logout", response_model=StatusResponse)
async def logout(
    response: Response,
    _: Annotated[User, Depends(require_admin_write)],
) -> StatusResponse:
    """Clear admin session and CSRF cookies."""
    settings = get_settings()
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
async def me(user: Annotated[User, Depends(get_current_user)]) -> UserResponse:
    """Return the currently authenticated admin."""
    return UserResponse(id=user.id, username=user.username)
