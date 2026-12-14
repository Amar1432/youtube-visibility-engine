from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import and_, func, inspect, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.auth import WorkspaceRead, WorkspaceWrite
from app.config import get_settings
from app.db import get_db
from app.models import (
    Channel,
    Comment,
    CommentReply,
    OAuthAccount,
    Video,
    WorkspaceFollow,
    WorkspaceVideo,
)
from app.routes.analytics import get_kolkata_period_bounds
from app.schemas import (
    CheckRepliesResponse,
    CommentEditRequest,
    CommentGroupResponse,
    CommentReplyCreateRequest,
    CommentReplyResponse,
    CommentReportItem,
    CommentReportResponse,
    CommentReportSummary,
    CommentResponse,
    CustomCommentCreate,
    PublishCommentRequest,
    PublishPreviewResponse,
    RecoverCommentRequest,
)
from app.services.app_settings import get_or_create_app_settings
from app.services.comment_checks import check_draft_text, validate_candidate
from app.services.limits import get_transcript_enabled, get_workspace_limits
from app.services.nebius import NebiusError, request_replacement_drafts
from app.services.oauth import OAuthError, get_valid_access_token
from app.services.publishing import (
    active_source,
    close_published_alternatives,
    count_daily_capacity_used,
    create_publish_confirmation,
    lock_posting_identity,
    lock_publish_scope,
    matches_publish_confirmation,
    reserved_video,
    reset_to_approved,
)
from app.services.replies import sync_comment_replies
from app.services.transcript import fetch_video_transcript
from app.services.workspace_videos import (
    generation_resumes_at,
    global_generation_used_today,
    lock_global_generation_budget,
    lock_video_state,
    lock_workspace,
    next_kolkata_midnight,
    record_generation_attempt,
    resolve_effective_channel_settings,
    select_video_rows,
)
from app.services.youtube import (
    YouTubePublishError,
    YouTubeUncertainError,
    post_comment_reply,
)

router = APIRouter(prefix="/comments", tags=["comments"])

_ACTIVE_QUEUE_STATES = (
    "pending_review",
    "approved",
    "scheduled",
    "publishing",
    "uncertain",
    "posted",
    "failed",
)
_LOCKED_STATES = ("posted", "publishing", "uncertain", "scheduled", "superseded")


def _to_reply_response(r: CommentReply) -> CommentReplyResponse:
    return CommentReplyResponse(
        id=r.id,
        comment_id=r.comment_id,
        youtube_reply_id=r.youtube_reply_id,
        author_display_name=r.author_display_name,
        author_channel_id=r.author_channel_id,
        text=r.text,
        published_at=r.published_at,
        created_at=r.created_at,
    )


def _to_comment_response(c: Comment) -> CommentResponse:
    replies = (
        [_to_reply_response(r) for r in c.replies] if "replies" not in inspect(c).unloaded else []
    )
    return CommentResponse(
        id=c.id,
        video_id=c.video_id,
        tone=c.tone,
        text=c.text,
        relevance_score=c.relevance_score,
        originality_score=c.originality_score,
        engagement_score=c.engagement_score,
        naturalness_score=c.naturalness_score,
        rank_score=c.rank_score,
        state=c.state,
        is_initial=c.is_initial,
        created_at=c.created_at,
        approved_at=c.approved_at,
        posting_identity=c.posting_identity,
        posting_channel_id=c.posting_channel_id,
        due_at=c.due_at,
        posted_at=c.posted_at,
        youtube_comment_id=c.youtube_comment_id,
        last_error=c.last_error,
        replies=replies,
    )


async def _get_comparison_texts(
    db: AsyncSession,
    video_id: int,
    exclude_comment_id: int | None = None,
    *,
    workspace_id: int | None,
) -> list[str]:
    settings = get_settings()
    sibling_stmt = select(Comment.text).where(
        Comment.workspace_id == workspace_id,
        Comment.video_id == video_id,
        Comment.state.in_(("pending_review", "approved", "scheduled", "publishing", "posted")),
    )
    if exclude_comment_id is not None:
        sibling_stmt = sibling_stmt.where(Comment.id != exclude_comment_id)
    siblings = list((await db.execute(sibling_stmt)).scalars())

    recent_stmt = (
        select(Comment.text)
        .where(Comment.workspace_id == workspace_id, Comment.video_id != video_id)
        .order_by(Comment.created_at.desc(), Comment.id.desc())
        .limit(settings.recent_comments_comparison_limit)
    )
    recent = list((await db.execute(recent_stmt)).scalars())
    return siblings + recent


