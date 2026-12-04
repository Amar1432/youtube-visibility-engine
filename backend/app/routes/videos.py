from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.auth import get_current_user
from app.db import get_db
from app.models import User, Video
from app.schemas import VideoResponse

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
