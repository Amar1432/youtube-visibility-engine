from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.auth import get_current_user, require_admin_write
from app.config import get_settings
from app.db import get_db
from app.models import Comment, User, Video
from app.schemas import CommentEditRequest, CommentGroupResponse, CommentResponse
from app.services.comment_checks import check_draft_text, validate_candidate
from app.services.nebius import NebiusError, request_replacement_drafts

router = APIRouter(prefix="/comments", tags=["comments"])

_ACTIVE_QUEUE_STATES = ("pending_review", "approved", "scheduled", "publishing", "posted", "failed")
_LOCKED_STATES = ("posted", "publishing", "scheduled", "superseded")


def _to_comment_response(c: Comment) -> CommentResponse:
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
        due_at=c.due_at,
        posted_at=c.posted_at,
        youtube_comment_id=c.youtube_comment_id,
        last_error=c.last_error,
    )


async def _get_comparison_texts(
    db: AsyncSession,
    video_id: int,
    exclude_comment_id: int | None = None,
) -> list[str]:
    settings = get_settings()
    sibling_stmt = select(Comment.text).where(
        Comment.video_id == video_id,
        Comment.state.in_(("pending_review", "approved", "scheduled", "publishing", "posted")),
    )
    if exclude_comment_id is not None:
        sibling_stmt = sibling_stmt.where(Comment.id != exclude_comment_id)
    siblings = list((await db.execute(sibling_stmt)).scalars())

    recent_stmt = (
        select(Comment.text)
        .where(Comment.video_id != video_id)
        .order_by(Comment.created_at.desc(), Comment.id.desc())
        .limit(settings.recent_comments_comparison_limit)
    )
    recent = list((await db.execute(recent_stmt)).scalars())
    return siblings + recent


@router.get("", response_model=list[CommentGroupResponse])
async def list_comment_groups(
    _: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[CommentGroupResponse]:
    """List Approval Queue groups newest first with active alternatives sorted by score."""
    video_stmt = (
        select(Video)
        .options(selectinload(Video.channel), selectinload(Video.comments))
        .where(
            Video.comments.any(Comment.state.in_(_ACTIVE_QUEUE_STATES)),
        )
        .order_by(Video.detected_at.desc(), Video.id.desc())
        .limit(limit)
        .offset(offset)
    )
    videos = (await db.execute(video_stmt)).scalars().all()

    groups: list[CommentGroupResponse] = []
    for v in videos:
        active_comments = [c for c in v.comments if c.state in _ACTIVE_QUEUE_STATES]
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
                channel_name=v.channel.display_name,
                published_at=v.published_at,
                view_count=v.view_count,
                detected_at=v.detected_at,
                ready_at=v.ready_at,
                processing_state=v.processing_state,
                context_json=v.context_json,
                comments=[_to_comment_response(c) for c in active_comments],
            )
        )
    return groups


@router.patch("/{comment_id}", response_model=CommentResponse)
async def edit_comment(
    comment_id: int,
    payload: CommentEditRequest,
    _: Annotated[User, Depends(require_admin_write)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> CommentResponse:
    """Save revised text as a new pending_review version, clearing prior approval."""
    comment = (
        await db.execute(
            select(Comment).options(selectinload(Comment.video)).where(Comment.id == comment_id)
        )
    ).scalar_one_or_none()
    if comment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Comment not found")
    if comment.state in _LOCKED_STATES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot edit comment in state '{comment.state}'",
        )

    new_text = " ".join(payload.text.split())
    comparison_texts = await _get_comparison_texts(
        db, comment.video_id, exclude_comment_id=comment.id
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


@router.post("/{comment_id}/approve", response_model=CommentResponse)
async def approve_comment(
    comment_id: int,
    _: Annotated[User, Depends(require_admin_write)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> CommentResponse:
    """Approve one comment version for its video, clearing any other unposted approval."""
    comment = (
        await db.execute(
            select(Comment).options(selectinload(Comment.video)).where(Comment.id == comment_id)
        )
    ).scalar_one_or_none()
    if comment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Comment not found")

    # Lock parent video row to serialize concurrent approval decisions.
    await db.execute(select(Video).where(Video.id == comment.video_id).with_for_update())

    if comment.state == "approved":
        return _to_comment_response(comment)
    if comment.state != "pending_review":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot approve comment in state '{comment.state}'",
        )

    comparison_texts = await _get_comparison_texts(
        db, comment.video_id, exclude_comment_id=comment.id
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

    await db.execute(
        update(Comment)
        .where(
            Comment.video_id == comment.video_id,
            Comment.id != comment.id,
            Comment.state == "approved",
        )
        .values(state="pending_review", approved_at=None)
    )

    comment.state = "approved"
    comment.approved_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(comment)
    return _to_comment_response(comment)


@router.post("/{comment_id}/reject", response_model=CommentResponse)
async def reject_comment(
    comment_id: int,
    _: Annotated[User, Depends(require_admin_write)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> CommentResponse:
    """Reject a draft alternative; skip the video if no active alternatives remain."""
    comment = (
        await db.execute(
            select(Comment).options(selectinload(Comment.video)).where(Comment.id == comment_id)
        )
    ).scalar_one_or_none()
    if comment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Comment not found")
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
                Comment.video_id == comment.video_id,
                Comment.state.in_(("pending_review", "approved")),
            )
        )
    ).first()
    if remaining is None:
        comment.video.processing_state = "skipped"
        comment.video.status_reason = "All draft alternatives rejected"

    await db.commit()
    await db.refresh(comment)
    return _to_comment_response(comment)


@router.post("/{comment_id}/regenerate", response_model=CommentResponse)
async def regenerate_comment(
    comment_id: int,
    _: Annotated[User, Depends(require_admin_write)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> CommentResponse:
    """Regenerate only the selected tone, retaining the original on failure."""
    comment = (
        await db.execute(
            select(Comment)
            .options(selectinload(Comment.video).selectinload(Video.channel))
            .where(Comment.id == comment_id)
        )
    ).scalar_one_or_none()
    if comment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Comment not found")
    if comment.state in _LOCKED_STATES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot regenerate comment in state '{comment.state}'",
        )

    video = comment.video
    comparison_texts = await _get_comparison_texts(
        db, comment.video_id, exclude_comment_id=comment.id
    )
    source_meta = f"{video.title or ''}\n{video.description or ''}"

    try:
        raw = await request_replacement_drafts(
            title=video.title or "",
            category=video.channel.category or "",
            description=video.description or "",
            failed_tones=[(comment.tone, ["Admin requested a fresh alternative"])],
            accepted_texts=comparison_texts + [comment.text],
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
            if isinstance(item, dict)
            and str(item.get("type", "")).strip().lower() == comment.tone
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
    )
    if draft is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Regenerated draft failed checks ({'; '.join(reasons)}); original retained",
        )

    comment.state = "superseded"
    new_comment = Comment(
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
