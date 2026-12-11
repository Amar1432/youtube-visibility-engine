"""Superadmin endpoints for platform limits, per-workspace overrides, and user management."""

import secrets
import string
from datetime import UTC, datetime
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Response, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import SuperadminRead, SuperadminWrite
from app.db import get_db
from app.models import (
    AppSettings,
    Channel,
    Comment,
    OAuthAccount,
    TelegramBinding,
    User,
    Workspace,
    WorkspaceFollow,
)
from app.routes.accounts import issue_account_link, require_mail_settings
from app.routes.analytics import get_kolkata_period_bounds
from app.schemas import (
    AdminPasswordResetRequest,
    AdminPasswordResetResponse,
    AdminPlatformLimitsResponse,
    AdminPlatformLimitsUpdate,
    AdminUserCreatedResponse,
    AdminUserCreateRequest,
    AdminUserItem,
    AdminUserUpdateRequest,
    AdminWorkspaceLimitsUpdate,
    StatusResponse,
)
from app.security import hash_account_password
from app.services.account_closure import close_account
from app.services.app_settings import get_or_create_app_settings
from app.services.limits import (
    count_active_accounts,
    get_effective_platform_limits,
    get_or_create_platform_limits,
    resolve_platform_limits,
    resolve_workspace_limits,
    transcript_enabled_for_workspace,
)
from app.services.publishing import (
    RESERVATION_STATES,
    count_daily_capacity_used,
    counted_comment_at,
)
from app.services.subscriptions import monitored_channel
from app.services.workspace_telegram import clear_pending_alerts
from app.services.workspace_videos import global_generation_used_today

router = APIRouter(prefix="/admin", tags=["admin"])
Session = Annotated[AsyncSession, Depends(get_db)]
_KOLKATA = ZoneInfo("Asia/Kolkata")
_PASSWORD_ALPHABET = string.ascii_letters + string.digits + "!@#$%^&*-_"


def _generate_temporary_password() -> str:
    return "".join(secrets.choice(_PASSWORD_ALPHABET) for _ in range(16))


async def _build_platform_limits_response(db: AsyncSession) -> AdminPlatformLimitsResponse:
    now = datetime.now(UTC)
    platform = await get_effective_platform_limits(db)
    active_accounts = await count_active_accounts(db)
    monitored_channels = int(
        (
            await db.scalar(
                select(func.count()).select_from(Channel).where(monitored_channel())
            )
        )
        or 0
    )
    global_gen = await global_generation_used_today(db, now)
    global_pub = await count_daily_capacity_used(db, None, now_utc=now)
    return AdminPlatformLimitsResponse(
        transcript_enabled=platform.transcript_enabled,
        registration_enabled=platform.registration_enabled,
        max_active_accounts=platform.max_active_accounts,
        max_monitored_channels=platform.max_monitored_channels,
        workspace_follow_limit=platform.workspace_follow_limit,
        workspace_daily_generation_limit=platform.workspace_daily_generation_limit,
        global_daily_generation_limit=platform.global_daily_generation_limit,
        daily_publish_limit=platform.daily_publish_limit,
        global_daily_publish_limit=platform.global_daily_publish_limit,
        active_accounts_count=active_accounts,
        monitored_channels_count=monitored_channels,
        global_generation_used_today=global_gen,
        global_publish_used_today=global_pub,
    )


