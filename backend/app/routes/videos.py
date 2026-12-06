from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import WorkspaceRead, WorkspaceWrite
from app.db import get_db
from app.models import OAuthAccount, Video, Workspace, WorkspaceVideo
from app.schemas import StatusResponse, VideoResponse
from app.services.oauth import OAuthError, get_valid_access_token
from app.services.workspace_videos import (
    WORKSPACE_CLAIM_TIMEOUT,
    generation_resumes_at,
    select_video_rows,
)
from app.services.youtube import YouTubeAPIError, rate_video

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
        workspace = await db.get(Workspace, workspace_id)
        resumes_at = generation_resumes_at(workspace, now)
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


@router.post("/{video_id}/like", response_model=StatusResponse)
async def like_video(
    video_id: int,
    workspace_id: WorkspaceWrite,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> StatusResponse:
    """Like a YouTube video using the connected publishing OAuth account."""
    owned = (await db.execute(select_video_rows(workspace_id).where(Video.id == video_id))).first()
    if owned is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video not found")
    if workspace_id is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Likes are unavailable")
    video = owned[0]
    account = await db.scalar(select(OAuthAccount).where(OAuthAccount.workspace_id.is_(None)))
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