@router.get("", response_model=list[CommentGroupResponse])
async def list_comment_groups(
    workspace_id: WorkspaceRead,
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    video_id: Annotated[int | None, Query(ge=1)] = None,
) -> list[CommentGroupResponse]:
    """List Approval Queue groups newest first with active alternatives sorted by score."""
    comment_filter = and_(
        Comment.workspace_id == workspace_id, Comment.state.in_(_ACTIVE_QUEUE_STATES)
    )
    state_model = Video if workspace_id is None else WorkspaceVideo
    stmt = (
        select_video_rows(workspace_id)
        .options(selectinload(Video.comments.and_(comment_filter)).selectinload(Comment.replies))
        .where(Video.comments.any(comment_filter))
    )
    if video_id is not None:
        stmt = stmt.where(Video.id == video_id)
    rows = await db.execute(
        stmt.order_by(state_model.detected_at.desc(), Video.id.desc())
        .limit(limit)
        .offset(offset)
    )

    groups: list[CommentGroupResponse] = []
    for v, work, label in rows:
        active_comments = list(v.comments)
        active_comments.sort(key=lambda c: (-c.rank_score, c.id))
        groups.append(
            CommentGroupResponse(
                video_id=v.id,
                youtube_video_id=v.youtube_video_id,
                video_url=f"https://www.youtube.com/watch?v={v.youtube_video_id}",
                title=v.title,
                description=v.description,
                channel_id=v.channel_id,
                youtube_channel_id=v.channel.youtube_channel_id,
                channel_name=label,
                published_at=v.published_at,
                view_count=v.view_count,
                is_short=v.is_short,
                detected_at=work.detected_at,
                ready_at=work.ready_at,
                processing_state=work.processing_state,
                context_json=work.context_json,
                comments=[_to_comment_response(c) for c in active_comments],
            )
        )
    return groups


@router.post("/clear")
async def clear_review_queue(
    workspace_id: WorkspaceWrite,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, int]:
    """Reject pending and approved drafts without changing sends or history."""
    await lock_publish_scope(db, workspace_id)
    video_ids = list((await db.scalars(
        select(Comment.video_id)
        .where(
            Comment.workspace_id == workspace_id,
            Comment.state.in_(("pending_review", "approved")),
        )
        .distinct()
        .order_by(Comment.video_id)
    )).all())
    cleared = 0
    for video_id in video_ids:
        work = await lock_video_state(db, video_id, workspace_id)
        if work is None:
            continue
        result = await db.execute(
            update(Comment)
            .where(
                Comment.workspace_id == workspace_id,
                Comment.video_id == video_id,
                Comment.state.in_(("pending_review", "approved")),
            )
            .values(state="rejected")
            .returning(Comment.id)
        )
        rejected = len(result.all())
        cleared += rejected
        if rejected and not await db.scalar(
            select(Comment.id).where(
                Comment.workspace_id == workspace_id,
                Comment.video_id == video_id,
                Comment.state.in_(_ACTIVE_QUEUE_STATES),
            ).limit(1)
        ):
            work.processing_state = "skipped"
            work.status_reason = "All draft alternatives rejected"
    await db.commit()
    return {"cleared": cleared}


