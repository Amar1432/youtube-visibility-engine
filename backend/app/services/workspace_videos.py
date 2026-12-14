from datetime import UTC, datetime, time, timedelta
from typing import NamedTuple
from zoneinfo import ZoneInfo

from sqlalchemy import and_, case, exists, func, literal, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.models import (
    AppSettings,
    Channel,
    User,
    Video,
    Workspace,
    WorkspaceFollow,
    WorkspaceVideo,
)
from app.services.limits import get_effective_platform_limits

_KOLKATA = ZoneInfo("Asia/Kolkata")
WORKSPACE_CLAIM_TIMEOUT = timedelta(minutes=3)
AUTOMATION_DISABLED_REASON = "Draft generation and alerts paused in Settings"
CHANNEL_AUTOMATION_DISABLED_REASON = "Draft generation and alerts paused for this channel"
SHORTS_DISABLED_REASON = "Short video comments disabled in Settings"
CHANNEL_SHORTS_DISABLED_REASON = "Short video comments disabled for this channel"


class EffectiveChannelSettings(NamedTuple):
    """Resolved per-channel settings falling back to workspace/global defaults."""

    automation_enabled: bool
    shorts_comments_enabled: bool
    auto_reply_enabled: bool
    custom_generation_prompt: str | None
    custom_tones: list[dict[str, str]] | None
    automation_disabled_reason: str
    shorts_disabled_reason: str


def resolve_effective_channel_settings(
    app_settings: AppSettings,
    source: WorkspaceFollow | Channel | None,
) -> EffectiveChannelSettings:
    """Resolve effective channel automation rules, letting configured channel overrides win."""
    ch_auto = source.automation_enabled if source is not None else None
    ch_shorts = source.shorts_comments_enabled if source is not None else None
    ch_reply = source.auto_reply_enabled if source is not None else None
    ch_prompt = source.custom_generation_prompt if source is not None else None
    ch_tones = source.custom_tones if source is not None else None
    return EffectiveChannelSettings(
        automation_enabled=(
            bool(ch_auto) if ch_auto is not None else bool(app_settings.automation_enabled)
        ),
        shorts_comments_enabled=(
            bool(ch_shorts)
            if ch_shorts is not None
            else bool(app_settings.shorts_comments_enabled)
        ),
        auto_reply_enabled=(
            bool(ch_reply) if ch_reply is not None else bool(app_settings.auto_reply_enabled)
        ),
        custom_generation_prompt=(
            ch_prompt if ch_prompt is not None else app_settings.custom_generation_prompt
        ),
        custom_tones=(
            ch_tones if ch_tones is not None else app_settings.custom_tones
        ),
        automation_disabled_reason=(
            CHANNEL_AUTOMATION_DISABLED_REASON
            if ch_auto is False
            else AUTOMATION_DISABLED_REASON
        ),
        shorts_disabled_reason=(
            CHANNEL_SHORTS_DISABLED_REASON if ch_shorts is False else SHORTS_DISABLED_REASON
        ),
    )


def next_kolkata_midnight(now: datetime) -> datetime:
    local_day = now.astimezone(_KOLKATA).date()
    return datetime.combine(local_day + timedelta(days=1), time.min, _KOLKATA)


def generation_resumes_at(
    workspace: Workspace, now: datetime, *, daily_limit: int | None = None
) -> datetime | None:
    local_day = now.astimezone(_KOLKATA).date()
    limit = (
        daily_limit
        if daily_limit is not None
        else get_settings().workspace_daily_generation_limit
    )
    if workspace.generation_day == local_day and workspace.generation_attempts >= limit:
        return next_kolkata_midnight(now)
    return None


async def global_generation_used_today(db: AsyncSession, now: datetime) -> int:
    local_day = now.astimezone(_KOLKATA).date()
    used = await db.scalar(
        select(func.coalesce(func.sum(Workspace.generation_attempts), 0)).where(
            Workspace.generation_day == local_day
        )
    )
    return int(used or 0)


async def lock_global_generation_budget(db: AsyncSession) -> None:
    await db.execute(select(func.pg_advisory_xact_lock(func.hashtext("global generation budget"))))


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
    automation_allowed = func.coalesce(
        WorkspaceFollow.automation_enabled, AppSettings.automation_enabled, True
    )
    shorts_allowed = func.coalesce(
        WorkspaceFollow.shorts_comments_enabled, AppSettings.shorts_comments_enabled, True
    )
    automation_reason = case(
        (WorkspaceFollow.automation_enabled.is_(False), CHANNEL_AUTOMATION_DISABLED_REASON),
        else_=AUTOMATION_DISABLED_REASON,
    )
    shorts_reason = case(
        (WorkspaceFollow.shorts_comments_enabled.is_(False), CHANNEL_SHORTS_DISABLED_REASON),
        else_=SHORTS_DISABLED_REASON,
    )
    if video.is_short:
        state_expr = case(
            (~automation_allowed, "skipped"),
            (~shorts_allowed, "skipped"),
            else_="eligible",
        )
        reason_expr = case(
            (~automation_allowed, automation_reason),
            (~shorts_allowed, shorts_reason),
            else_=None,
        )
    else:
        state_expr = case((automation_allowed, "eligible"), else_="skipped")
        reason_expr = case((automation_allowed, None), else_=automation_reason)
    query = (
        select(
            WorkspaceFollow.workspace_id,
            literal(video.id),
            literal(video.channel_id),
            literal(video.detected_at),
            state_expr,
            reason_expr,
        )
        .outerjoin(AppSettings, AppSettings.workspace_id == WorkspaceFollow.workspace_id)
        .where(eligible_follow(video))
    )
    await db.execute(
        insert(WorkspaceVideo)
        .from_select(
            [
                "workspace_id",
                "video_id",
                "channel_id",
                "detected_at",
                "processing_state",
                "status_reason",
            ],
            query,
        )
        .on_conflict_do_nothing(
            index_elements=[WorkspaceVideo.workspace_id, WorkspaceVideo.video_id]
        )
    )


