import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.models import (
    Channel,
    Comment,
    OAuthAccount,
    User,
    Video,
    Workspace,
    WorkspaceFollow,
    WorkspaceVideo,
)
from app.services.app_settings import get_or_create_app_settings
from app.services.comment_checks import (
    VALID_TONES,
    ValidatedContext,
    ValidatedDraft,
    is_valid_tone_name,
    normalize_tone_name,
    resolve_tone_validation,
    validate_candidate,
    validate_context,
)
from app.services.limits import get_transcript_enabled, get_workspace_limits
from app.services.nebius import (
    NebiusError,
    NebiusOutputError,
    NebiusTransientError,
    generate_initial_drafts,
    has_sufficient_metadata,
    request_replacement_drafts,
)
from app.services.oauth import OAuthError, get_valid_access_token
from app.services.publishing import (
    active_source,
    count_daily_capacity_used,
    lock_posting_identity,
    lock_publish_scope,
    reserved_video,
)
from app.services.subscriptions import lock_channel
from app.services.telegram import TelegramDraftItem, send_drafts_alert
from app.services.transcript import fetch_video_transcript
from app.services.workspace_telegram import enqueue_alert
from app.services.workspace_videos import (
    eligible_follow,
    lock_video_state,
    resolve_effective_channel_settings,
)
from app.services.youtube import YouTubeAPIError, rate_video

logger = logging.getLogger(__name__)


