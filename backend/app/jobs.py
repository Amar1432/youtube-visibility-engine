import asyncio
import logging
from datetime import UTC, datetime, timedelta

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import case, delete, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.auth import legacy_owner_migrated
from app.config import get_settings
from app.db import async_session_factory
from app.models import (
    AccountLink,
    AppSettings,
    Channel,
    Subscription,
    Video,
    WorkspaceFollow,
    WorkspaceVideo,
    YouTubeOAuthAttempt,
)
from app.services.account_closure import purge_closed_accounts
from app.services.app_settings import get_or_create_app_settings
from app.services.draft_generation import generate_drafts_for_video
from app.services.publishing import dispatch_due_comments, recover_interrupted_in_flight
from app.services.replies import poll_workspace_replies, sync_comment_replies
from app.services.subscriptions import (
    lock_channel,
    monitored_channel,
    send_hub_request,
    stage_hub_request,
)
from app.services.workspace_telegram import deliver_telegram_alerts, prune_telegram_updates
from app.services.workspace_videos import (
    AUTOMATION_DISABLED_REASON,
    CHANNEL_AUTOMATION_DISABLED_REASON,
    CHANNEL_SHORTS_DISABLED_REASON,
    SHORTS_DISABLED_REASON,
    claim_workspace_video,
    eligible_follow,
    enqueue_workspace_videos,
    follows_upload,
    resolve_effective_channel_settings,
)
from app.services.youtube import (
    YouTubeAPIError,
    YouTubeTransientError,
    fetch_video_metadata,
)

logger = logging.getLogger(__name__)

scheduler = AsyncIOScheduler(timezone=UTC)
_video_worker_lock = asyncio.Lock()


def schedule_early_renewal(subscription_id: int, run_at: datetime) -> None:
    """Schedule an earlier renewal check when a granted lease is shorter than the daily check."""
    if not scheduler.running:
        return
    settings = get_settings()
    now = datetime.now(UTC)
    if run_at - now >= timedelta(seconds=settings.renewal_check_interval_seconds):
        return
    job_id = f"early_renewal_{subscription_id}"
    scheduler.add_job(
        check_subscription_renewals,
        trigger="date",
        run_date=max(run_at, now + timedelta(seconds=1)),
        id=job_id,
        replace_existing=True,
    )


async def check_subscription_renewals() -> None:
    """Reconcile due leases and retry requests that never completed verification."""
    now = datetime.now(UTC)
    async with async_session_factory() as session:
        channel_ids = (
            await session.scalars(
                select(Channel.id)
                .outerjoin(Subscription)
                .where(
                    or_(
                        Subscription.next_renewal_at.is_(None), Subscription.next_renewal_at <= now
                    ),
                    or_(monitored_channel(), Subscription.status != "unsubscribed"),
                )
                .order_by(Subscription.next_renewal_at.asc().nullsfirst(), Channel.id)
                .limit(100)
            )
        ).all()

    for channel_id in channel_ids:
        async with async_session_factory.begin() as session:
            channel = await lock_channel(session, channel_id)
            operation = await stage_hub_request(session, channel) if channel is not None else None
        await send_hub_request(operation)


