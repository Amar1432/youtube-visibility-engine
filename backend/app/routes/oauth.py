import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import RedirectResponse
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import WorkspaceRead, WorkspaceWrite, get_authenticated_user
from app.config import get_settings
from app.db import get_db
from app.models import Comment, OAuthAccount, User
from app.schemas import StatusResponse
from app.services.oauth import (
    OAuthError,
    build_google_auth_url,
    create_oauth_state,
    decrypt_token,
    encrypt_token,
    exchange_code_for_tokens,
    fetch_authorized_channel,
    revoke_google_token,
    verify_oauth_state,
)

router = APIRouter(prefix="/oauth/youtube", tags=["oauth"])

_OAUTH_STATE_COOKIE = "yve_oauth_state"


@router.get("/start")
async def oauth_start(
    user: Annotated[User, Depends(get_authenticated_user)],
    workspace_id: WorkspaceRead,
) -> RedirectResponse:
    """Start Google OAuth flow with youtube.force-ssl scope and state cookie."""
    if workspace_id is not None:
        raise HTTPException(status_code=409, detail="Workspace publishing is unavailable")
    try:
        state = create_oauth_state(user.id)
        auth_url = build_google_auth_url(state)
    except OAuthError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    settings = get_settings()
    response = RedirectResponse(url=auth_url, status_code=status.HTTP_302_FOUND)
    response.set_cookie(
        key=_OAUTH_STATE_COOKIE,
        value=state,
        httponly=True,
        secure=settings.is_cookie_secure,
        samesite="lax",
        path="/",
        max_age=600,
    )
    return response


@router.get("/callback")
async def oauth_callback(
    request: Request,
    user: Annotated[User, Depends(get_authenticated_user)],
    workspace_id: WorkspaceRead,
    db: Annotated[AsyncSession, Depends(get_db)],
    code: Annotated[str | None, Query()] = None,
    state: Annotated[str | None, Query()] = None,
    error: Annotated[str | None, Query()] = None,
) -> RedirectResponse:
    """Validate OAuth state, exchange code, and store encrypted publishing credentials."""
    if workspace_id is not None:
        raise HTTPException(status_code=409, detail="Workspace publishing is unavailable")
    if error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Google OAuth error: {error}",
        )
    if not code or not state:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing OAuth code or state",
        )

    cookie_state = request.cookies.get(_OAUTH_STATE_COOKIE)
    if not cookie_state or not secrets.compare_digest(cookie_state, state):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="OAuth state cookie mismatch",
        )

    try:
        verify_oauth_state(state, user.id)
        tokens = await exchange_code_for_tokens(code)
        channel_id, channel_name = await fetch_authorized_channel(tokens.access_token)
        enc_access = encrypt_token(tokens.access_token)
        enc_refresh = encrypt_token(tokens.refresh_token) if tokens.refresh_token else None
    except OAuthError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    existing = (
        await db.execute(
            select(OAuthAccount).where(OAuthAccount.workspace_id == workspace_id).limit(1)
        )
    ).scalar_one_or_none()
    if existing is None:
        account = OAuthAccount(
            posting_channel_id=channel_id,
            posting_channel_name=channel_name,
            encrypted_access_token=enc_access,
            encrypted_refresh_token=enc_refresh,
            token_expires_at=tokens.expires_at,
            publishing_enabled=False,
        )
        db.add(account)
    else:
        identity_changed = existing.posting_channel_id != channel_id
        existing.posting_channel_id = channel_id
        existing.posting_channel_name = channel_name
        existing.encrypted_access_token = enc_access
        if enc_refresh is not None:
            existing.encrypted_refresh_token = enc_refresh
        existing.token_expires_at = tokens.expires_at
        if identity_changed:
            existing.publishing_enabled = False
            await db.execute(
                update(Comment)
                .where(Comment.workspace_id == workspace_id, Comment.state == "scheduled")
                .values(
                    state="approved",
                    due_at=None,
                    confirmed_text=None,
                    posting_channel_id=None,
                    posting_identity=None,
                    last_error="Posting identity changed; fresh confirmation required",
                )
            )

    await db.commit()

    settings = get_settings()
    response = RedirectResponse(url="/settings?oauth=connected", status_code=status.HTTP_302_FOUND)
    response.delete_cookie(
        key=_OAUTH_STATE_COOKIE,
        path="/",
        secure=settings.is_cookie_secure,
        samesite="lax",
    )
    return response


@router.delete("", response_model=StatusResponse)
async def disconnect_oauth(
    workspace_id: WorkspaceWrite,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> StatusResponse:
    """Revoke token, clear stored credentials, and cancel any scheduled posts."""
    account = (
        await db.execute(
            select(OAuthAccount).where(OAuthAccount.workspace_id == workspace_id).limit(1)
        )
    ).scalar_one_or_none()

    if account is not None:
        token_to_revoke: str | None = None
        try:
            if account.encrypted_refresh_token:
                token_to_revoke = decrypt_token(account.encrypted_refresh_token)
            else:
                token_to_revoke = decrypt_token(account.encrypted_access_token)
        except OAuthError:
            token_to_revoke = None

        if token_to_revoke:
            await revoke_google_token(token_to_revoke)

        await db.delete(account)

    await db.execute(
        update(Comment)
        .where(Comment.workspace_id == workspace_id, Comment.state == "scheduled")
        .values(
            state="approved",
            due_at=None,
            confirmed_text=None,
            posting_channel_id=None,
            posting_identity=None,
            last_error="YouTube publishing account disconnected",
        )
    )
    await db.commit()
    return StatusResponse(status="disconnected")