@router.get("/report", response_model=CommentReportResponse)
async def comment_report(
    workspace_id: WorkspaceRead,
    db: Annotated[AsyncSession, Depends(get_db)],
    channel_id: Annotated[int | None, Query(ge=1)] = None,
    state: Annotated[str | None, Query(max_length=32)] = None,
    period: Annotated[Literal["all", "day", "week", "month"], Query()] = "all",
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> CommentReportResponse:
    """Return comment history and summary counts filtered by channel, state, and Kolkata period."""
    base_filters = [Comment.workspace_id == workspace_id]
    if channel_id is not None:
        base_filters.append(Video.channel_id == channel_id)
    if period != "all":
        start_utc, end_utc = get_kolkata_period_bounds(period)
        base_filters.append(Comment.created_at >= start_utc)
        base_filters.append(Comment.created_at < end_utc)

    counts_stmt = (
        select(Comment.state, func.count())
        .join(Video, Comment.video_id == Video.id)
        .where(*base_filters)
        .group_by(Comment.state)
    )
    state_counts = {row[0]: row[1] for row in (await db.execute(counts_stmt)).all()}

    item_filters = list(base_filters)
    if state:
        item_filters.append(Comment.state == state)

    if workspace_id is None:
        channel_names = (
            select(Comment, Channel.display_name).join(Comment.video).join(Video.channel)
        )
    else:
        channel_names = (
            select(Comment, WorkspaceFollow.display_name)
            .join(Comment.video)
            .join(
                WorkspaceFollow,
                and_(
                    WorkspaceFollow.channel_id == Video.channel_id,
                    WorkspaceFollow.workspace_id == workspace_id,
                ),
            )
        )
    rows = await db.execute(
        channel_names.options(selectinload(Comment.video), selectinload(Comment.replies))
        .where(*item_filters)
        .order_by(Comment.created_at.desc(), Comment.id.desc())
        .limit(limit)
        .offset(offset)
    )

    summary = CommentReportSummary(
        total=sum(state_counts.values()),
        pending_review=state_counts.get("pending_review", 0),
        approved=state_counts.get("approved", 0),
        scheduled=state_counts.get("scheduled", 0),
        posted=state_counts.get("posted", 0),
        rejected=state_counts.get("rejected", 0),
        failed=state_counts.get("failed", 0),
        uncertain=state_counts.get("uncertain", 0),
    )

    items = [
        CommentReportItem(
            id=c.id,
            video_id=c.video_id,
            youtube_video_id=c.video.youtube_video_id,
            video_title=c.video.title,
            video_url=f"https://www.youtube.com/watch?v={c.video.youtube_video_id}",
            channel_id=c.video.channel_id,
            channel_name=label,
            tone=c.tone,
            text=c.text,
            rank_score=c.rank_score,
            state=c.state,
            created_at=c.created_at,
            approved_at=c.approved_at,
            posted_at=c.posted_at,
            youtube_comment_id=c.youtube_comment_id,
            posting_channel_id=c.posting_channel_id,
            last_error=c.last_error,
            replies=[_to_reply_response(r) for r in c.replies],
        )
        for c, label in rows
    ]
    return CommentReportResponse(summary=summary, items=items)


_PUBLISH_ERROR_STATUS: dict[str, int] = {
    "auth_expired": status.HTTP_401_UNAUTHORIZED,
    "disabled_comments": status.HTTP_409_CONFLICT,
    "not_found": status.HTTP_404_NOT_FOUND,
    "quota_exceeded": status.HTTP_429_TOO_MANY_REQUESTS,
}


@router.post(
    "/{comment_id}/replies",
    response_model=CommentReplyResponse,
    status_code=status.HTTP_201_CREATED,
)
async def reply_to_comment_thread(
    comment_id: int,
    payload: CommentReplyCreateRequest,
    workspace_id: WorkspaceWrite,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> CommentReplyResponse:
    """Publish a reply under one of this workspace's posted YouTube comment threads."""
    clean_text = payload.text.strip()
    if not clean_text:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Reply text cannot be empty",
        )

    await lock_publish_scope(db, workspace_id)
    comment = await _get_owned_comment(db, comment_id, workspace_id)
    if comment.state != "posted" or not comment.youtube_comment_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Replies can only be posted on published comments with a YouTube ID",
        )

    account_query = select(OAuthAccount).where(OAuthAccount.workspace_id == workspace_id).limit(1)
    account = await db.scalar(account_query)
    if account is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Connect a YouTube publishing account in Settings first",
        )
    await lock_posting_identity(db, account.posting_channel_id)
    account = await db.scalar(
        account_query.with_for_update().execution_options(populate_existing=True)
    )
    if account is None or not account.publishing_enabled:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Enable YouTube publishing in Settings first",
        )

    parent_comment_id = comment.youtube_comment_id
    fallback_author_name = account.posting_channel_name
    fallback_author_channel_id = account.posting_channel_id

    try:
        access_token = await get_valid_access_token(
            db, account, workspace_id=workspace_id, commit=False
        )
    except OAuthError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    # Persist any refreshed OAuth token and release row locks before calling YouTube.
    await db.commit()

    try:
        reply_info = await post_comment_reply(
            access_token=access_token,
            parent_youtube_comment_id=parent_comment_id,
            text=clean_text,
        )
    except YouTubeUncertainError as exc:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail=f"{exc}. Refresh replies before retrying to avoid duplicate posts.",
        ) from exc
    except YouTubePublishError as exc:
        raise HTTPException(
            status_code=_PUBLISH_ERROR_STATUS.get(exc.category, status.HTTP_400_BAD_REQUEST),
            detail=str(exc),
        ) from exc

    published_at = reply_info.published_at or datetime.now(UTC)
    author_display_name = reply_info.author_display_name or fallback_author_name
    author_channel_id = reply_info.author_channel_id or fallback_author_channel_id
    saved = await db.scalar(
        insert(CommentReply)
        .values(
            comment_id=comment_id,
            youtube_reply_id=reply_info.youtube_reply_id,
            author_display_name=author_display_name,
            author_channel_id=author_channel_id,
            text=reply_info.text or clean_text,
            published_at=published_at,
        )
        .on_conflict_do_nothing(index_elements=[CommentReply.youtube_reply_id])
        .returning(CommentReply)
    )
    if saved is None:
        saved = await db.scalar(
            select(CommentReply).where(
                CommentReply.youtube_reply_id == reply_info.youtube_reply_id
            )
        )
    await db.commit()
    return _to_reply_response(saved)


