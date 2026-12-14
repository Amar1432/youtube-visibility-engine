from datetime import UTC, datetime
from typing import Annotated
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import WorkspaceRead, WorkspaceWrite
from app.db import get_db
from app.jobs import reschedule_reply_checker
from app.models import Channel, OAuthAccount, Workspace, WorkspaceFollow
from app.schemas import CustomToneItem, SettingsResponse, SettingsUpdateRequest
from app.services.app_settings import get_or_create_app_settings
from app.services.comment_checks import normalize_custom_tones
from app.services.limits import get_workspace_limits
from app.services.nebius import DEFAULT_SYSTEM_PROMPT
from app.services.prompt_review import review_channel_prompt
from app.services.publishing import (
    cancel_pending_posts,
    count_daily_capacity_used,
    lock_publish_scope,
)
from app.services.workspace_telegram import clear_pending_alerts

router = APIRouter(prefix="/settings", tags=["settings"])


async def _build_settings_response(db: AsyncSession, workspace_id: int | None) -> SettingsResponse:
    app_settings = await get_or_create_app_settings(db, workspace_id)
    _, ws_limits = await get_workspace_limits(db, workspace_id)
    local_day = datetime.now(UTC).astimezone(ZoneInfo("Asia/Kolkata")).date()
    if workspace_id is None:
        gen_used = 0
        follows_count = int(
            (
                await db.scalar(
                    select(func.count()).select_from(Channel).where(Channel.is_active.is_(True))
                )
            )
            or 0
        )
    else:
        workspace = await db.get(Workspace, workspace_id)
        gen_used = (
            workspace.generation_attempts
            if workspace is not None and workspace.generation_day == local_day
            else 0
        )
        follows_count = int(
            (
                await db.scalar(
                    select(func.count())
                    .select_from(WorkspaceFollow)
                    .where(
                        WorkspaceFollow.workspace_id == workspace_id,
                        WorkspaceFollow.is_active.is_(True),
                    )
                )
            )
            or 0
        )
    account = await db.scalar(
        select(OAuthAccount).where(OAuthAccount.workspace_id == workspace_id).limit(1)
    )
    if account is None:
        return SettingsResponse(
            connected=False,
            posting_channel_id=None,
            posting_channel_name=None,
            publishing_enabled=False,
            daily_publish_limit=ws_limits.daily_publish_limit,
            daily_used_count=0,
            daily_generation_limit=ws_limits.daily_generation_limit,
            daily_generation_used=gen_used,
            follow_limit=ws_limits.follow_limit,
            active_follows_count=follows_count,
            reply_polling_enabled=app_settings.reply_polling_enabled,
            reply_check_interval_seconds=app_settings.reply_check_interval_seconds,
            publish_delay_seconds=app_settings.publish_delay_seconds,
            auto_reply_enabled=app_settings.auto_reply_enabled,
            auto_like_enabled=app_settings.auto_like_enabled,
            shorts_comments_enabled=app_settings.shorts_comments_enabled,
            automation_enabled=app_settings.automation_enabled,
            comment_language=app_settings.comment_language,
            suggested_comment_count=app_settings.suggested_comment_count,
            custom_generation_prompt=app_settings.custom_generation_prompt,
            default_generation_prompt=DEFAULT_SYSTEM_PROMPT,
            custom_tones=(
                [CustomToneItem(**t) for t in app_settings.custom_tones]
                if app_settings.custom_tones
                else None
            ),
        )

    used = await count_daily_capacity_used(db, account.posting_channel_id)
    return SettingsResponse(
        connected=True,
        posting_channel_id=account.posting_channel_id,
        posting_channel_name=account.posting_channel_name,
        publishing_enabled=account.publishing_enabled,
        daily_publish_limit=ws_limits.daily_publish_limit,
        daily_used_count=used,
        daily_generation_limit=ws_limits.daily_generation_limit,
        daily_generation_used=gen_used,
        follow_limit=ws_limits.follow_limit,
        active_follows_count=follows_count,
        reply_polling_enabled=app_settings.reply_polling_enabled,
        reply_check_interval_seconds=app_settings.reply_check_interval_seconds,
        publish_delay_seconds=app_settings.publish_delay_seconds,
        auto_reply_enabled=app_settings.auto_reply_enabled,
        auto_like_enabled=app_settings.auto_like_enabled,
        shorts_comments_enabled=app_settings.shorts_comments_enabled,
        automation_enabled=app_settings.automation_enabled,
        comment_language=app_settings.comment_language,
        suggested_comment_count=app_settings.suggested_comment_count,
        custom_generation_prompt=app_settings.custom_generation_prompt,
        default_generation_prompt=DEFAULT_SYSTEM_PROMPT,
        custom_tones=(
            [CustomToneItem(**t) for t in app_settings.custom_tones]
            if app_settings.custom_tones
            else None
        ),
    )


