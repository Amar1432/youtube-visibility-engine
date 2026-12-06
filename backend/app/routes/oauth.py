import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import WorkspaceRead, WorkspaceWrite, get_authenticated_user, get_workspace_scope
from app.config import get_settings
from app.db import get_db
from app.models import Comment, OAuthAccount, User, YouTubeOAuthAttempt
from app.schemas import StatusResponse
from app.security import decode_access_token, token_digest
from app.services.oauth import (
    OAuthError,
    build_google_auth_url,
    decrypt_token,
    encrypt_token,
    exchange_code_for_tokens,
    fetch_authorized_channel,
    revoke_google_token,
)

router = APIRouter(prefix="/oauth/youtube", tags=["oauth"])
_NO_CACHE = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


def _session_token(request: Request) -> str:
    return request.cookies[get_settings().access_cookie_name]


async def _lock_owner(db: AsyncSession, user_id: int) -> User:
    return (
        await db.execute(
            select(User)
            .where(User.id == user_id)
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()


async def _start(request: Request, db: AsyncSession, user_id: int, workspace_id: int | None) -> str:
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    try:
        auth_url = build_google_auth_url(state, verifier)
        encrypted_verifier = encrypt_token(verifier)
    except OAuthError as exc:
        raise HTTPException(status_code=503, detail="Google connection is unavailable") from exc

    await _lock_owner(db, user_id)
    values = {
        "workspace_id": workspace_id,
        "state_digest": token_digest(state),
        "session_digest": token_digest(_session_token(request)),
        "encrypted_verifier": encrypted_verifier,
        "expires_at": datetime.now(UTC) + timedelta(minutes=10),
    }
    await db.execute(
        insert(YouTubeOAuthAttempt)
        .values(user_id=user_id, **values)
        .on_conflict_do_update(index_elements=[YouTubeOAuthAttempt.user_id], set_=values)
    )
    await db.commit()
    return auth_url


@router.post("/start")
async def oauth_start(
    request: Request,
    response: Response,
    user: Annotated[User, Depends(get_authenticated_user)],
    workspace_id: WorkspaceWrite,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, str]:
    response.headers.update(_NO_CACHE)
    return {"authorization_url": await _start(request, db, user.id, workspace_id)}


@router.get("/start")
async def legacy_oauth_start(
    request: Request,
    user: Annotated[User, Depends(get_authenticated_user)],
    workspace_id: WorkspaceRead,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> RedirectResponse:
    if workspace_id is not None:
        raise HTTPException(status_code=405, detail="Start the connection from Settings")
    url = await _start(request, db, user.id, workspace_id)
    return RedirectResponse(url, status_code=302, headers=_NO_CACHE)


def _settings_result(result: str) -> RedirectResponse:
    return RedirectResponse(f"/settings?oauth={result}", status_code=302, headers=_NO_CACHE)


async def _lock_attempt(
    db: AsyncSession, user_id: int, workspace_id: int | None, state_digest: str, session_digest: str
) -> YouTubeOAuthAttempt | None:
    return await db.scalar(
        select(YouTubeOAuthAttempt)
        .where(
            YouTubeOAuthAttempt.user_id == user_id,
            YouTubeOAuthAttempt.workspace_id == workspace_id,
            YouTubeOAuthAttempt.state_digest == state_digest,
            YouTubeOAuthAttempt.session_digest == session_digest,
            YouTubeOAuthAttempt.expires_at > datetime.now(UTC),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )


async def _cancel_scheduled(db: AsyncSession, workspace_id: int | None, reason: str) -> None:
    await db.execute(
        update(Comment)
        .where(
            Comment.workspace_id == workspace_id,
            Comment.state == "scheduled",
            Comment.in_flight_at.is_(None),
        )
        .values(
            state="approved",
            due_at=None,
            confirmed_text=None,
            posting_channel_id=None,
            posting_identity=None,
            last_error=reason,
        )
    )


@router.get("/callback")
async def oauth_callback(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    try:
        user = await get_authenticated_user(request, db)
        workspace_id = await get_workspace_scope(user, db)
    except HTTPException:
        return _settings_result("sign_in")
    if not state or len(state) != 43:
        return _settings_result("invalid")
    session_token = _session_token(request)
    session_digest, state_digest = token_digest(session_token), token_digest(state)
    user_id = user.id
    attempt = await _lock_attempt(db, user_id, workspace_id, state_digest, session_digest)
    if attempt is None or attempt.encrypted_verifier is None:
        return _settings_result("invalid")

    # Consume before contacting Google. The row remains as a fence against replacement or logout.
    encrypted_verifier = attempt.encrypted_verifier
    attempt.encrypted_verifier = None
    await db.commit()
    if error:
        return _settings_result("cancelled" if error == "access_denied" else "failed")
    if not code or len(code) > 4096:
        return _settings_result("invalid")

    try:
        tokens = await exchange_code_for_tokens(code, verifier=decrypt_token(encrypted_verifier))
        channel_id, channel_name = await fetch_authorized_channel(tokens.access_token)
        enc_access = encrypt_token(tokens.access_token)
        enc_refresh = encrypt_token(tokens.refresh_token) if tokens.refresh_token else None
    except OAuthError:
        return _settings_result("failed")

    owner = await _lock_owner(db, user_id)
    try:
        claims = decode_access_token(session_token)
    except jwt.PyJWTError:
        return _settings_result("invalid")
    if not owner.is_active or owner.session_version != claims.get("session_version", 0):
        return _settings_result("invalid")
    if await _lock_attempt(db, user_id, workspace_id, state_digest, session_digest) is None:
        return _settings_result("invalid")

    await db.execute(
        select(
            func.pg_advisory_xact_lock(
                func.hashtext("youtube posting channel"), func.hashtext(channel_id)
            )
        )
    )
    claimed_elsewhere = await db.scalar(
        select(OAuthAccount.id)
        .where(
            OAuthAccount.posting_channel_id == channel_id,
            OAuthAccount.workspace_id.is_distinct_from(workspace_id),
        )
        .limit(1)
    )
    if claimed_elsewhere is not None:
        return _settings_result("already_linked")

    account_query = select(OAuthAccount).where(OAuthAccount.workspace_id == workspace_id).limit(1)
    account = await db.scalar(account_query)
    changed = account is not None and account.posting_channel_id != channel_id
    reset_confirmation = workspace_id is not None or changed
    if (
        workspace_id is not None
        and enc_refresh is None
        and (account is None or changed or account.encrypted_refresh_token is None)
    ):
        return _settings_result("offline_required")
    if reset_confirmation:
        await _cancel_scheduled(
            db, workspace_id, "YouTube authorization changed. Confirm Publish again."
        )

    if account is None:
        account = OAuthAccount(workspace_id=workspace_id, publishing_enabled=False)
        db.add(account)
    else:
        account = await db.scalar(
            account_query.with_for_update().execution_options(populate_existing=True)
        )
    if reset_confirmation:
        account.publishing_enabled = False
    if changed or enc_refresh is not None:
        account.encrypted_refresh_token = enc_refresh
    account.posting_channel_id = channel_id
    account.posting_channel_name = channel_name
    account.encrypted_access_token = enc_access
    account.token_expires_at = tokens.expires_at
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        diag = getattr(exc.orig, "diag", None)
        if getattr(diag, "constraint_name", None) != "uq_oauth_accounts_workspace_posting_channel":
            raise
        return _settings_result("already_linked")
    return _settings_result("connected")


@router.delete("", response_model=StatusResponse)
async def disconnect_oauth(
    user: Annotated[User, Depends(get_authenticated_user)],
    workspace_id: WorkspaceWrite,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> StatusResponse:
    """Disconnect the owner's credentials and revoke the grant where possible."""
    await _lock_owner(db, user.id)
    await db.execute(delete(YouTubeOAuthAttempt).where(YouTubeOAuthAttempt.user_id == user.id))
    await _cancel_scheduled(db, workspace_id, "YouTube publishing account disconnected")
    account = await db.scalar(
        select(OAuthAccount)
        .where(OAuthAccount.workspace_id == workspace_id)
        .limit(1)
        .with_for_update()
    )
    revoked = True
    if account is not None:
        try:
            token = decrypt_token(account.encrypted_refresh_token or account.encrypted_access_token)
            revoked = await revoke_google_token(token)
        except OAuthError:
            revoked = False
        await db.delete(account)

    await db.commit()
    return StatusResponse(status="disconnected" if revoked else "disconnected_revoke_failed")