async def _claim_next_video_id() -> int | None:
    """Recover stale claims and atomically claim one pending video for processing."""
    now = datetime.now(UTC)
    stale_cutoff = now - timedelta(minutes=2)

    async with async_session_factory() as session:
        # Recover videos left in 'processing' across a restart
        await session.execute(
            update(Video)
            .where(
                Video.processing_state == "processing",
                Video.claimed_at.is_not(None),
                Video.claimed_at < stale_cutoff,
            )
            .values(processing_state="pending", claimed_at=None)
        )

        stmt = (
            select(Video)
            .where(
                Video.processing_state == "pending",
                (Video.next_retry_at.is_(None)) | (Video.next_retry_at <= now),
            )
            .order_by(Video.detected_at.asc(), Video.id.asc())
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        video = (await session.execute(stmt)).scalar_one_or_none()
        if video is None:
            await session.commit()
            return None

        video.processing_state = "processing"
        video.claimed_at = now
        await session.commit()
        return video.id


async def _process_single_video(video_id: int) -> None:
    """Fetch metadata and validate source, visibility, and publication time for one video."""
    async with async_session_factory.begin() as session:
        video = await session.scalar(
            select(Video).options(selectinload(Video.channel)).where(Video.id == video_id)
        )
        if video is not None:
            await _fetch_upload(session, video, shared=False)


async def _process_shared_upload(*, migrated: bool) -> bool:
    now = datetime.now(UTC)
    pending = Video.processing_state == "received"
    if migrated:
        # The legacy handoff copies queued rows before the scheduler resumes.
        pending = pending | (
            Video.processing_state.in_(("pending", "processing"))
            & exists().where(
                WorkspaceVideo.video_id == Video.id, WorkspaceVideo.processing_state == "pending"
            )
        )
    async with async_session_factory.begin() as session:
        video = await session.scalar(
            select(Video)
            .options(selectinload(Video.channel))
            .where(pending, or_(Video.next_retry_at.is_(None), Video.next_retry_at <= now))
            .order_by(Video.detected_at, Video.id)
            .limit(1)
            .with_for_update(skip_locked=True, key_share=True)
        )
        if video is None:
            return False
        await _fetch_upload(session, video, shared=True)
        return True


async def _fetch_upload(session: AsyncSession, video: Video, *, shared: bool) -> None:
    """Validate one public upload and commit metadata and fan-out together."""
    settings = get_settings()
    channel = video.channel
    video.claimed_at = None
    video.next_retry_at = None
    video.last_error = None
    state, reason = "skipped", "Source channel removed"
    if (not shared and channel.is_active) or await session.scalar(
        select(exists().where(follows_upload(channel.id, video.detected_at)))
    ):
        try:
            meta = await fetch_video_metadata(video.youtube_video_id)
        except YouTubeTransientError as exc:
            video.retry_count += 1
            video.last_error = str(exc)
            if video.retry_count <= settings.video_max_retries:
                delay = min(3600, settings.video_retry_base_seconds * 2 ** (video.retry_count - 1))
                video.processing_state = "received" if shared else "pending"
                video.next_retry_at = datetime.now(UTC) + timedelta(seconds=delay)
                return
            state, reason = "failed", "Exceeded retry limit fetching video metadata"
        except YouTubeAPIError as exc:
            state, reason = "failed", str(exc)
            video.last_error = reason
        else:
            if meta is None:
                state, reason = "unavailable", "Video is unavailable or deleted"
            elif meta.youtube_channel_id != channel.youtube_channel_id:
                state, reason = "skipped", "Video does not belong to monitored channel"
            elif meta.privacy_status != "public":
                state, reason = "skipped", f"Video visibility is {meta.privacy_status or 'unknown'}"
            else:
                video.title = meta.title
                video.description = meta.description
                video.channel_title = meta.channel_title
                video.published_at = meta.published_at
                video.view_count = meta.view_count
                video.duration_seconds = meta.duration_seconds
                video.is_short = meta.is_short
                # Serialize fan-out with remove/re-follow after the provider returns.
                with session.no_autoflush:
                    await lock_channel(session, channel.id)
                await enqueue_workspace_videos(session, video)
                if shared or (
                    channel.is_active and meta.published_at >= channel.monitoring_started_at
                ):
                    if not shared:
                        legacy_settings = await get_or_create_app_settings(session, None)
                        eff = resolve_effective_channel_settings(legacy_settings, channel)
                        if not eff.automation_enabled:
                            state, reason = "skipped", eff.automation_disabled_reason
                        elif meta.is_short and not eff.shorts_comments_enabled:
                            state, reason = "skipped", eff.shorts_disabled_reason
                        else:
                            state, reason = "eligible", None
                            video.ready_at = datetime.now(UTC)
                    else:
                        state, reason = "eligible", None
                        video.ready_at = datetime.now(UTC)
                elif channel.is_active:
                    reason = "Published before channel monitoring started"

    if shared:
        # Only rows copied from the private install can already be pending here.
        if state == "eligible":
            eligible = exists(
                select(WorkspaceFollow.workspace_id).where(
                    WorkspaceFollow.workspace_id == WorkspaceVideo.workspace_id,
                    eligible_follow(video),
                )
            )
            automation_disabled = exists(
                select(WorkspaceFollow.workspace_id)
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
                select(WorkspaceFollow.workspace_id).where(
                    WorkspaceFollow.workspace_id == WorkspaceVideo.workspace_id,
                    WorkspaceFollow.channel_id == WorkspaceVideo.channel_id,
                    WorkspaceFollow.automation_enabled.is_(False),
                )
            )
            automation_reason = case(
                (channel_automation_disabled, CHANNEL_AUTOMATION_DISABLED_REASON),
                else_=AUTOMATION_DISABLED_REASON,
            )
            if video.is_short:
                shorts_disabled = exists(
                    select(WorkspaceFollow.workspace_id)
                    .outerjoin(
                        AppSettings, AppSettings.workspace_id == WorkspaceFollow.workspace_id
                    )
                    .where(
                        WorkspaceFollow.workspace_id == WorkspaceVideo.workspace_id,
                        WorkspaceFollow.channel_id == WorkspaceVideo.channel_id,
                        func.coalesce(
                            WorkspaceFollow.shorts_comments_enabled,
                            AppSettings.shorts_comments_enabled,
                            True,
                        ).is_(False),
                    )
                )
                channel_shorts_disabled = exists(
                    select(WorkspaceFollow.workspace_id).where(
                        WorkspaceFollow.workspace_id == WorkspaceVideo.workspace_id,
                        WorkspaceFollow.channel_id == WorkspaceVideo.channel_id,
                        WorkspaceFollow.shorts_comments_enabled.is_(False),
                    )
                )
                owner_state = case(
                    (~eligible, "skipped"),
                    (automation_disabled, "skipped"),
                    (shorts_disabled, "skipped"),
                    else_="eligible",
                )
                owner_reason = case(
                    (~eligible, "Source channel removed or started later"),
                    (automation_disabled, automation_reason),
                    (
                        shorts_disabled,
                        case(
                            (channel_shorts_disabled, CHANNEL_SHORTS_DISABLED_REASON),
                            else_=SHORTS_DISABLED_REASON,
                        ),
                    ),
                    else_=None,
                )
            else:
                owner_state = case(
                    (~eligible, "skipped"),
                    (automation_disabled, "skipped"),
                    else_="eligible",
                )
                owner_reason = case(
                    (~eligible, "Source channel removed or started later"),
                    (automation_disabled, automation_reason),
                    else_=None,
                )
        else:
            owner_state, owner_reason = state, "Video metadata unavailable"
        await session.execute(
            update(WorkspaceVideo)
            .where(
                WorkspaceVideo.video_id == video.id, WorkspaceVideo.processing_state == "pending"
            )
            .values(processing_state=owner_state, status_reason=owner_reason, next_retry_at=None)
        )
        state = "shared:" + state
    video.processing_state = state
    video.status_reason = reason


async def _claim_next_eligible_video_id() -> int | None:
    """Recover stale generating claims and atomically claim one eligible video."""
    now = datetime.now(UTC)
    stale_cutoff = now - timedelta(minutes=3)

    async with async_session_factory() as session:
        await session.execute(
            update(Video)
            .where(
                Video.processing_state == "generating",
                Video.claimed_at.is_not(None),
                Video.claimed_at < stale_cutoff,
            )
            .values(processing_state="eligible", claimed_at=None)
        )

        stmt = (
            select(Video)
            .where(
                Video.processing_state == "eligible",
                (Video.next_retry_at.is_(None)) | (Video.next_retry_at <= now),
            )
            .order_by(Video.detected_at.asc(), Video.id.asc())
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        video = (await session.execute(stmt)).scalar_one_or_none()
        if video is None:
            await session.commit()
            return None

        video.processing_state = "generating"
        video.claimed_at = now
        await session.commit()
        return video.id


async def process_pending_videos() -> int:
    """Process bounded batches of due work one video at a time."""
    if _video_worker_lock.locked():
        return 0

    settings = get_settings()
    processed = 0
    async with _video_worker_lock:
        async with async_session_factory() as session:
            migrated = await legacy_owner_migrated(session)

        for _ in range(settings.video_metadata_batch_size):
            if not await _process_shared_upload(migrated=migrated):
                break
            processed += 1

        if not migrated:
            for _ in range(settings.video_metadata_batch_size):
                video_id = await _claim_next_video_id()
                if video_id is None:
                    break
                await _process_single_video(video_id)
                processed += 1

        for _ in range(settings.video_generation_batch_size):
            async with async_session_factory.begin() as session:
                work = await claim_workspace_video(session)
            if work is None:
                break
            async with async_session_factory() as session:
                await generate_drafts_for_video(
                    session,
                    work.video_id,
                    workspace_id=work.workspace_id,
                    claimed_at=work.claimed_at,
                )
            processed += 1

        if not migrated:
            for _ in range(settings.video_generation_batch_size):
                video_id = await _claim_next_eligible_video_id()
                if video_id is None:
                    break
                async with async_session_factory() as session:
                    await generate_drafts_for_video(session, video_id)
                processed += 1

        async with async_session_factory() as session:
            await recover_interrupted_in_flight(session, include_legacy=not migrated)
            processed += await dispatch_due_comments(session, include_legacy=not migrated)
    return processed


async def cleanup_stored_youtube_data(now_utc: datetime | None = None) -> dict[str, int]:
    """Clear obsolete retry details and refresh/remove stale YouTube API metadata."""
    settings = get_settings()
    now = now_utc or datetime.now(UTC)
    retry_cutoff = now - timedelta(days=settings.retry_detail_retention_days)
    yt_cutoff = now - timedelta(days=settings.youtube_data_retention_days)

    terminal_states = ("ready", "skipped", "unavailable", "insufficient_context", "no_drafts")

    async with async_session_factory() as session:
        migrated = await legacy_owner_migrated(session)
        has_active_owner = exists(
            select(WorkspaceVideo.video_id)
            .join(
                WorkspaceFollow,
                (WorkspaceFollow.channel_id == WorkspaceVideo.channel_id)
                & (WorkspaceFollow.workspace_id == WorkspaceVideo.workspace_id),
            )
            .where(
                WorkspaceVideo.video_id == Video.id,
                WorkspaceFollow.is_active.is_(True),
                WorkspaceFollow.monitoring_started_at <= Video.published_at,
                WorkspaceFollow.monitoring_started_at <= Video.detected_at,
            )
        )
        # 1. Refresh or scrub stored YouTube metadata older than 30 days (policy compliance),
        #    while preserving local review history (comments, approvals, posted IDs).
        stale_videos = (
            await session.execute(
                select(Video, has_active_owner)
                .options(selectinload(Video.channel))
                .where(
                    Video.updated_at < yt_cutoff,
                    (Video.title.is_not(None)) | (Video.description.is_not(None)),
                )
            )
        ).all()

        refreshed = 0
        scrubbed = 0
        for video, active_owner in stale_videos:
            should_refresh = active_owner or (
                not migrated
                and video.channel.is_active
                and video.processing_state in ("ready", "eligible")
            )
            if should_refresh:
                try:
                    meta = await fetch_video_metadata(video.youtube_video_id)
                except YouTubeAPIError:
                    meta = None
                if (
                    meta is not None
                    and meta.youtube_channel_id == video.channel.youtube_channel_id
                    and meta.privacy_status == "public"
                ):
                    video.title = meta.title
                    video.description = meta.description
                    video.channel_title = meta.channel_title
                    video.view_count = meta.view_count
                    video.duration_seconds = meta.duration_seconds
                    video.is_short = meta.is_short
                    refreshed += 1
                    continue

            video.title = None
            video.description = None
            video.channel_title = None
            video.view_count = None
            video.duration_seconds = None
            scrubbed += 1

        await session.flush()

        # 2. Clear obsolete retry details on settled videos older than retention window.
        cleared_retries = 0
        for model, states in (
            (
                Video,
                terminal_states
                + ("shared:eligible", "shared:failed", "shared:unavailable", "shared:skipped"),
            ),
            (WorkspaceVideo, terminal_states + ("failed",)),
        ):
            retry_res = await session.execute(
                update(model)
                .where(
                    model.processing_state.in_(states),
                    model.detected_at < retry_cutoff,
                    (model.last_error.is_not(None))
                    | (model.next_retry_at.is_not(None))
                    | (model.claimed_at.is_not(None)),
                )
                .values(last_error=None, next_retry_at=None, claimed_at=None)
            )
            cleared_retries += retry_res.rowcount or 0
        await session.execute(delete(AccountLink).where(AccountLink.expires_at <= now))
        await prune_telegram_updates(session, now)
        await session.execute(
            delete(YouTubeOAuthAttempt).where(YouTubeOAuthAttempt.expires_at <= now)
        )
        await purge_closed_accounts(
            session, now, settings.closed_account_retention_days
        )

        await session.commit()

    return {
        "cleared_retries": cleared_retries,
        "refreshed": refreshed,
        "scrubbed": scrubbed,
    }


def start_scheduler() -> None:
    """Configure and start the single APScheduler instance."""
    settings = get_settings()
    if not settings.enable_scheduler or scheduler.running:
        return

    now = datetime.now(UTC)
    scheduler.add_job(
        process_pending_videos,
        trigger="interval",
        seconds=settings.video_worker_interval_seconds,
        next_run_time=now + timedelta(seconds=1),
        id="process_pending_videos",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        check_subscription_renewals,
        trigger="interval",
        seconds=min(settings.renewal_check_interval_seconds, 30),
        next_run_time=now + timedelta(seconds=5),
        id="check_subscription_renewals",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        cleanup_stored_youtube_data,
        trigger="interval",
        seconds=settings.cleanup_interval_seconds,
        next_run_time=now + timedelta(seconds=30),
        id="cleanup_stored_youtube_data",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        sync_comment_replies,
        trigger="interval",
        seconds=settings.reply_check_interval_seconds,
        next_run_time=now + timedelta(seconds=15),
        id="sync_comment_replies",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        poll_workspace_replies,
        trigger="interval",
        seconds=60,
        next_run_time=now + timedelta(seconds=15),
        id="poll_workspace_replies",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        deliver_telegram_alerts,
        trigger="interval",
        seconds=15,
        next_run_time=now + timedelta(seconds=15),
        id="deliver_telegram_alerts",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.start()


def reschedule_reply_checker(interval_seconds: int, *, enabled: bool = True) -> None:
    """Update the reply polling interval and pause/resume state on APScheduler."""
    if not scheduler.running:
        return
    job = scheduler.get_job("sync_comment_replies")
    if job is None:
        return
    scheduler.reschedule_job(
        "sync_comment_replies",
        trigger="interval",
        seconds=max(60, min(86400, interval_seconds)),
    )
    if enabled:
        job.resume()
    else:
        job.pause()


def stop_scheduler() -> None:
    """Shut down APScheduler cleanly if running."""
    if scheduler.running:
        scheduler.shutdown(wait=False)
