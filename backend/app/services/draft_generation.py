import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.models import Channel, Comment, OAuthAccount, Video, WorkspaceFollow, WorkspaceVideo
from app.services.app_settings import get_or_create_app_settings
from app.services.comment_checks import (
    VALID_TONES,
    ValidatedDraft,
    validate_candidate,
    validate_context,
)
from app.services.nebius import (
    NebiusError,
    NebiusOutputError,
    NebiusTransientError,
    generate_initial_drafts,
    request_replacement_drafts,
)
from app.services.oauth import OAuthError, get_valid_access_token
from app.services.publishing import count_daily_capacity_used
from app.services.subscriptions import lock_channel
from app.services.telegram import TelegramDraftItem, send_drafts_alert
from app.services.workspace_telegram import enqueue_alert
from app.services.workspace_videos import eligible_follow
from app.services.youtube import YouTubeAPIError, rate_video

logger = logging.getLogger(__name__)


def _validate_batch(
    raw_comments: list,
    recent_texts: list[str],
    source_metadata_text: str,
    allowed_tones: set[str] | None = None,
) -> tuple[list[ValidatedDraft], list[tuple[str, list[str]]]]:
    accepted: list[ValidatedDraft] = []
    failed: list[tuple[str, list[str]]] = []
    seen_tones: set[str] = set()
    comparison_texts = list(recent_texts)

    for item in raw_comments:
        raw_tone = item.get("type") if isinstance(item, dict) else None
        tone = raw_tone.strip().lower() if isinstance(raw_tone, str) else "unknown"
        if allowed_tones is not None and tone not in allowed_tones:
            continue
        if tone in seen_tones:
            continue

        draft, reasons = validate_candidate(
            item,
            existing_texts=comparison_texts,
            source_metadata_text=source_metadata_text,
        )
        if draft is not None:
            seen_tones.add(draft.tone)
            accepted.append(draft)
            comparison_texts.append(draft.text)
        else:
            if tone in VALID_TONES:
                seen_tones.add(tone)
            failed.append((tone, reasons))

    return accepted, failed