@router.post("/check-replies", response_model=CheckRepliesResponse)
async def check_replies_now(
    workspace_id: WorkspaceWrite,
) -> CheckRepliesResponse:
    """Immediately poll YouTube for replies to recently posted comments."""
    result = await sync_comment_replies(force=True, workspace_id=workspace_id)
    return CheckRepliesResponse(**result)


async def _get_owned_comment(
    db: AsyncSession, comment_id: int, workspace_id: int | None
) -> Comment:
    comment = await db.scalar(
        select(Comment)
        .options(selectinload(Comment.video).selectinload(Video.channel))
        .where(Comment.id == comment_id, Comment.workspace_id == workspace_id)
    )
    if comment is None:
        raise HTTPException(status_code=404, detail="Comment not found")
    return comment


async def _lock_comment_video(
    db: AsyncSession, comment_id: int, workspace_id: int | None
) -> tuple[Comment, Video | WorkspaceVideo]:
    comment = await _get_owned_comment(db, comment_id, workspace_id)
    state = await lock_video_state(db, comment.video_id, workspace_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Video not found")
    await db.refresh(comment)
    return comment, state


@router.patch("/{comment_id}", response_model=CommentResponse)
async def edit_comment(
    comment_id: int,
    payload: CommentEditRequest,
    workspace_id: WorkspaceWrite,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> CommentResponse:
    """Save revised text as a new pending_review version, clearing prior approval."""
    comment, _ = await _lock_comment_video(db, comment_id, workspace_id)
    if comment.state in _LOCKED_STATES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot edit comment in state '{comment.state}'",
        )

    new_text = " ".join(payload.text.split())
    comparison_texts = await _get_comparison_texts(
        db, comment.video_id, exclude_comment_id=comment.id, workspace_id=workspace_id
    )
    source_meta = f"{comment.video.title or ''}\n{comment.video.description or ''}"
    reasons = check_draft_text(
        new_text,
        existing_texts=comparison_texts,
        source_metadata_text=source_meta,
    )
    if reasons:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="; ".join(reasons),
        )

    comment.state = "superseded"
    revised = Comment(
        workspace_id=workspace_id,
        video_id=comment.video_id,
        tone=comment.tone,
        text=new_text,
        relevance_score=comment.relevance_score,
        originality_score=comment.originality_score,
        engagement_score=comment.engagement_score,
        naturalness_score=comment.naturalness_score,
        rank_score=comment.rank_score,
        state="pending_review",
        is_initial=False,
        approved_at=None,
    )
    db.add(revised)
    await db.commit()
    await db.refresh(revised)
    return _to_comment_response(revised)


