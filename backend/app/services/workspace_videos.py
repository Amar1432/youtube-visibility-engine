from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import and_, literal, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.models import Channel, Video, Workspace, WorkspaceFollow, WorkspaceVideo

_KOLKATA = ZoneInfo("Asia/Kolkata")
WORKSPACE_CLAIM_TIMEOUT = timedelta(minutes=3)


def generation_resumes_at(workspace: Workspace, now: datetime) -> datetime | None:
    local_day = now.astimezone(_KOLKATA).date()
    if (
        workspace.generation_day == local_day
        and workspace.generation_attempts >= get_settings().workspace_daily_generation_limit
    ):
        return datetime.combine(local_day + timedelta(days=1), time.min, _KOLKATA)
    return None


def record_generation_attempt(workspace: Workspace, now: datetime) -> None:
    local_day = now.astimezone(_KOLKATA).date()
    if workspace.generation_day != local_day:
        workspace.generation_day = local_day
        workspace.generation_attempts = 0
    workspace.generation_attempts += 1
    workspace.last_generation_claim_at = now


async def lock_workspace(db: AsyncSession, workspace_id: int) -> Workspace:
    return (
        await db.execute(
            select(Workspace).where(Workspace.id == workspace_id).with_for_update(key_share=True)
        )
    ).scalar_one()


def follows_upload(channel_id, detected_at):
    return (
        (WorkspaceFollow.channel_id == channel_id)
        & WorkspaceFollow.is_active.is_(True)
        & (WorkspaceFollow.monitoring_started_at <= detected_at)
    )


def legacy_video():
    return (Video.processing_state != "received") & ~Video.processing_state.startswith("shared:")


def eligible_follow(video: Video):
    return follows_upload(video.channel_id, video.detected_at) & (
        WorkspaceFollow.monitoring_started_at <= video.published_at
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


async def claim_workspace_video(db: AsyncSession) -> WorkspaceVideo | None:
    now = datetime.now(UTC)
    local_day = now.astimezone(_KOLKATA).date()
    limit = get_settings().workspace_daily_generation_limit
    row = (
        await db.execute(
            select(WorkspaceVideo, Workspace)
            .join(Workspace, Workspace.id == WorkspaceVideo.workspace_id)
            .where(
                (
                    (WorkspaceVideo.processing_state == "eligible")
                    & (
                        WorkspaceVideo.next_retry_at.is_(None)
                        | (WorkspaceVideo.next_retry_at <= now)
                    )
                )
                | (
                    (WorkspaceVideo.processing_state == "generating")
                    & (WorkspaceVideo.claimed_at <= now - WORKSPACE_CLAIM_TIMEOUT)
                ),
                Workspace.generation_day.is_distinct_from(local_day)
                | (Workspace.generation_attempts < limit),
            )
            .order_by(
                Workspace.last_generation_claim_at.asc().nullsfirst(),
                WorkspaceVideo.detected_at,
                WorkspaceVideo.video_id,
                WorkspaceVideo.workspace_id,
            )
            .limit(1)
            .with_for_update(skip_locked=True, key_share=True, of=(WorkspaceVideo, Workspace))
        )
    ).one_or_none()
    if row is None:
        return None
    work, workspace = row
    record_generation_attempt(workspace, now)
    work.processing_state = "generating"
    work.claimed_at = now
    return work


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
