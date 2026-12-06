import asyncio
import logging
from datetime import UTC, datetime, timedelta

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import delete, select, update
from sqlalchemy.orm import selectinload

from app.auth import legacy_owner_migrated
from app.config import get_settings
from app.db import async_session_factory
from app.models import AccountLink, Channel, Subscription, Video
from app.services.draft_generation import generate_drafts_for_video
from app.services.publishing import dispatch_due_comments, recover_interrupted_in_flight
from app.services.replies import sync_comment_replies
from app.services.websub import WebSubError, generate_hub_secret, request_hub_subscription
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
    """Renew active/expired subscriptions whose next_renewal_at is due."""
    now = datetime.now(UTC)
    async with async_session_factory() as session:
        # Mark expired active leases first
        await session.execute(
            update(Subscription)
            .where(
                Subscription.status == "active",
                Subscription.lease_expires_at.is_not(None),
                Subscription.lease_expires_at < now,
            )
            .values(status="expired")
        )

        result = await session.execute(
            select(Subscription)
            .join(Channel, Subscription.channel_id == Channel.id)
            .options(selectinload(Subscription.channel))
            .where(
                Channel.is_active.is_(True),
                Subscription.status.in_(["active", "expired", "failed"]),
                (Subscription.next_renewal_at.is_(None)) | (Subscription.next_renewal_at <= now),
            )
        )
        due_subs = result.scalars().all()

        for sub in due_subs:
            sub.pending_mode = "subscribe"
            sub.pending_requested_at = now
            sub.hub_secret = sub.hub_secret or generate_hub_secret()
            await session.commit()

            try:
                await request_hub_subscription(
                    sub.topic_url,
                    "subscribe",
                    hub_secret=sub.hub_secret,
                )
            except WebSubError as exc:
                logger.warning("Renewal request failed for subscription %s: %s", sub.id, exc)
                sub.last_error = str(exc)
                sub.status = "failed"
                sub.next_renewal_at = now + timedelta(hours=1)
                await session.commit()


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
    settings = get_settings()
    now = datetime.now(UTC)

    async with async_session_factory() as session:
        video = (
            await session.execute(
                select(Video).options(selectinload(Video.channel)).where(Video.id == video_id)
            )
        ).scalar_one_or_none()
        if video is None:
            return

        channel = video.channel
        if not channel.is_active:
            video.processing_state = "skipped"
            video.status_reason = "Source channel removed"
            video.claimed_at = None
            video.next_retry_at = None
            await session.commit()
            return

        try:
            meta = await fetch_video_metadata(video.youtube_video_id)
        except YouTubeTransientError as exc:
            video.retry_count += 1
            video.last_error = str(exc)
            video.claimed_at = None
            if video.retry_count > settings.video_max_retries:
                video.processing_state = "failed"
                video.status_reason = "Exceeded retry limit fetching video metadata"
                video.next_retry_at = None
            else:
                delay = min(
                    3600,
                    settings.video_retry_base_seconds * (2 ** (video.retry_count - 1)),
                )
                video.processing_state = "pending"
                video.next_retry_at = now + timedelta(seconds=delay)
            await session.commit()
            return
        except YouTubeAPIError as exc:
            video.processing_state = "failed"
            video.status_reason = str(exc)
            video.last_error = str(exc)
            video.claimed_at = None
            video.next_retry_at = None
            await session.commit()
            return

        if meta is None:
            video.processing_state = "unavailable"
            video.status_reason = "Video is unavailable or deleted"
            video.claimed_at = None
            video.next_retry_at = None
            await session.commit()
            return

        video.title = meta.title
        video.description = meta.description
        video.channel_title = meta.channel_title
        video.published_at = meta.published_at
        video.view_count = meta.view_count
        video.claimed_at = None
        video.next_retry_at = None

        if meta.youtube_channel_id != channel.youtube_channel_id:
            video.processing_state = "skipped"
            video.status_reason = "Video does not belong to monitored channel"
            await session.commit()
            return

        if meta.privacy_status != "public":
            video.processing_state = "skipped"
            video.status_reason = f"Video visibility is {meta.privacy_status or 'unknown'}"
            await session.commit()
            return

        if meta.published_at < channel.monitoring_started_at:
            video.processing_state = "skipped"
            video.status_reason = "Published before channel monitoring started"
            await session.commit()
            return

        video.processing_state = "eligible"
        video.status_reason = None
        video.last_error = None
        video.ready_at = datetime.now(UTC)
        await session.commit()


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
    """Drain due pending and eligible videos one at a time."""
    if _video_worker_lock.locked():
        return 0

    processed = 0
    async with _video_worker_lock:
        async with async_session_factory() as session:
            if await legacy_owner_migrated(session):
                return 0

        while True:
            video_id = await _claim_next_video_id()
            if video_id is None:
                break
            await _process_single_video(video_id)
            processed += 1

        while True:
            eligible_id = await _claim_next_eligible_video_id()
            if eligible_id is None:
                break
            async with async_session_factory() as session:
                await generate_drafts_for_video(session, eligible_id)
            processed += 1

        async with async_session_factory() as session:
            await recover_interrupted_in_flight(session)
            processed += await dispatch_due_comments(session)
    return processed


async def cleanup_stored_youtube_data(now_utc: datetime | None = None) -> dict[str, int]:
    """Clear obsolete retry details and refresh/remove stale YouTube API metadata."""
    settings = get_settings()
    now = now_utc or datetime.now(UTC)
    retry_cutoff = now - timedelta(days=settings.retry_detail_retention_days)
    yt_cutoff = now - timedelta(days=settings.youtube_data_retention_days)

    terminal_states = ("ready", "skipped", "unavailable", "insufficient_context", "no_drafts")

    async with async_session_factory() as session:
        # 1. Refresh or scrub stored YouTube metadata older than 30 days (policy compliance),
        #    while preserving local review history (comments, approvals, posted IDs).
        stale_videos = (
            (
                await session.execute(
                    select(Video)
                    .options(selectinload(Video.channel))
                    .where(
                        Video.updated_at < yt_cutoff,
                        (Video.title.is_not(None)) | (Video.description.is_not(None)),
                    )
                )
            )
            .scalars()
            .all()
        )

        refreshed = 0
        scrubbed = 0
        for video in stale_videos:
            should_refresh = video.channel.is_active and video.processing_state in (
                "ready",
                "eligible",
            )
            if should_refresh:
                try:
                    meta = await fetch_video_metadata(video.youtube_video_id)
                except YouTubeAPIError:
                    meta = None
                if meta is not None:
                    video.title = meta.title
                    video.description = meta.description
                    video.channel_title = meta.channel_title
                    video.view_count = meta.view_count
                    refreshed += 1
                    continue

            video.title = None
            video.description = None
            video.channel_title = None
            video.view_count = None
            scrubbed += 1

        await session.flush()

        # 2. Clear obsolete retry details on settled videos older than retention window.
        retry_res = await session.execute(
            update(Video)
            .where(
                Video.processing_state.in_(terminal_states),
                Video.detected_at < retry_cutoff,
                (Video.last_error.is_not(None))
                | (Video.next_retry_at.is_not(None))
                | (Video.claimed_at.is_not(None)),
            )
            .values(last_error=None, next_retry_at=None, claimed_at=None)
        )
        cleared_retries = retry_res.rowcount or 0
        await session.execute(delete(AccountLink).where(AccountLink.expires_at <= now))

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
        seconds=settings.renewal_check_interval_seconds,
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