async def _discard_other_suggestions(
    db: AsyncSession, workspace_id: int | None, video_id: int, keep_comment_id: int
) -> None:
    """Discard remaining suggested comments for a video once one version is approved."""
    await db.execute(
        update(Comment)
        .where(
            Comment.workspace_id == workspace_id,
            Comment.video_id == video_id,
            Comment.id != keep_comment_id,
            Comment.state.in_(("pending_review", "approved")),
        )
        .values(state="superseded", approved_at=None, approved_text=None)
    )


async def perform_approve_comment(
    db: AsyncSession, comment_id: int, *, workspace_id: int | None = None, commit: bool = True
) -> Comment:
    """Approve one comment version for its video and discard other suggestions."""
    comment, _ = await _lock_comment_video(db, comment_id, workspace_id)

    if comment.state == "approved":
        return comment
    if comment.state != "pending_review":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot approve comment in state '{comment.state}'",
        )

    comparison_texts = await _get_comparison_texts(
        db, comment.video_id, exclude_comment_id=comment.id, workspace_id=workspace_id
    )
    source_meta = f"{comment.video.title or ''}\n{comment.video.description or ''}"
    reasons = check_draft_text(
        comment.text,
        existing_texts=comparison_texts,
        source_metadata_text=source_meta,
    )
    if reasons:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="; ".join(reasons),
        )

    await _discard_other_suggestions(db, workspace_id, comment.video_id, comment.id)

    comment.state = "approved"
    comment.approved_at = datetime.now(UTC)
    comment.approved_text = comment.text
    if commit:
        await db.commit()
        await db.refresh(comment)
    return comment


async def perform_reject_comment(
    db: AsyncSession, comment_id: int, *, workspace_id: int | None = None, commit: bool = True
) -> Comment:
    """Reject a draft alternative; skip the video if no active alternatives remain."""
    comment, work = await _lock_comment_video(db, comment_id, workspace_id)
    if comment.state in _LOCKED_STATES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot reject comment in state '{comment.state}'",
        )

    comment.state = "rejected"
    await db.flush()

    remaining = (
        await db.execute(
            select(Comment.id).where(
                Comment.workspace_id == workspace_id,
                Comment.video_id == comment.video_id,
                Comment.state.in_(("pending_review", "approved")),
            )
        )
    ).first()
    if remaining is None:
        work.processing_state = "skipped"
        work.status_reason = "All draft alternatives rejected"

    if commit:
        await db.commit()
        await db.refresh(comment)
    return comment


