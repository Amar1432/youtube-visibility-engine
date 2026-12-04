from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.auth import get_current_user, require_admin_write
from app.db import get_db
from app.models import OAuthAccount, User, Video
from app.schemas import StatusResponse, VideoResponse
from app.services.oauth import OAuthError, get_valid_access_token
from app.services.youtube import YouTubeAPIError, rate_video

router = APIRouter(prefix="/videos", tags=["videos"])


@router.get("", response_model=list[VideoResponse])
async def list_videos(
    _: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[VideoResponse]:
    """List detected videos newest first."""
    result = await db.execute(
        select(Video)
        .options(selectinload(Video.channel))
        .order_by(Video.detected_at.desc(), Video.id.desc())
        .limit(limit)
        .offset(offset)
    )
    videos = result.scalars().all()
    return [
        VideoResponse(
            id=v.id,
            youtube_video_id=v.youtube_video_id,
            channel_id=v.channel_id,
            youtube_channel_id=v.channel.youtube_channel_id,
            channel_name=v.channel.display_name,
            video_url=f"https://www.youtube.com/watch?v={v.youtube_video_id}",
            title=v.title,
            description=v.description,
            channel_title=v.channel_title,
            published_at=v.published_at,
            view_count=v.view_count,
            detected_at=v.detected_at,
            ready_at=v.ready_at,
            processing_state=v.processing_state,
            status_reason=v.status_reason,
            retry_count=v.retry_count,
            next_retry_at=v.next_retry_at,
            last_error=v.last_error,
        )
        for v in videos
    ]


@router.post("/{video_id}/like", response_model=StatusResponse)
async def like_video(
    video_id: int,
    _: Annotated[User, Depends(require_admin_write)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> StatusResponse:
    """Like a YouTube video using the connected publishing OAuth account."""
    video = (await db.execute(select(Video).where(Video.id == video_id))).scalar_one_or_none()
    if video is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video not found")

    account = (await db.execute(select(OAuthAccount).limit(1))).scalar_one_or_none()
    if account is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Connect a YouTube publishing account in Settings first",
        )

    try:
        access_token = await get_valid_access_token(db, account)
        await rate_video(access_token, video.youtube_video_id, rating="like")
    except (OAuthError, YouTubeAPIError) as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    return StatusResponse(status="liked")
