import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.models import Channel, Comment, OAuthAccount, Video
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
from app.services.telegram import TelegramDraftItem, send_drafts_alert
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


async def generate_drafts_for_video(session: AsyncSession, video_id: int) -> None:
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
    if not channel.is_active:
        video.processing_state = "skipped"
        video.status_reason = "Source channel removed"
        video.claimed_at = None
        await session.commit()
        return

    # Idempotency: if initial drafts already exist, never generate another initial set.
    existing_initial_count = await session.scalar(
        select(func.count())
        .select_from(Comment)
        .where(
            Comment.workspace_id.is_(None),
            Comment.video_id == video.id,
            Comment.is_initial.is_(True),
        )
    )
    if existing_initial_count and existing_initial_count > 0:
        video.processing_state = "ready"
        video.claimed_at = None
        video.ready_at = video.ready_at or now
        await session.commit()
        return

    recent_texts = list(
        (
            await session.execute(
                select(Comment.text)
                .where(Comment.workspace_id.is_(None))
                .order_by(Comment.created_at.desc(), Comment.id.desc())
                .limit(settings.recent_comments_comparison_limit)
            )
        ).scalars()
    )

    title = video.title or ""
    description = video.description or ""
    category = channel.category or ""
    source_metadata_text = f"{title}\n{description}"
    app_settings = await get_or_create_app_settings(session)

    try:
        raw_output = await generate_initial_drafts(
            title,
            category,
            description,
            comment_language=app_settings.comment_language,
            custom_prompt=app_settings.custom_generation_prompt,
        )
    except NebiusTransientError as exc:
        video.retry_count += 1
        video.last_error = str(exc)
        video.claimed_at = None
        if video.retry_count > settings.video_max_retries:
            video.processing_state = "failed"
            video.status_reason = "Exceeded retry limit generating comment drafts"
            video.next_retry_at = None
        else:
            delay = min(3600, settings.video_retry_base_seconds * (2 ** (video.retry_count - 1)))
            video.processing_state = "eligible"
            video.next_retry_at = now + timedelta(seconds=delay)
        await session.commit()
        return
    except (NebiusOutputError, NebiusError) as exc:
        video.processing_state = "failed"
        video.status_reason = str(exc)
        video.last_error = str(exc)
        video.claimed_at = None
        video.next_retry_at = None
        await session.commit()
        return

    raw_comments = raw_output.get("comments")
    if not isinstance(raw_comments, list):
        video.processing_state = "failed"
        video.status_reason = "Malformed model output: comments must be a list"
        video.last_error = video.status_reason
        video.claimed_at = None
        await session.commit()
        return

    validated_context = validate_context(raw_output.get("context"))
    if len(raw_comments) == 0:
        if validated_context is not None:
            video.context_json = validated_context.to_dict()
        video.processing_state = "insufficient_context"
        video.status_reason = "Insufficient context"
        video.last_error = None
        video.ready_at = datetime.now(UTC)
        video.claimed_at = None
        await session.commit()
        return

    if validated_context is None:
        video.processing_state = "failed"
        video.status_reason = "Malformed model output: invalid context"
        video.last_error = video.status_reason
        video.claimed_at = None
        await session.commit()
        return

    accepted, failed = _validate_batch(
        raw_comments,
        recent_texts=recent_texts,
        source_metadata_text=source_metadata_text,
    )

    # Batch invalid candidates into at most one replacement request.
    valid_failed = [(t, r) for t, r in failed if t in VALID_TONES]
    if valid_failed and not video.replacement_used:
        video.replacement_used = True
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

    # Recheck source activity right before persisting drafts/outcomes.
    is_still_active = await session.scalar(
        select(Channel.is_active).where(Channel.id == video.channel_id)
    )
    if not is_still_active:
        video.processing_state = "skipped"
        video.status_reason = "Source channel removed"
        video.claimed_at = None
        await session.commit()
        return

    video.context_json = validated_context.to_dict()
    video.claimed_at = None
    video.next_retry_at = None
    video.last_error = None
    video.ready_at = datetime.now(UTC)

    saved_comments: list[Comment] = []
    if accepted:
        accepted.sort(key=lambda d: d.rank_score, reverse=True)
        for draft in accepted:
            comment_row = Comment(
                video_id=video.id,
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
        video.processing_state = "ready"
        video.status_reason = None
    else:
        video.processing_state = "no_drafts"
        video.status_reason = "No generated drafts passed validation checks"

    await session.commit()

    if saved_comments:
        app_settings = await get_or_create_app_settings(session)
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