@router.post("/{comment_id}/approve", response_model=CommentResponse)
async def approve_comment(
    comment_id: int,
    workspace_id: WorkspaceWrite,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> CommentResponse:
    """Approve one comment version for its video, clearing any other unposted approval."""
    return _to_comment_response(
        await perform_approve_comment(db, comment_id, workspace_id=workspace_id)
    )


@router.post("/{comment_id}/reject", response_model=CommentResponse)
async def reject_comment(
    comment_id: int,
    workspace_id: WorkspaceWrite,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> CommentResponse:
    """Reject a draft alternative; skip the video if no active alternatives remain."""
    return _to_comment_response(
        await perform_reject_comment(db, comment_id, workspace_id=workspace_id)
    )


async def _lock_regeneration_target(
    db: AsyncSession, comment_id: int, workspace_id: int | None
) -> tuple[Comment, Channel | WorkspaceFollow]:
    comment, _ = await _lock_comment_video(db, comment_id, workspace_id)
    if comment.state in _LOCKED_STATES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot regenerate comment in state '{comment.state}'",
        )

    if workspace_id is None:
        return comment, comment.video.channel
    follow = await db.get(
        WorkspaceFollow, (workspace_id, comment.video.channel_id), populate_existing=True
    )
    if follow is None or not follow.is_active:
        raise HTTPException(status_code=409, detail="Source channel has been removed")
    return comment, follow


@router.post("/{comment_id}/regenerate", response_model=CommentResponse)
async def regenerate_comment(
    comment_id: int,
    workspace_id: WorkspaceWrite,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> CommentResponse:
    """Regenerate only the selected tone, retaining the original on failure."""
    if workspace_id is not None:
        await lock_global_generation_budget(db)
    comment, source = await _lock_regeneration_target(db, comment_id, workspace_id)
    app_settings = await get_or_create_app_settings(db, workspace_id)
    eff = resolve_effective_channel_settings(app_settings, source)
    if not eff.automation_enabled:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=eff.automation_disabled_reason,
        )
    if comment.video.is_short and not eff.shorts_comments_enabled:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=eff.shorts_disabled_reason,
        )
    if workspace_id is not None:
        # Commit the charge before the provider call so a failed attempt still counts.
        workspace = await lock_workspace(db, workspace_id)
        now = datetime.now(UTC)
        platform, ws_limits = await get_workspace_limits(db, workspace_id)
        resumes_at = generation_resumes_at(
            workspace, now, daily_limit=ws_limits.daily_generation_limit
        )
        if resumes_at is None and (
            await global_generation_used_today(db, now) >= platform.global_daily_generation_limit
        ):
            resumes_at = next_kolkata_midnight(now)
        if resumes_at is not None:
            raise HTTPException(
                status_code=429,
                detail="Daily draft generation limit reached. Try again after midnight IST.",
                headers={"Retry-After": str(int((resumes_at - now).total_seconds()) + 1)},
            )
        record_generation_attempt(workspace, now)
        await db.commit()
        comment, source = await _lock_regeneration_target(db, comment_id, workspace_id)
        app_settings = await get_or_create_app_settings(db, workspace_id)
        eff = resolve_effective_channel_settings(app_settings, source)

    video = comment.video
    comparison_texts = await _get_comparison_texts(
        db, comment.video_id, exclude_comment_id=comment.id, workspace_id=workspace_id
    )
    source_meta = f"{video.title or ''}\n{video.description or ''}"

    transcript = ""
    if await get_transcript_enabled(db, workspace_id):
        transcript = await fetch_video_transcript(video.youtube_video_id)
    transcript_kwargs = {"transcript": transcript} if transcript else {}
    repl_kwargs: dict = dict(transcript_kwargs)
    if eff.custom_tones:
        repl_kwargs["custom_tones"] = eff.custom_tones
    try:
        raw = await request_replacement_drafts(
            title=video.title or "",
            category=source.category or "",
            description=video.description or "",
            failed_tones=[(comment.tone, ["Admin requested a fresh alternative"])],
            accepted_texts=comparison_texts + [comment.text],
            comment_language=app_settings.comment_language,
            custom_prompt=eff.custom_generation_prompt,
            **repl_kwargs,
        )
    except NebiusError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Regeneration failed; original retained: {exc}",
        ) from exc

    raw_comments = raw.get("comments")
    if not isinstance(raw_comments, list) or not raw_comments:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Regeneration returned no candidate; original retained",
        )

    candidate_item = next(
        (
            item
            for item in raw_comments
            if isinstance(item, dict) and str(item.get("type", "")).strip().lower() == comment.tone
        ),
        None,
    )
    if candidate_item is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Regeneration did not match requested tone; original retained",
        )

    draft, reasons = validate_candidate(
        candidate_item,
        existing_texts=comparison_texts + [comment.text],
        source_metadata_text=source_meta,
        allowed_tones={comment.tone},
    )
    if draft is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Regenerated draft failed checks ({'; '.join(reasons)}); original retained",
        )

    comment.state = "superseded"
    new_comment = Comment(
        workspace_id=workspace_id,
        video_id=comment.video_id,
        tone=draft.tone,
        text=draft.text,
        relevance_score=draft.relevance,
        originality_score=draft.originality,
        engagement_score=draft.engagement,
        naturalness_score=draft.naturalness,
        rank_score=draft.rank_score,
        state="pending_review",
        is_initial=False,
        approved_at=None,
    )
    db.add(new_comment)
    await db.commit()
    await db.refresh(new_comment)
    return _to_comment_response(new_comment)


