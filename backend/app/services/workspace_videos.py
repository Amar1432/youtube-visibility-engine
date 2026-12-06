from datetime import datetime

from sqlalchemy import and_, literal, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import Channel, Video, WorkspaceFollow, WorkspaceVideo


def legacy_video():
    return (Video.processing_state != "received") & ~Video.processing_state.startswith("shared:")


def eligible_follow(video: Video):
    return (
        (WorkspaceFollow.channel_id == video.channel_id)
        & WorkspaceFollow.is_active.is_(True)
        & (WorkspaceFollow.monitoring_started_at <= video.detected_at)
        & (WorkspaceFollow.monitoring_started_at <= video.published_at)
    )


async def enqueue_workspace_videos(db: AsyncSession, video: Video) -> None:
    await db.execute(
        insert(WorkspaceVideo)
        .from_select(
            ["workspace_id", "video_id", "channel_id", "detected_at", "processing_state"],
            select(
                WorkspaceFollow.workspace_id,
                literal(video.id),
                literal(video.channel_id),
                literal(video.detected_at),
                literal("eligible"),
            ).where(eligible_follow(video)),
        )
        .on_conflict_do_nothing(
            index_elements=[WorkspaceVideo.workspace_id, WorkspaceVideo.video_id]
        )
    )


async def claim_workspace_video(db: AsyncSession, now: datetime, stale_cutoff: datetime):
    return await db.scalar(
        select(WorkspaceVideo)
        .where(
            (
                (WorkspaceVideo.processing_state == "eligible")
                & (WorkspaceVideo.next_retry_at.is_(None) | (WorkspaceVideo.next_retry_at <= now))
            )
            | (
                (WorkspaceVideo.processing_state == "generating")
                & (WorkspaceVideo.claimed_at <= stale_cutoff)
            )
        )
        .order_by(WorkspaceVideo.detected_at, WorkspaceVideo.video_id, WorkspaceVideo.workspace_id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )


def select_video_rows(workspace_id: int | None):
    """Return public metadata, owner processing state and owner channel label."""
    if workspace_id is None:
        return (
            select(Video, Video, Channel.display_name)
            .join(Channel)
            .where(legacy_video())
            .options(selectinload(Video.channel))
        )
    return (
        select(Video, WorkspaceVideo, WorkspaceFollow.display_name)
        .join(WorkspaceVideo, WorkspaceVideo.video_id == Video.id)
        .join(
            WorkspaceFollow,
            and_(
                WorkspaceFollow.workspace_id == WorkspaceVideo.workspace_id,
                WorkspaceFollow.channel_id == WorkspaceVideo.channel_id,
            ),
        )
        .where(WorkspaceVideo.workspace_id == workspace_id)
        .options(selectinload(Video.channel))
    )


async def lock_video_state(
    db: AsyncSession, video_id: int, workspace_id: int | None
) -> Video | WorkspaceVideo | None:
    if workspace_id is None:
        query = select(Video).where(Video.id == video_id, legacy_video())
    else:
        query = select(WorkspaceVideo).where(
            WorkspaceVideo.workspace_id == workspace_id, WorkspaceVideo.video_id == video_id
        )
    return await db.scalar(query.with_for_update())