async def claim_workspace_video(db: AsyncSession) -> WorkspaceVideo | None:
    now = datetime.now(UTC)
    platform = await get_effective_platform_limits(db)
    await lock_global_generation_budget(db)
    if await global_generation_used_today(db, now) >= platform.global_daily_generation_limit:
        return None

    due_filter = (
        (WorkspaceVideo.processing_state == "eligible")
        & (WorkspaceVideo.next_retry_at.is_(None) | (WorkspaceVideo.next_retry_at <= now))
    ) | (
        (WorkspaceVideo.processing_state == "generating")
        & (WorkspaceVideo.claimed_at <= now - WORKSPACE_CLAIM_TIMEOUT)
    )
    automation_disabled_work = exists(
        select(literal(1))
        .select_from(WorkspaceFollow)
        .outerjoin(AppSettings, AppSettings.workspace_id == WorkspaceFollow.workspace_id)
        .where(
            WorkspaceFollow.workspace_id == WorkspaceVideo.workspace_id,
            WorkspaceFollow.channel_id == WorkspaceVideo.channel_id,
            func.coalesce(
                WorkspaceFollow.automation_enabled, AppSettings.automation_enabled, True
            ).is_(False),
        )
    )
    channel_automation_disabled = exists(
        select(literal(1))
        .select_from(WorkspaceFollow)
        .where(
            WorkspaceFollow.workspace_id == WorkspaceVideo.workspace_id,
            WorkspaceFollow.channel_id == WorkspaceVideo.channel_id,
            WorkspaceFollow.automation_enabled.is_(False),
        )
    )
    await db.execute(
        update(WorkspaceVideo)
        .where(due_filter, automation_disabled_work)
        .values(
            processing_state="skipped",
            status_reason=case(
                (channel_automation_disabled, CHANNEL_AUTOMATION_DISABLED_REASON),
                else_=AUTOMATION_DISABLED_REASON,
            ),
            ready_at=now,
            claimed_at=None,
            next_retry_at=None,
        )
    )

    shorts_disabled_work = exists(
        select(literal(1))
        .select_from(Video)
        .join(
            WorkspaceFollow,
            (WorkspaceFollow.workspace_id == WorkspaceVideo.workspace_id)
            & (WorkspaceFollow.channel_id == WorkspaceVideo.channel_id),
        )
        .outerjoin(AppSettings, AppSettings.workspace_id == WorkspaceVideo.workspace_id)
        .where(
            Video.id == WorkspaceVideo.video_id,
            Video.is_short.is_(True),
            func.coalesce(
                WorkspaceFollow.shorts_comments_enabled, AppSettings.shorts_comments_enabled, True
            ).is_(False),
        )
    )
    channel_shorts_disabled = exists(
        select(literal(1))
        .select_from(WorkspaceFollow)
        .where(
            WorkspaceFollow.workspace_id == WorkspaceVideo.workspace_id,
            WorkspaceFollow.channel_id == WorkspaceVideo.channel_id,
            WorkspaceFollow.shorts_comments_enabled.is_(False),
        )
    )
    await db.execute(
        update(WorkspaceVideo)
        .where(due_filter, shorts_disabled_work)
        .values(
            processing_state="skipped",
            status_reason=case(
                (channel_shorts_disabled, CHANNEL_SHORTS_DISABLED_REASON),
                else_=SHORTS_DISABLED_REASON,
            ),
            ready_at=now,
            claimed_at=None,
            next_retry_at=None,
        )
    )

    local_day = now.astimezone(_KOLKATA).date()
    default_limit = platform.workspace_daily_generation_limit
    row = (
        await db.execute(
            select(WorkspaceVideo, Workspace)
            .join(Workspace, Workspace.id == WorkspaceVideo.workspace_id)
            .join(User, User.id == Workspace.owner_user_id)
            .where(
                User.is_active.is_(True),
                Workspace.closed_at.is_(None),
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
                | (
                    Workspace.generation_attempts
                    < func.coalesce(Workspace.daily_generation_limit, default_limit)
                ),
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