async def _publish_target(
    db: AsyncSession, comment_id: int, workspace_id: int | None, *, lock: bool
) -> tuple[Comment, OAuthAccount]:
    if lock:
        await lock_publish_scope(db, workspace_id)
        comment, _ = await _lock_comment_video(db, comment_id, workspace_id)
    else:
        comment = await _get_owned_comment(db, comment_id, workspace_id)

    account_query = select(OAuthAccount).where(OAuthAccount.workspace_id == workspace_id).limit(1)
    account = await db.scalar(account_query)
    if account is None:
        raise HTTPException(
            status_code=400, detail="Connect a YouTube publishing account in Settings first"
        )
    if lock:
        await lock_posting_identity(db, account.posting_channel_id)
        account = await db.scalar(
            account_query.with_for_update().execution_options(populate_existing=True)
        )
    if account is None or not account.publishing_enabled:
        raise HTTPException(status_code=400, detail="Enable YouTube publishing in Settings first")
    if not await active_source(db, comment.video, workspace_id):
        raise HTTPException(status_code=409, detail="Source channel has been removed")
    if (
        comment.state != "approved"
        or comment.approved_at is None
        or comment.approved_text != comment.text
    ):
        raise HTTPException(status_code=409, detail="Approve the current draft before publishing")
    if await reserved_video(db, comment, account.posting_channel_id):
        raise HTTPException(
            status_code=409,
            detail="A post or reservation already exists for this workspace or posting channel",
        )
    return comment, account


