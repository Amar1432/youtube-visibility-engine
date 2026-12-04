from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user, require_admin_write
from app.config import get_settings
from app.db import get_db
from app.models import OAuthAccount, User
from app.schemas import SettingsResponse, SettingsUpdateRequest
from app.services.publishing import count_daily_capacity_used

router = APIRouter(prefix="/settings", tags=["settings"])


async def _build_settings_response(db: AsyncSession) -> SettingsResponse:
    settings = get_settings()
    account = (await db.execute(select(OAuthAccount).limit(1))).scalar_one_or_none()
    if account is None:
        return SettingsResponse(
            connected=False,
            posting_channel_id=None,
            posting_channel_name=None,
            publishing_enabled=False,
            daily_publish_limit=settings.daily_publish_limit,
            daily_used_count=0,
        )

    used = await count_daily_capacity_used(db, account.posting_channel_id)
    return SettingsResponse(
        connected=True,
        posting_channel_id=account.posting_channel_id,
        posting_channel_name=account.posting_channel_name,
        publishing_enabled=account.publishing_enabled,
        daily_publish_limit=settings.daily_publish_limit,
        daily_used_count=used,
    )


@router.get("", response_model=SettingsResponse)
async def get_settings_state(
    _: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> SettingsResponse:
    """Return connected publishing channel, switch state, and daily capacity usage."""
    return await _build_settings_response(db)


@router.patch("", response_model=SettingsResponse)
async def update_settings_state(
    payload: SettingsUpdateRequest,
    _: Annotated[User, Depends(require_admin_write)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> SettingsResponse:
    """Enable or disable YouTube publishing for the connected account."""
    account = (await db.execute(select(OAuthAccount).limit(1))).scalar_one_or_none()
    if account is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Connect a YouTube publishing account before enabling publishing",
        )

    account.publishing_enabled = payload.publishing_enabled
    await db.commit()
    return await _build_settings_response(db)
