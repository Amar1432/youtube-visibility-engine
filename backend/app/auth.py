import secrets
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_db
from app.models import User, Workspace
from app.security import decode_access_token


async def get_authenticated_user(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> User:
    """Validate the HTTP-only session cookie and return the active user."""
    settings = get_settings()
    token = request.cookies.get(settings.access_cookie_name)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )

    try:
        payload = decode_access_token(token)
        user_id = int(payload["sub"])
    except (jwt.PyJWTError, ValueError, KeyError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired session",
        ) from exc

    result = await db.execute(select(User).where(User.id == user_id, User.is_active.is_(True)))
    user = result.scalar_one_or_none()
    if user is None or user.session_version != payload.get("session_version", 0):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired session",
        )
    return user


async def get_current_user(
    user: Annotated[User, Depends(get_authenticated_user)],
) -> User:
    """Restrict legacy email enrollment to existing username accounts."""
    if user.username is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Legacy account required")
    return user


def require_csrf(request: Request) -> None:
    """Validate double-submit CSRF token for authenticated write requests."""
    settings = get_settings()
    csrf_cookie = request.cookies.get(settings.csrf_cookie_name)
    csrf_header = request.headers.get("X-CSRF-Token")
    if not csrf_cookie or not csrf_header or not secrets.compare_digest(csrf_cookie, csrf_header):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="CSRF validation failed",
        )


def require_admin_write(
    user: Annotated[User, Depends(get_current_user)],
    _: Annotated[None, Depends(require_csrf)],
) -> User:
    """Require a legacy account session and a valid CSRF token."""
    return user


async def get_workspace_scope(
    user: Annotated[User, Depends(get_authenticated_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> int | None:
    """Resolve the owner from the session. NULL is reserved for the private install."""
    workspace_id = await db.scalar(select(Workspace.id).where(Workspace.owner_user_id == user.id))
    if user.username is None and (workspace_id is None or user.email_verified_at is None):
        raise HTTPException(status_code=403, detail="Workspace unavailable")
    return workspace_id


async def require_workspace_write(
    workspace_id: Annotated[int | None, Depends(get_workspace_scope)],
    _: Annotated[None, Depends(require_csrf)],
) -> int | None:
    return workspace_id


WorkspaceRead = Annotated[int | None, Depends(get_workspace_scope)]
WorkspaceWrite = Annotated[int | None, Depends(require_workspace_write)]


def require_superadmin(
    user: Annotated[User, Depends(get_authenticated_user)],
) -> User:
    """Require an active superadmin account."""
    if not user.is_superadmin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Superadmin access required",
        )
    return user


def require_superadmin_write(
    user: Annotated[User, Depends(require_superadmin)],
    _: Annotated[None, Depends(require_csrf)],
) -> User:
    """Require an active superadmin session and a valid CSRF token."""
    return user


SuperadminRead = Annotated[User, Depends(require_superadmin)]
SuperadminWrite = Annotated[User, Depends(require_superadmin_write)]


async def legacy_owner_migrated(db: AsyncSession) -> bool:
    """Detect when the private installation has moved its data into a workspace."""
    return (
        await db.scalar(
            select(Workspace.id)
            .join(User, Workspace.owner_user_id == User.id)
            .where(User.username.is_not(None))
            .limit(1)
        )
        is not None
    )