@router.get("/{comment_id}/publish-preview", response_model=PublishPreviewResponse)
async def preview_publish_comment(
    comment_id: int,
    response: Response,
    workspace_id: WorkspaceRead,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> PublishPreviewResponse:
    """Show the exact approved draft, video and posting identity before confirmation."""
    comment, account = await _publish_target(db, comment_id, workspace_id, lock=False)
    response.headers["Cache-Control"] = "no-store"
    return PublishPreviewResponse(
        confirmation=create_publish_confirmation(comment, account),
        text=comment.text,
        youtube_video_id=comment.video.youtube_video_id,
        video_title=comment.video.title,
        posting_channel_id=account.posting_channel_id,
        posting_channel_name=account.posting_channel_name,
    )


async def schedule_approved_comment(
    db: AsyncSession,
    comment_id: int,
    *,
    workspace_id: int | None,
    delay_seconds: int,
    confirmation: str | None = None,
    require_confirmation: bool = True,
    acquire_locks: bool = True,
    commit: bool = True,
) -> Comment:
    """Reserve daily publish capacity and schedule an approved comment for dispatch."""
    if acquire_locks:
        await db.execute(select(func.pg_advisory_xact_lock(func.hashtext("global publish budget"))))
    comment, account = await _publish_target(db, comment_id, workspace_id, lock=True)
    if require_confirmation and (
        not confirmation or not matches_publish_confirmation(confirmation, comment, account)
    ):
        raise HTTPException(
            status_code=409, detail="Publish confirmation changed or expired. Open Publish again."
        )
    due_at = datetime.now(UTC) + timedelta(seconds=delay_seconds)
    platform, ws_limits = await get_workspace_limits(db, workspace_id)
    used = await count_daily_capacity_used(db, account.posting_channel_id, now_utc=due_at)
    global_used = await count_daily_capacity_used(db, None, now_utc=due_at)
    if used >= ws_limits.daily_publish_limit or global_used >= platform.global_daily_publish_limit:
        raise HTTPException(
            status_code=429, detail="Daily publishing limit reached. Draft remains approved."
        )

    comment.state = "scheduled"
    comment.publish_revision += 1
    comment.confirmed_text = comment.text
    comment.posting_channel_id = account.posting_channel_id
    comment.posting_identity = account.posting_channel_name
    comment.posting_authorization_version = account.authorization_version
    comment.due_at = due_at
    comment.last_error = None
    if commit:
        await db.commit()
        await db.refresh(comment)
    return comment


@router.post("/{comment_id}/publish", response_model=CommentResponse)
async def publish_comment(
    comment_id: int,
    payload: PublishCommentRequest,
    workspace_id: WorkspaceWrite,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> CommentResponse:
    """Reserve capacity and schedule the exact version confirmed in the web queue."""
    comment = await schedule_approved_comment(
        db,
        comment_id,
        workspace_id=workspace_id,
        delay_seconds=payload.delay_seconds,
        confirmation=payload.confirmation,
        require_confirmation=True,
        commit=True,
    )
    return _to_comment_response(comment)


@router.post("/{comment_id}/cancel", response_model=CommentResponse)
async def cancel_scheduled_comment(
    comment_id: int,
    workspace_id: WorkspaceWrite,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> CommentResponse:
    """Withdraw a scheduled post before dispatch, returning it to approved."""
    await lock_publish_scope(db, workspace_id)
    comment, _ = await _lock_comment_video(db, comment_id, workspace_id)

    if comment.state != "scheduled":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Only a scheduled post can be cancelled (current state: '{comment.state}')",
        )

    if comment.in_flight_at is not None:
        raise HTTPException(
            status_code=409, detail="Verify this send on YouTube before clearing it"
        )
    reset_to_approved(comment)
    await db.commit()
    await db.refresh(comment)
    return _to_comment_response(comment)


@router.post("/{comment_id}/recover", response_model=CommentResponse)
async def recover_uncertain_comment(
    comment_id: int,
    payload: RecoverCommentRequest,
    workspace_id: WorkspaceWrite,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> CommentResponse:
    """Manually resolve an uncertain send after verifying on YouTube."""
    await lock_publish_scope(db, workspace_id)
    comment, _ = await _lock_comment_video(db, comment_id, workspace_id)

    if comment.state != "uncertain":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Only an uncertain send can be manually recovered (state: '{comment.state}')",
        )

    if comment.posting_channel_id:
        await lock_posting_identity(db, comment.posting_channel_id)
    if payload.outcome == "verified_posted":
        yt_id = (payload.youtube_comment_id or "").strip()
        if not yt_id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="youtube_comment_id is required when outcome is verified_posted",
            )
        comment.state = "posted"
        comment.youtube_comment_id = yt_id
        comment.posted_at = comment.in_flight_at or datetime.now(UTC)
        comment.last_error = None
        await close_published_alternatives(db, comment)
    elif payload.outcome == "confirmed_not_sent":
        reset_to_approved(comment, "Confirmed non-delivery. Confirm Publish again.")
        if workspace_id is None and (
            comment.approved_at is None or comment.approved_text != comment.text
        ):
            comment.state = "pending_review"
            comment.approved_at = None
            comment.approved_text = None
            comment.last_error = "Confirmed non-delivery. Review this draft before publishing."
    else:
        comment.last_error = "Inconclusive verification; send remains blocked"

    await db.commit()
    await db.refresh(comment)
    return _to_comment_response(comment)


@router.post("/custom", response_model=CommentResponse, status_code=status.HTTP_201_CREATED)
async def create_custom_comment(
    payload: CustomCommentCreate,
    workspace_id: WorkspaceWrite,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> CommentResponse:
    """Save an admin-authored custom comment as approved for a monitored video."""
    clean_text = " ".join(payload.text.split())
    if not clean_text:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Comment text cannot be empty",
        )

    video = await lock_video_state(db, payload.video_id, workspace_id)
    if video is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video not found")

    custom_comment = Comment(
        workspace_id=workspace_id,
        video_id=payload.video_id,
        tone="custom",
        text=clean_text,
        relevance_score=100,
        originality_score=100,
        engagement_score=100,
        naturalness_score=100,
        rank_score=100,
        state="approved",
        is_initial=False,
        approved_at=datetime.now(UTC),
        approved_text=clean_text,
    )
    db.add(custom_comment)
    await db.flush()
    await _discard_other_suggestions(db, workspace_id, payload.video_id, custom_comment.id)
    await db.commit()
    await db.refresh(custom_comment)
    return _to_comment_response(custom_comment)