async def _apply_post_generation_automation(
    session: AsyncSession,
    *,
    video_id: int,
    youtube_video_id: str,
    workspace_id: int | None,
    draft_snapshots: list[tuple[int, str, int, int, str]],
) -> bool:
    """Optionally auto-like the video and auto-schedule the top draft when enabled."""
    if not draft_snapshots:
        return False
    app_settings = await get_or_create_app_settings(session, workspace_id)
    auto_like_enabled = app_settings.auto_like_enabled
    publish_delay = app_settings.publish_delay_seconds

    if workspace_id is not None:
        owner_active = await session.scalar(
            select(User.is_active)
            .join(Workspace, Workspace.owner_user_id == User.id)
            .where(
                Workspace.id == workspace_id,
                Workspace.closed_at.is_(None),
                User.is_active.is_(True),
            )
        )
        if not owner_active:
            return False

    video_row = await session.scalar(
        select(Video).options(selectinload(Video.channel)).where(Video.id == video_id)
    )
    if video_row is None or not await active_source(session, video_row, workspace_id):
        return False

    source = (
        await session.get(WorkspaceFollow, (workspace_id, video_row.channel_id))
        if workspace_id is not None
        else video_row.channel
    )
    eff = resolve_effective_channel_settings(app_settings, source)
    auto_comment_enabled = eff.auto_reply_enabled
    if not eff.automation_enabled or not (auto_like_enabled or auto_comment_enabled):
        return False

    account = await session.scalar(
        select(OAuthAccount).where(OAuthAccount.workspace_id == workspace_id).limit(1)
    )
    if account is None or not account.publishing_enabled:
        return False

    if auto_like_enabled:
        try:
            token = await get_valid_access_token(
                session, account, workspace_id=workspace_id, commit=True
            )
            await rate_video(token, youtube_video_id, rating="like")
        except (OAuthError, YouTubeAPIError) as exc:
            logger.warning("Auto-like failed for video %s: %s", youtube_video_id, exc)

    if not auto_comment_enabled:
        return False

    await session.execute(
        select(func.pg_advisory_xact_lock(func.hashtext("global publish budget")))
    )
    await lock_publish_scope(session, workspace_id)
    if await lock_video_state(session, video_id, workspace_id) is None:
        await session.commit()
        return False

    account = await session.scalar(
        select(OAuthAccount).where(OAuthAccount.workspace_id == workspace_id).limit(1)
    )
    if account is None or not account.publishing_enabled:
        await session.commit()
        return False
    await lock_posting_identity(session, account.posting_channel_id)
    account = await session.scalar(
        select(OAuthAccount)
        .where(OAuthAccount.id == account.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if account is None or not account.publishing_enabled:
        await session.commit()
        return False

    video_row = await session.scalar(
        select(Video).options(selectinload(Video.channel)).where(Video.id == video_id)
    )
    if video_row is None or not await active_source(session, video_row, workspace_id):
        await session.commit()
        return False

    best_id, _, _, _, _ = max(
        draft_snapshots, key=lambda item: (item[2], item[3], -item[0])
    )
    best = await session.scalar(
        select(Comment)
        .where(Comment.id == best_id, Comment.workspace_id == workspace_id)
        .with_for_update()
    )
    if best is None or best.state != "pending_review":
        await session.commit()
        return False
    if await reserved_video(session, best, account.posting_channel_id):
        await session.commit()
        return False

    sched_now = datetime.now(UTC)
    due_at = sched_now + timedelta(seconds=publish_delay)
    platform, ws_limits = await get_workspace_limits(session, workspace_id)
    used = await count_daily_capacity_used(session, account.posting_channel_id, now_utc=due_at)
    global_used = await count_daily_capacity_used(session, None, now_utc=due_at)
    if used >= ws_limits.daily_publish_limit or global_used >= platform.global_daily_publish_limit:
        await session.commit()
        return False

    await session.execute(
        update(Comment)
        .where(
            Comment.workspace_id == workspace_id,
            Comment.video_id == video_id,
            Comment.id != best.id,
            Comment.state.in_(("pending_review", "approved")),
        )
        .values(state="superseded", approved_at=None, approved_text=None)
    )
    best.state = "scheduled"
    best.approved_at = sched_now
    best.approved_text = best.text
    best.confirmed_text = best.text
    best.publish_revision += 1
    best.posting_channel_id = account.posting_channel_id
    best.posting_identity = account.posting_channel_name
    best.posting_authorization_version = account.authorization_version
    best.due_at = due_at
    best.last_error = None
    await session.commit()
    return True


def _validate_batch(
    raw_comments: list,
    recent_texts: list[str],
    source_metadata_text: str,
    allowed_tones: set[str] | None = None,
    allow_custom_tones: bool = False,
) -> tuple[list[ValidatedDraft], list[tuple[str, list[str]]]]:
    accepted: list[ValidatedDraft] = []
    failed: list[tuple[str, list[str]]] = []
    seen_tones: set[str] = set()
    comparison_texts = list(recent_texts)

    for item in raw_comments:
        raw_type = item.get("type") if isinstance(item, dict) else None
        raw_tone = (
            raw_type
            if isinstance(raw_type, str) and raw_type.strip()
            else (item.get("tone") if isinstance(item, dict) else None)
        )
        tone = normalize_tone_name(raw_tone) if isinstance(raw_tone, str) else "unknown"
        if allowed_tones is not None and tone not in allowed_tones:
            continue
        if tone in seen_tones:
            continue

        draft, reasons = validate_candidate(
            item,
            existing_texts=comparison_texts,
            source_metadata_text=source_metadata_text,
            allowed_tones=allowed_tones,
            allow_custom_tones=allow_custom_tones,
        )
        if draft is not None:
            seen_tones.add(draft.tone)
            accepted.append(draft)
            comparison_texts.append(draft.text)
        else:
            if is_valid_tone_name(tone) and (
                (allowed_tones is not None and tone in allowed_tones)
                or (allowed_tones is None and (allow_custom_tones or tone in VALID_TONES))
            ):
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

    app_settings = await get_or_create_app_settings(session, workspace_id)
    if workspace_id is not None:
        source = await session.get(WorkspaceFollow, (workspace_id, video.channel_id))
    eff = resolve_effective_channel_settings(app_settings, source)
    if not eff.automation_enabled or (video.is_short and not eff.shorts_comments_enabled):
        if workspace_id is not None:
            work = await _lock_workspace_claim(session, video, workspace_id, claimed_at)
            if work is None:
                return
        work.processing_state = "skipped"
        work.status_reason = (
            eff.automation_disabled_reason
            if not eff.automation_enabled
            else eff.shorts_disabled_reason
        )
        work.last_error = None
        work.ready_at = now
        work.claimed_at = None
        work.next_retry_at = None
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
    if workspace_id is not None:
        await session.commit()
    transcript = ""
    if await get_transcript_enabled(session, workspace_id):
        transcript = await fetch_video_transcript(video.youtube_video_id)
    source_metadata_text = f"{title}\n{description}"
    target_count = max(1, min(5, app_settings.suggested_comment_count))
    if not has_sufficient_metadata(title, description) and not has_sufficient_metadata(
        title, transcript
    ):
        if workspace_id is not None:
            work = await _lock_workspace_claim(session, video, workspace_id, claimed_at)
            if work is None:
                return
        work.processing_state = "insufficient_context"
        work.status_reason = "Insufficient context"
        work.last_error = None
        work.ready_at = now
        work.claimed_at = None
        work.next_retry_at = None
        await session.commit()
        return
    if workspace_id is not None:
        await session.commit()

    allowed_tones, allow_custom_tones = resolve_tone_validation(
        eff.custom_tones, eff.custom_generation_prompt
    )
    error = None
    raw_output = {}
    try:
        gen_kwargs: dict[str, Any] = {
            "comment_language": app_settings.comment_language,
            "custom_prompt": eff.custom_generation_prompt,
        }
        if eff.custom_tones:
            gen_kwargs["custom_tones"] = eff.custom_tones
        if transcript:
            gen_kwargs["transcript"] = transcript
        if target_count < 5:
            gen_kwargs["max_suggestions"] = target_count
        raw_output = await generate_initial_drafts(
            title,
            category,
            description,
            **gen_kwargs,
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

    accepted, failed = _validate_batch(
        raw_comments,
        recent_texts=recent_texts,
        source_metadata_text=source_metadata_text,
        allowed_tones=allowed_tones,
        allow_custom_tones=allow_custom_tones,
    )
    if validated_context is None:
        if eff.custom_generation_prompt and accepted:
            fallback_topic = (title.strip() or "Video")[:200]
            validated_context = ValidatedContext(
                topic=fallback_topic,
                content_style=(category.strip() or "Video")[:100],
                key_points=[fallback_topic[:300]],
            )
        else:
            work.processing_state = "failed"
            work.status_reason = "Malformed model output: invalid context"
            work.last_error = work.status_reason
            work.claimed_at = None
            await session.commit()
            return

    # Batch invalid candidates into at most one replacement request only when fewer than
    # min(3, effective_target) valid drafts passed, avoiding a second round-trip for minor gaps.
    valid_failed = [
        (t, r)
        for t, r in failed
        if is_valid_tone_name(t)
        and (
            (allowed_tones is not None and t in allowed_tones)
            or (allowed_tones is None and (allow_custom_tones or t in VALID_TONES))
        )
    ]
    effective_target = (
        min(target_count, len(allowed_tones)) if allowed_tones is not None else target_count
    )
    min_acceptable = min(3, effective_target)
    if len(accepted) < min_acceptable and valid_failed and not work.replacement_used:
        work.replacement_used = True
        await session.commit()

        try:
            repl_kwargs: dict[str, Any] = {}
            if transcript:
                repl_kwargs["transcript"] = transcript
            if eff.custom_tones:
                repl_kwargs["custom_tones"] = eff.custom_tones
            repl_output = await request_replacement_drafts(
                title=title,
                category=category,
                description=description,
                failed_tones=valid_failed[: max(1, effective_target - len(accepted))],
                accepted_texts=[d.text for d in accepted],
                comment_language=app_settings.comment_language,
                custom_prompt=eff.custom_generation_prompt,
                **repl_kwargs,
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
                    allow_custom_tones=allow_custom_tones,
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
        accepted = accepted[:target_count]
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

    await session.flush()
    draft_snapshots = [
        (c.id, c.tone, c.rank_score, c.relevance_score, c.text) for c in saved_comments
    ]
    video_id_val = video.id
    yt_video_id_val = video.youtube_video_id
    channel_display_name = channel.display_name

    if workspace_id is not None and draft_snapshots:
        await enqueue_alert(session, workspace_id, "drafts", video_id_val)
    await session.commit()

    auto_scheduled = await _apply_post_generation_automation(
        session,
        video_id=video_id_val,
        youtube_video_id=yt_video_id_val,
        workspace_id=workspace_id,
        draft_snapshots=draft_snapshots,
    )

    if workspace_id is None and draft_snapshots and not auto_scheduled:
        legacy_eff = resolve_effective_channel_settings(
            await get_or_create_app_settings(session, None), channel
        )
        if legacy_eff.automation_enabled:
            await send_drafts_alert(
                channel_name=channel_display_name,
                video_title=title,
                youtube_video_id=yt_video_id_val,
                drafts=[
                    TelegramDraftItem(
                        tone=tone,
                        rank_score=rank_score,
                        text=text,
                    )
                    for _, tone, rank_score, _, text in draft_snapshots
                ],
            )