@router.get("", response_model=SettingsResponse)
async def get_settings_state(
    workspace_id: WorkspaceRead,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> SettingsResponse:
    """Return connected publishing channel, switch state, automation, and polling settings."""
    resp = await _build_settings_response(db, workspace_id)
    await db.commit()
    return resp


@router.patch("", response_model=SettingsResponse)
async def update_settings_state(
    payload: SettingsUpdateRequest,
    workspace_id: WorkspaceWrite,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> SettingsResponse:
    """Update publishing, generation, automation, and reply polling settings."""
    app_settings = await get_or_create_app_settings(db, workspace_id)

    if payload.publishing_enabled is not None:
        await lock_publish_scope(db, workspace_id)
        account = await db.scalar(
            select(OAuthAccount).where(OAuthAccount.workspace_id == workspace_id).limit(1)
        )
        if account is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Connect a YouTube publishing account before enabling publishing",
            )
        if account.publishing_enabled and not payload.publishing_enabled:
            await cancel_pending_posts(
                db, workspace_id, "Publishing disabled. Confirm Publish again."
            )
            account.authorization_version = uuid4()
        account.publishing_enabled = payload.publishing_enabled

    if payload.reply_polling_enabled is not None:
        app_settings.reply_polling_enabled = payload.reply_polling_enabled
    if payload.reply_check_interval_seconds is not None:
        app_settings.reply_check_interval_seconds = payload.reply_check_interval_seconds
    if payload.publish_delay_seconds is not None:
        app_settings.publish_delay_seconds = payload.publish_delay_seconds
    if payload.auto_reply_enabled is not None:
        app_settings.auto_reply_enabled = payload.auto_reply_enabled
    if payload.auto_like_enabled is not None:
        app_settings.auto_like_enabled = payload.auto_like_enabled
    if payload.shorts_comments_enabled is not None:
        app_settings.shorts_comments_enabled = payload.shorts_comments_enabled
    if payload.automation_enabled is not None:
        app_settings.automation_enabled = payload.automation_enabled
        if not payload.automation_enabled and workspace_id is not None:
            await clear_pending_alerts(db, workspace_id)
    if payload.comment_language is not None:
        app_settings.comment_language = payload.comment_language
    if payload.suggested_comment_count is not None:
        app_settings.suggested_comment_count = payload.suggested_comment_count
    if "custom_generation_prompt" in payload.model_fields_set:
        cleaned_prompt = (payload.custom_generation_prompt or "").strip()
        issues = review_channel_prompt(cleaned_prompt)
        if issues:
            raise HTTPException(status_code=422, detail=" ".join(issues))
        app_settings.custom_generation_prompt = cleaned_prompt or None
    if "custom_tones" in payload.model_fields_set:
        try:
            app_settings.custom_tones = normalize_custom_tones(payload.custom_tones)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    await db.commit()
    if workspace_id is None and (
        payload.reply_check_interval_seconds is not None
        or payload.reply_polling_enabled is not None
        or payload.automation_enabled is not None
    ):
        reschedule_reply_checker(
            app_settings.reply_check_interval_seconds,
            enabled=app_settings.reply_polling_enabled,
        )

    return await _build_settings_response(db, workspace_id)