async def _load_admin_users(
    db: AsyncSession, *, user_id: int | None = None
) -> list[AdminUserItem]:
    platform = await get_effective_platform_limits(db)
    now = datetime.now(UTC)
    local_day = now.astimezone(_KOLKATA).date()
    start_utc, end_utc = get_kolkata_period_bounds("day", now)
    counted_at = counted_comment_at()

    stmt = (
        select(User, Workspace)
        .outerjoin(Workspace, Workspace.owner_user_id == User.id)
        .order_by(User.is_superadmin.desc(), User.id.asc())
    )
    if user_id is not None:
        stmt = stmt.where(User.id == user_id)
    rows = (await db.execute(stmt)).all()
    if not rows:
        return []

    ws_ids = [ws.id for _, ws in rows if ws is not None]
    follow_counts: dict[int, int] = {}
    publish_counts: dict[int, int] = {}
    oauth_ws: set[int] = set()
    telegram_ws: set[int] = set()
    automation_map: dict[int, bool] = {}

    if ws_ids:
        follow_counts = {
            ws_id: int(cnt)
            for ws_id, cnt in (
                await db.execute(
                    select(WorkspaceFollow.workspace_id, func.count())
                    .where(
                        WorkspaceFollow.workspace_id.in_(ws_ids),
                        WorkspaceFollow.is_active.is_(True),
                    )
                    .group_by(WorkspaceFollow.workspace_id)
                )
            ).all()
        }
        publish_counts = {
            ws_id: int(cnt)
            for ws_id, cnt in (
                await db.execute(
                    select(Comment.workspace_id, func.count())
                    .where(
                        Comment.workspace_id.in_(ws_ids),
                        Comment.state.in_(RESERVATION_STATES),
                        counted_at >= start_utc,
                        counted_at < end_utc,
                    )
                    .group_by(Comment.workspace_id)
                )
            ).all()
            if ws_id is not None
        }
        oauth_ws = {
            ws_id
            for ws_id in (
                await db.scalars(
                    select(OAuthAccount.workspace_id).where(OAuthAccount.workspace_id.in_(ws_ids))
                )
            ).all()
            if ws_id is not None
        }
        telegram_ws = set(
            (
                await db.scalars(
                    select(TelegramBinding.workspace_id).where(
                        TelegramBinding.workspace_id.in_(ws_ids),
                        TelegramBinding.chat_confirmed_at.is_not(None),
                    )
                )
            ).all()
        )
        automation_map = {
            ws_id: bool(enabled)
            for ws_id, enabled in (
                await db.execute(
                    select(AppSettings.workspace_id, AppSettings.automation_enabled).where(
                        AppSettings.workspace_id.in_(ws_ids)
                    )
                )
            ).all()
            if ws_id is not None
        }

    items: list[AdminUserItem] = []
    for user, ws in rows:
        ws_limits = resolve_workspace_limits(ws, platform)
        gen_today = (
            ws.generation_attempts
            if ws is not None and ws.generation_day == local_day
            else 0
        )
        ws_id = ws.id if ws is not None else None
        items.append(
            AdminUserItem(
                id=user.id,
                email=user.email,
                username=user.username,
                is_active=user.is_active,
                is_superadmin=user.is_superadmin,
                email_verified_at=user.email_verified_at,
                closed_at=user.closed_at,
                created_at=user.created_at,
                workspace_id=ws_id,
                active_follows_count=follow_counts.get(ws_id, 0) if ws_id is not None else 0,
                transcript_enabled_override=ws.transcript_enabled if ws is not None else None,
                effective_transcript_enabled=transcript_enabled_for_workspace(ws, platform),
                follow_limit_override=ws.follow_limit if ws is not None else None,
                effective_follow_limit=ws_limits.follow_limit,
                generation_used_today=gen_today,
                daily_generation_limit_override=(
                    ws.daily_generation_limit if ws is not None else None
                ),
                effective_daily_generation_limit=ws_limits.daily_generation_limit,
                publish_used_today=publish_counts.get(ws_id, 0) if ws_id is not None else 0,
                daily_publish_limit_override=ws.daily_publish_limit if ws is not None else None,
                effective_daily_publish_limit=ws_limits.daily_publish_limit,
                oauth_connected=ws_id in oauth_ws if ws_id is not None else False,
                telegram_connected=ws_id in telegram_ws if ws_id is not None else False,
                automation_enabled=automation_map.get(ws_id, True) if ws_id is not None else True,
            )
        )
    return items


