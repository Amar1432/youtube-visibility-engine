from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import WorkspaceRead, WorkspaceWrite
from app.config import get_settings
from app.db import get_db
from app.jobs import reschedule_reply_checker
from app.models import OAuthAccount
from app.schemas import SettingsResponse, SettingsUpdateRequest
from app.services.app_settings import get_or_create_app_settings
from app.services.nebius import DEFAULT_SYSTEM_PROMPT
from app.services.publishing import (
    cancel_pending_posts,
    count_daily_capacity_used,
    lock_publish_scope,
)

router = APIRouter(prefix="/settings", tags=["settings"])


async def _build_settings_response(db: AsyncSession, workspace_id: int | None) -> SettingsResponse:
    settings = get_settings()
    app_settings = await get_or_create_app_settings(db, workspace_id)
    account = await db.scalar(
        select(OAuthAccount).where(OAuthAccount.workspace_id == workspace_id).limit(1)
    )
    if account is None:
        return SettingsResponse(
            connected=False,
            posting_channel_id=None,
            posting_channel_name=None,
            publishing_enabled=False,
            daily_publish_limit=settings.daily_publish_limit,
            daily_used_count=0,
            reply_polling_enabled=app_settings.reply_polling_enabled,
            reply_check_interval_seconds=app_settings.reply_check_interval_seconds,
            publish_delay_seconds=app_settings.publish_delay_seconds,
            auto_reply_enabled=app_settings.auto_reply_enabled,
            auto_like_enabled=app_settings.auto_like_enabled,
            comment_language=app_settings.comment_language,
            custom_generation_prompt=app_settings.custom_generation_prompt,
            default_generation_prompt=DEFAULT_SYSTEM_PROMPT,
        )

    used = await count_daily_capacity_used(db, account.posting_channel_id)
    return SettingsResponse(
        connected=True,
        posting_channel_id=account.posting_channel_id,
        posting_channel_name=account.posting_channel_name,
        publishing_enabled=account.publishing_enabled,
        daily_publish_limit=settings.daily_publish_limit,
        daily_used_count=used,
        reply_polling_enabled=app_settings.reply_polling_enabled,
        reply_check_interval_seconds=app_settings.reply_check_interval_seconds,
        publish_delay_seconds=app_settings.publish_delay_seconds,
        auto_reply_enabled=app_settings.auto_reply_enabled,
        auto_like_enabled=app_settings.auto_like_enabled,
        comment_language=app_settings.comment_language,
        custom_generation_prompt=app_settings.custom_generation_prompt,
        default_generation_prompt=DEFAULT_SYSTEM_PROMPT,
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
    """Update publishing switch, automation toggles, or polling/delay intervals."""
    if workspace_id is not None and (payload.auto_reply_enabled or payload.auto_like_enabled):
        raise HTTPException(status_code=409, detail="This setting is unavailable")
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
    if payload.comment_language is not None:
        app_settings.comment_language = payload.comment_language
    if "custom_generation_prompt" in payload.model_fields_set:
        cleaned_prompt = (payload.custom_generation_prompt or "").strip()
        app_settings.custom_generation_prompt = cleaned_prompt or None

    await db.commit()
    if workspace_id is None and (
        payload.reply_check_interval_seconds is not None
        or payload.reply_polling_enabled is not None
    ):
        reschedule_reply_checker(
            app_settings.reply_check_interval_seconds,
            enabled=app_settings.reply_polling_enabled,
        )

    return await _build_settings_response(db, workspace_id)