async def _lock_workspace_claim(
    session: AsyncSession, video: Video, workspace_id: int, claimed_at: datetime | None
) -> WorkspaceVideo | None:
    # Follow changes lock the channel first. Use the same order before saving any outcome.
    await lock_channel(session, video.channel_id)
    work = await session.scalar(
        select(WorkspaceVideo)
        .where(
            WorkspaceVideo.workspace_id == workspace_id,
            WorkspaceVideo.video_id == video.id,
            WorkspaceVideo.processing_state == "generating",
            WorkspaceVideo.claimed_at == claimed_at,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if work is None:
        return None
    if not await session.scalar(
        select(WorkspaceFollow.workspace_id).where(
            WorkspaceFollow.workspace_id == workspace_id, eligible_follow(video)
        )
    ):
        work.processing_state = "skipped"
        work.status_reason = "Source channel removed or started later"
        work.claimed_at = None
        work.next_retry_at = None
        await session.commit()
        return None
    return work


async def generate_drafts_for_video(
    session: AsyncSession,
    video_id: int,
    *,
    workspace_id: int | None = None,
    claimed_at: datetime | None = None,
) -> None:
    """Run initial draft generation (with at most one replacement batch) for an eligible video."""
    settings = get_settings()
    now = datetime.now(UTC)

    video = (
        await session.execute(
            select(Video).options(selectinload(Video.channel)).where(Video.id == video_id)
        )
    ).scalar_one_or_none()
    if video is None:
        return

    channel = video.channel
    work = video
    source = channel
    if workspace_id is not None:
        work = await _lock_workspace_claim(session, video, workspace_id, claimed_at)
        if work is None:
            return
        source = await session.get(WorkspaceFollow, (workspace_id, video.channel_id))
        # Release the database locks before the provider call. Recheck the claim on return.
        await session.commit()
    elif not channel.is_active:
        work.processing_state = "skipped"
        work.status_reason = "Source channel removed"
        work.claimed_at = None
        await session.commit()
        return

    existing_initial_count = await session.scalar(
        select(func.count())
        .select_from(Comment)
        .where(
            Comment.workspace_id == workspace_id,
            Comment.video_id == video.id,
            Comment.is_initial.is_(True),
        )
    )
    if existing_initial_count:
        if workspace_id is not None:
            work = await _lock_workspace_claim(session, video, workspace_id, claimed_at)
            if work is None:
                return
        work.processing_state = "ready"
        work.claimed_at = None
        work.next_retry_at = None
        work.ready_at = work.ready_at or now
        await session.commit()
        return

    recent_texts = list(
        (
            await session.execute(
                select(Comment.text)
                .where(Comment.workspace_id == workspace_id)
                .order_by(Comment.created_at.desc(), Comment.id.desc())
                .limit(settings.recent_comments_comparison_limit)
            )
        ).scalars()
    )

    title = video.title or ""
    description = video.description or ""
    category = source.category or ""
    source_metadata_text = f"{title}\n{description}"
    app_settings = await get_or_create_app_settings(session, workspace_id)
    if workspace_id is not None:
        await session.commit()

    error = None
    raw_output = {}
    try:
        raw_output = await generate_initial_drafts(
            title,
            category,
            description,
            comment_language=app_settings.comment_language,
            custom_prompt=app_settings.custom_generation_prompt,
        )
    except (NebiusOutputError, NebiusError) as exc:
        error = exc

    if workspace_id is not None:
        work = await _lock_workspace_claim(session, video, workspace_id, claimed_at)
        if work is None:
            return

    if error is not None:
        work.last_error = str(error)
        work.claimed_at = None
        work.next_retry_at = None
        work.processing_state = "failed"
        work.status_reason = str(error)
        if isinstance(error, NebiusTransientError):
            work.retry_count += 1
            if work.retry_count > settings.video_max_retries:
                work.status_reason = "Exceeded retry limit generating comment drafts"
            else:
                delay = min(3600, settings.video_retry_base_seconds * 2 ** (work.retry_count - 1))
                work.processing_state = "eligible"
                work.status_reason = None
                work.next_retry_at = datetime.now(UTC) + timedelta(seconds=delay)
        await session.commit()
        return

    work.next_retry_at = None
    raw_comments = raw_output.get("comments")
    if not isinstance(raw_comments, list):
        work.processing_state = "failed"
        work.status_reason = "Malformed model output: comments must be a list"
        work.last_error = work.status_reason
        work.claimed_at = None
        await session.commit()
        return

    validated_context = validate_context(raw_output.get("context"))
    if len(raw_comments) == 0:
        if validated_context is not None:
            work.context_json = validated_context.to_dict()
        work.processing_state = "insufficient_context"
        work.status_reason = "Insufficient context"
        work.last_error = None
        work.ready_at = datetime.now(UTC)
        work.claimed_at = None
        await session.commit()
        return

    if validated_context is None:
        work.processing_state = "failed"
        work.status_reason = "Malformed model output: invalid context"
        work.last_error = work.status_reason
        work.claimed_at = None
        await session.commit()
        return

    accepted, failed = _validate_batch(
        raw_comments,
        recent_texts=recent_texts,
        source_metadata_text=source_metadata_text,
    )

    # Batch invalid candidates into at most one replacement request.
    valid_failed = [(t, r) for t, r in failed if t in VALID_TONES]
    if valid_failed and not work.replacement_used:
        work.replacement_used = True
        await session.commit()

        try:
            repl_output = await request_replacement_drafts(
                title=title,
                category=category,
                description=description,
                failed_tones=valid_failed,
                accepted_texts=[d.text for d in accepted],
                comment_language=app_settings.comment_language,
                custom_prompt=app_settings.custom_generation_prompt,
            )
            repl_comments = repl_output.get("comments")
            if isinstance(repl_comments, list):
                accepted_tones = {d.tone for d in accepted}
                requested_tones = {t for t, _ in valid_failed} - accepted_tones
                repl_accepted, _ = _validate_batch(
                    repl_comments,
                    recent_texts=recent_texts + [d.text for d in accepted],
                    source_metadata_text=source_metadata_text,
                    allowed_tones=requested_tones,
                )
                accepted.extend(repl_accepted)
        except NebiusError:
            # Retain any already-valid drafts on replacement failure.
            pass
        if workspace_id is not None:
            work = await _lock_workspace_claim(session, video, workspace_id, claimed_at)
            if work is None:
                return

    # Recheck source activity right before persisting drafts/outcomes.
    if workspace_id is None and not await session.scalar(
        select(Channel.is_active).where(Channel.id == video.channel_id)
    ):
        work.processing_state = "skipped"
        work.status_reason = "Source channel removed"
        work.claimed_at = None
        await session.commit()
        return

    work.context_json = validated_context.to_dict()
    work.claimed_at = None
    work.next_retry_at = None
    work.last_error = None
    work.ready_at = datetime.now(UTC)

    saved_comments: list[Comment] = []
    if accepted:
        accepted.sort(key=lambda d: d.rank_score, reverse=True)
        for draft in accepted:
            comment_row = Comment(
                video_id=video.id,
                workspace_id=workspace_id,
                tone=draft.tone,
                text=draft.text,
                relevance_score=draft.relevance,
                originality_score=draft.originality,
                engagement_score=draft.engagement,
                naturalness_score=draft.naturalness,
                rank_score=draft.rank_score,
                state="pending_review",
                is_initial=True,
            )
            session.add(comment_row)
            saved_comments.append(comment_row)
        work.processing_state = "ready"
        work.status_reason = None
    else:
        work.processing_state = "no_drafts"
        work.status_reason = "No generated drafts passed validation checks"

    if workspace_id is not None and saved_comments:
        await enqueue_alert(session, workspace_id, "drafts", video.id)
    await session.commit()

    if workspace_id is None and saved_comments:
        app_settings = await get_or_create_app_settings(session, workspace_id)
        if app_settings.auto_like_enabled or app_settings.auto_reply_enabled:
            account = (
                await session.execute(
                    select(OAuthAccount).where(OAuthAccount.workspace_id.is_(None)).limit(1)
                )
            ).scalar_one_or_none()
            if account is not None and account.publishing_enabled:
                if app_settings.auto_like_enabled:
                    try:
                        token = await get_valid_access_token(session, account)
                        await rate_video(token, video.youtube_video_id, rating="like")
                    except (OAuthError, YouTubeAPIError) as exc:
                        logger.warning(
                            "Auto-like failed for video %s: %s", video.youtube_video_id, exc
                        )

                if app_settings.auto_reply_enabled:
                    used = await count_daily_capacity_used(session, account.posting_channel_id)
                    if used < settings.daily_publish_limit:
                        best = max(
                            saved_comments,
                            key=lambda c: (c.relevance_score, c.rank_score, -c.id),
                        )
                        sched_now = datetime.now(UTC)
                        best.state = "scheduled"
                        best.approved_at = sched_now
                        best.approved_text = best.text
                        best.confirmed_text = best.text
                        best.posting_channel_id = account.posting_channel_id
                        best.posting_identity = account.posting_channel_name
                        best.due_at = sched_now + timedelta(
                            seconds=app_settings.publish_delay_seconds
                        )
                        best.last_error = None
                        await session.commit()

        await send_drafts_alert(
            channel_name=channel.display_name,
            video_title=title,
            youtube_video_id=video.youtube_video_id,
            drafts=[
                TelegramDraftItem(
                    comment_id=c.id,
                    tone=c.tone,
                    rank_score=c.rank_score,
                    text=c.text,
                )
                for c in saved_comments
            ],
        )