async def _get_admin_user_item(db: AsyncSession, user_id: int) -> AdminUserItem:
    items = await _load_admin_users(db, user_id=user_id)
    if not items:
        raise HTTPException(status_code=404, detail="User not found")
    return items[0]


@router.get("/limits", response_model=AdminPlatformLimitsResponse)
async def get_admin_limits(_: SuperadminRead, db: Session) -> AdminPlatformLimitsResponse:
    """Return resolved global default limits and service-wide usage totals."""
    return await _build_platform_limits_response(db)


@router.patch("/limits", response_model=AdminPlatformLimitsResponse)
async def update_admin_limits(
    payload: AdminPlatformLimitsUpdate,
    _: SuperadminWrite,
    db: Session,
) -> AdminPlatformLimitsResponse:
    """Update global default limits or reset individual fields to env defaults."""
    row = await get_or_create_platform_limits(db, lock=True)
    for field in payload.model_fields_set:
        setattr(row, field, getattr(payload, field))
    await db.commit()
    resolve_platform_limits(row)
    return await _build_platform_limits_response(db)


@router.get("/users", response_model=list[AdminUserItem])
async def list_admin_users(_: SuperadminRead, db: Session) -> list[AdminUserItem]:
    """List accounts and non-sensitive workspace usage summaries."""
    return await _load_admin_users(db)


@router.post(
    "/users", response_model=AdminUserCreatedResponse, status_code=status.HTTP_201_CREATED
)
async def create_admin_user(
    payload: AdminUserCreateRequest,
    response: Response,
    _: SuperadminWrite,
    db: Session,
) -> AdminUserCreatedResponse:
    """Create a pre-verified email account and personal workspace."""
    platform = await get_effective_platform_limits(db)
    if await count_active_accounts(db, lock=True) >= platform.max_active_accounts:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Active account limit reached. Increase max_active_accounts first.",
        )

    existing = await db.scalar(select(User.id).where(User.email == payload.email))
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        )

    generated_password = _generate_temporary_password() if payload.generate_password else None
    raw_password = generated_password or payload.password or ""
    now = datetime.now(UTC)
    user = User(
        email=payload.email,
        email_verified_at=now,
        password_hash=await hash_account_password(raw_password),
        is_active=True,
        is_superadmin=False,
    )
    try:
        db.add(user)
        await db.flush()
        db.add(Workspace(owner_user_id=user.id))
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        ) from exc

    response.headers["Cache-Control"] = "no-store"
    item = await _get_admin_user_item(db, user.id)
    return AdminUserCreatedResponse(user=item, generated_password=generated_password)


@router.patch("/users/{user_id}", response_model=AdminUserItem)
async def update_admin_user(
    user_id: int,
    payload: AdminUserUpdateRequest,
    _: SuperadminWrite,
    db: Session,
) -> AdminUserItem:
    """Update a user's email or active/suspended status."""
    user = await db.scalar(select(User).where(User.id == user_id).with_for_update())
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    if user.closed_at is not None:
        raise HTTPException(status_code=409, detail="Closed accounts cannot be modified")

    if "email" in payload.model_fields_set:
        if not payload.email:
            raise HTTPException(status_code=422, detail="Email address cannot be empty")
        conflict = await db.scalar(
            select(User.id).where(User.email == payload.email, User.id != user.id)
        )
        if conflict is not None:
            raise HTTPException(status_code=409, detail="Email address is already in use")
        user.email = payload.email
        if user.email_verified_at is None:
            user.email_verified_at = datetime.now(UTC)

    if payload.is_active is not None:
        if user.is_superadmin and not payload.is_active:
            raise HTTPException(status_code=409, detail="Superadmin account cannot be suspended")
        if user.is_active != payload.is_active:
            user.is_active = payload.is_active
            if not payload.is_active:
                user.session_version += 1

    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail="Email address is already in use") from exc
    return await _get_admin_user_item(db, user.id)


