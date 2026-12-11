from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import WorkspaceRead
from app.db import get_db
from app.models import Video, Workspace, WorkspaceVideo
from app.schemas import VideoResponse
from app.services.limits import get_workspace_limits
from app.services.workspace_videos import (
    WORKSPACE_CLAIM_TIMEOUT,
    generation_resumes_at,
    select_video_rows,
)

router = APIRouter(prefix="/videos", tags=["videos"])


@router.get("", response_model=list[VideoResponse])
async def list_videos(
    workspace_id: WorkspaceRead,
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[VideoResponse]:
    """List detected videos newest first."""
    state_model = Video if workspace_id is None else WorkspaceVideo
    videos = await db.execute(
        select_video_rows(workspace_id)
        .order_by(state_model.detected_at.desc(), Video.id.desc())
        .limit(limit)
        .offset(offset)
    )
    now = datetime.now(UTC)
    resumes_at = None
    if workspace_id is not None:
        _, ws_limits = await get_workspace_limits(db, workspace_id)
        workspace = await db.get(Workspace, workspace_id)
        if workspace is not None:
            resumes_at = generation_resumes_at(
                workspace, now, daily_limit=ws_limits.daily_generation_limit
            )
    responses = []
    for v, work, label in videos:
        limited = (
            resumes_at is not None
            and (
                work.processing_state == "eligible"
                or (
                    work.processing_state == "generating"
                    and work.claimed_at is not None
                    and work.claimed_at <= now - WORKSPACE_CLAIM_TIMEOUT
                )
            )
            and (work.next_retry_at is None or work.next_retry_at < resumes_at)
        )
        responses.append(
            VideoResponse(
                id=v.id,
                youtube_video_id=v.youtube_video_id,
                channel_id=v.channel_id,
                youtube_channel_id=v.channel.youtube_channel_id,
                channel_name=label,
                video_url=f"https://www.youtube.com/watch?v={v.youtube_video_id}",
                title=v.title,
                description=v.description,
                channel_title=v.channel_title,
                published_at=v.published_at,
                view_count=v.view_count,
                is_short=v.is_short,
                detected_at=work.detected_at,
                ready_at=work.ready_at,
                processing_state="generation_limited" if limited else work.processing_state,
                status_reason="Daily draft generation limit reached"
                if limited
                else work.status_reason,
                retry_count=work.retry_count,
                next_retry_at=resumes_at if limited else work.next_retry_at,
                last_error=work.last_error,
            )
        )
    return responses