@router.post("/users/{user_id}/password", response_model=AdminPasswordResetResponse)
async def reset_admin_user_password(
    user_id: int,
    payload: AdminPasswordResetRequest,
    response: Response,
    background: BackgroundTasks,
    _: SuperadminWrite,
    db: Session,
) -> AdminPasswordResetResponse:
    """Reset or generate a user's password and invalidate active sessions."""
    user = await db.scalar(select(User).where(User.id == user_id).with_for_update())
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    if user.closed_at is not None:
        raise HTTPException(status_code=409, detail="Closed accounts cannot be modified")

    if payload.send_reset_email:
        if not user.email or user.email_verified_at is None:
            raise HTTPException(
                status_code=409,
                detail="Account does not have a verified email address for reset links",
            )
        mail_settings = require_mail_settings()
        await issue_account_link(
            db, mail_settings, background, purpose="reset", email=user.email, user_id=user.id
        )
        return AdminPasswordResetResponse(status="reset_link_sent")

    generated_password = _generate_temporary_password() if payload.generate_password else None
    raw_password = generated_password or payload.password or ""
    user.password_hash = await hash_account_password(raw_password)
    user.session_version += 1
    await db.commit()
    response.headers["Cache-Control"] = "no-store"
    return AdminPasswordResetResponse(
        status="password_reset", generated_password=generated_password
    )


@router.delete("/users/{user_id}", response_model=StatusResponse)
async def delete_admin_user(
    user_id: int,
    _: SuperadminWrite,
    db: Session,
) -> StatusResponse:
    """Close and clean up a user account and its workspace integrations."""
    user = await db.scalar(select(User).where(User.id == user_id).with_for_update())
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    if user.is_superadmin:
        raise HTTPException(status_code=409, detail="Superadmin account cannot be closed")
    if user.closed_at is not None:
        raise HTTPException(status_code=409, detail="Account is already closed")

    await close_account(db, user.id)
    return StatusResponse(status="closed")


@router.patch("/workspaces/{workspace_id}/limits", response_model=AdminUserItem)
async def update_workspace_limits(
    workspace_id: int,
    payload: AdminWorkspaceLimitsUpdate,
    _: SuperadminWrite,
    db: Session,
) -> AdminUserItem:
    """Set or clear per-workspace limit overrides."""
    workspace = await db.scalar(
        select(Workspace).where(Workspace.id == workspace_id).with_for_update()
    )
    if workspace is None:
        raise HTTPException(status_code=404, detail="Workspace not found")
    if workspace.closed_at is not None:
        raise HTTPException(status_code=409, detail="Closed workspace cannot be modified")

    for field in payload.model_fields_set:
        if field == "automation_enabled":
            continue
        setattr(workspace, field, getattr(payload, field))
    if payload.automation_enabled is not None:
        app_settings = await get_or_create_app_settings(db, workspace_id)
        app_settings.automation_enabled = payload.automation_enabled
        if not payload.automation_enabled:
            await clear_pending_alerts(db, workspace_id)
    await db.commit()
    return await _get_admin_user_item(db, workspace.owner_user_id)


@router.post("/workspaces/{workspace_id}/reset-generation-limit", response_model=AdminUserItem)
async def reset_workspace_generation_limit(
    workspace_id: int,
    _: SuperadminWrite,
    db: Session,
) -> AdminUserItem:
    """Reset today's draft-generation attempt counter for a workspace."""
    workspace = await db.scalar(
        select(Workspace).where(Workspace.id == workspace_id).with_for_update()
    )
    if workspace is None:
        raise HTTPException(status_code=404, detail="Workspace not found")
    if workspace.closed_at is not None:
        raise HTTPException(status_code=409, detail="Closed workspace cannot be modified")

    workspace.generation_attempts = 0
    workspace.last_generation_claim_at = None
    await db.commit()
    return await _get_admin_user_item(db, workspace.owner_user_id)
