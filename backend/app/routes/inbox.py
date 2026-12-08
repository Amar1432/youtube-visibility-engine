from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.auth import WorkspaceRead, WorkspaceWrite
from app.db import get_db
from app.models import InboxComment, InboxReplyDraft, OAuthAccount
from app.schemas import (
    CommentEditRequest,
    InboxChannelStatus,
    InboxCommentResponse,
    InboxCustomDraftRequest,
    InboxGenerateDraftsRequest,
    InboxIgnoreRequest,
    InboxListResponse,
    InboxMarkIgnoredRequest,
    InboxMarkIgnoredResponse,
    InboxPublishPreviewResponse,
    InboxPublishReplyRequest,
    InboxReplyDraftResponse,
    InboxSummary,
    InboxSyncResponse,
    InboxThreadReplyItem,
    InboxVideoFilterItem,
)
from app.services.inbox import (
    build_inbox_publish_preview,
    compute_inbox_status,
    generate_inbox_reply_drafts,
    get_owned_inbox_comment,
    publish_inbox_reply,
    regenerate_inbox_reply_draft,
    sync_workspace_inbox,
)
from app.services.limits import get_workspace_limits
from app.services.publishing import count_daily_capacity_used

router = APIRouter(prefix="/inbox", tags=["inbox"])

_UNREPLIED_STATUSES = ("needs_reply", "draft_ready", "approved")
_LOCKED_DRAFT_STATES = ("posted", "superseded")


def _to_draft_response(d: InboxReplyDraft) -> InboxReplyDraftResponse:
    return InboxReplyDraftResponse(
        id=d.id,
        inbox_comment_id=d.inbox_comment_id,
        tone=d.tone,
        text=d.text,
        quality_score=d.quality_score,
        state=d.state,
        is_initial=d.is_initial,
        approved_at=d.approved_at,
        posted_at=d.posted_at,
        posting_channel_id=d.posting_channel_id,
        posting_identity=d.posting_identity,
        youtube_reply_id=d.youtube_reply_id,
        last_error=d.last_error,
        created_at=d.created_at,
    )


def _to_inbox_comment_response(c: InboxComment) -> InboxCommentResponse:
    raw_replies = c.thread_replies_json or []
    replies: list[InboxThreadReplyItem] = []
    for item in raw_replies:
        if not isinstance(item, dict):
            continue
        reply_id = str(item.get("youtube_reply_id") or "").strip()
        text = str(item.get("text") or "").strip()
        if not reply_id or not text:
            continue
        replies.append(
            InboxThreadReplyItem(
                youtube_reply_id=reply_id,
                author_display_name=str(item.get("author_display_name") or "YouTube user"),
                author_channel_id=item.get("author_channel_id"),
                text=text,
                published_at=item.get("published_at"),
            )
        )

    visible_drafts = [d for d in c.drafts if d.state not in ("superseded", "rejected")]
    visible_drafts.sort(
        key=lambda d: (
            0 if d.state == "posted" else 1 if d.state == "approved" else 2,
            -d.quality_score,
            d.id,
        )
    )
    return InboxCommentResponse(
        id=c.id,
        posting_channel_id=c.posting_channel_id,
        youtube_comment_id=c.youtube_comment_id,
        youtube_video_id=c.youtube_video_id,
        video_title=c.video_title,
        video_url=f"https://www.youtube.com/watch?v={c.youtube_video_id}",
        video_published_at=c.video_published_at,
        video_view_count=c.video_view_count,
        video_comment_count=c.video_comment_count,
        video_duration=c.video_duration,
        author_display_name=c.author_display_name,
        author_channel_id=c.author_channel_id,
        text=c.text,
        like_count=c.like_count,
        total_reply_count=c.total_reply_count,
        thread_replies=replies,
        published_at=c.published_at,
        intent=c.intent,
        status=c.status,
        drafts=[_to_draft_response(d) for d in visible_drafts],
        created_at=c.created_at,
    )


def _apply_inbox_filters(
    filters: list,
    *,
    video_id: str | None = None,
    status_filter: str | None = None,
    intent: str | None = None,
    q: str | None = None,
) -> None:
    if video_id and video_id != "all":
        filters.append(InboxComment.youtube_video_id == video_id)
    if status_filter and status_filter != "all":
        if status_filter == "needs_reply":
            filters.append(InboxComment.status.in_(_UNREPLIED_STATUSES))
        elif status_filter == "needs_draft":
            filters.append(InboxComment.status == "needs_reply")
        else:
            filters.append(InboxComment.status == status_filter)
    if intent and intent != "all":
        filters.append(InboxComment.intent == intent)
    if q and q.strip():
        needle = f"%{q.strip()}%"
        filters.append(
            or_(
                InboxComment.author_display_name.ilike(needle),
                InboxComment.text.ilike(needle),
                InboxComment.video_title.ilike(needle),
            )
        )


@router.get("", response_model=InboxListResponse)
async def list_inbox_comments(
    workspace_id: WorkspaceRead,
    db: Annotated[AsyncSession, Depends(get_db)],
    video_id: Annotated[str | None, Query(max_length=32)] = None,
    status_filter: Annotated[str | None, Query(alias="status", max_length=32)] = None,
    intent: Annotated[str | None, Query(max_length=32)] = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    sort: Annotated[Literal["newest", "oldest", "likes"], Query()] = "newest",
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> InboxListResponse:
    """List synced viewer comments on the workspace's own videos with filters and drafts."""
    counts_rows = (
        await db.execute(
            select(InboxComment.status, func.count())
            .where(InboxComment.workspace_id == workspace_id)
            .group_by(InboxComment.status)
        )
    ).all()
    counts = {row[0]: int(row[1]) for row in counts_rows}
    needs_reply = counts.get("needs_reply", 0)
    draft_ready = counts.get("draft_ready", 0)
    approved = counts.get("approved", 0)
    replied = counts.get("replied", 0)
    ignored = counts.get("ignored", 0)
    summary = InboxSummary(
        total=sum(counts.values()),
        unreplied_count=needs_reply + draft_ready + approved,
        needs_reply=needs_reply,
        draft_ready=draft_ready,
        approved=approved,
        replied=replied,
        ignored=ignored,
    )

    _, ws_limits = await get_workspace_limits(db, workspace_id)
    account = await db.scalar(
        select(OAuthAccount).where(OAuthAccount.workspace_id == workspace_id).limit(1)
    )
    if account is None:
        channel_status = InboxChannelStatus(
            connected=False,
            posting_channel_id=None,
            posting_channel_name=None,
            publishing_enabled=False,
            daily_publish_limit=ws_limits.daily_publish_limit,
            daily_used_count=0,
        )
    else:
        used = await count_daily_capacity_used(db, account.posting_channel_id)
        channel_status = InboxChannelStatus(
            connected=True,
            posting_channel_id=account.posting_channel_id,
            posting_channel_name=account.posting_channel_name,
            publishing_enabled=account.publishing_enabled,
            daily_publish_limit=ws_limits.daily_publish_limit,
            daily_used_count=used,
        )

    video_rows = (
        await db.execute(
            select(
                InboxComment.youtube_video_id,
                func.max(InboxComment.video_title),
                func.count(),
                func.max(func.coalesce(InboxComment.published_at, InboxComment.created_at)),
            )
            .where(InboxComment.workspace_id == workspace_id)
            .group_by(InboxComment.youtube_video_id)
            .order_by(
                func.max(func.coalesce(InboxComment.published_at, InboxComment.created_at)).desc()
            )
        )
    ).all()
    videos = [
        InboxVideoFilterItem(
            youtube_video_id=row[0],
            video_title=row[1],
            comment_count=int(row[2]),
        )
        for row in video_rows
    ]

    item_filters = [InboxComment.workspace_id == workspace_id]
    _apply_inbox_filters(
        item_filters,
        video_id=video_id,
        status_filter=status_filter,
        intent=intent,
        q=q,
    )

    order_clauses = (
        (InboxComment.published_at.asc().nullslast(), InboxComment.id.asc())
        if sort == "oldest"
        else (
            InboxComment.like_count.desc(),
            InboxComment.published_at.desc().nullslast(),
            InboxComment.id.desc(),
        )
        if sort == "likes"
        else (InboxComment.published_at.desc().nullslast(), InboxComment.id.desc())
    )

    items = (
        await db.scalars(
            select(InboxComment)
            .options(selectinload(InboxComment.drafts))
            .where(*item_filters)
            .order_by(*order_clauses)
            .limit(limit)
            .offset(offset)
        )
    ).all()

    return InboxListResponse(
        summary=summary,
        channel=channel_status,
        videos=videos,
        items=[_to_inbox_comment_response(c) for c in items],
    )


@router.post("/sync", response_model=InboxSyncResponse)
async def sync_inbox(
    workspace_id: WorkspaceWrite,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> InboxSyncResponse:
    """Sync latest viewer comments from the connected channel's own videos."""
    result = await sync_workspace_inbox(db, workspace_id)
    return InboxSyncResponse(**result)


@router.post("/mark-all-ignored", response_model=InboxMarkIgnoredResponse)
async def mark_all_ignored(
    payload: InboxMarkIgnoredRequest,
    workspace_id: WorkspaceWrite,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> InboxMarkIgnoredResponse:
    """Mark all currently unreplied viewer comments (optionally filtered) as ignored."""
    filters = [
        InboxComment.workspace_id == workspace_id,
        InboxComment.status.in_(_UNREPLIED_STATUSES),
    ]
    _apply_inbox_filters(
        filters,
        video_id=payload.video_id,
        intent=payload.intent,
        q=payload.q,
    )
    res = await db.execute(
        update(InboxComment).where(*filters).values(status="ignored").returning(InboxComment.id)
    )
    ignored_count = len(res.all())
    await db.commit()
    return InboxMarkIgnoredResponse(ignored_count=ignored_count)


@router.post("/comments/{comment_id}/ignore", response_model=InboxCommentResponse)
async def set_comment_ignored(
    comment_id: int,
    payload: InboxIgnoreRequest,
    workspace_id: WorkspaceWrite,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> InboxCommentResponse:
    """Mark a viewer comment ignored or restore it to active review status."""
    comment = await get_owned_inbox_comment(db, comment_id, workspace_id, for_update=True)
    if comment.status == "replied":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot ignore a comment that has already been replied to",
        )
    if payload.ignored:
        comment.status = "ignored"
    else:
        comment.status = compute_inbox_status(comment, force_unignore=True)
    await db.commit()
    refreshed = await get_owned_inbox_comment(db, comment_id, workspace_id)
    return _to_inbox_comment_response(refreshed)


@router.post("/comments/{comment_id}/generate-drafts", response_model=InboxCommentResponse)
async def generate_drafts(
    comment_id: int,
    payload: InboxGenerateDraftsRequest,
    workspace_id: WorkspaceWrite,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> InboxCommentResponse:
    """Generate AI reply alternatives for an inbox viewer comment."""
    comment = await generate_inbox_reply_drafts(
        db,
        comment_id,
        workspace_id=workspace_id,
        preferred_tone=payload.tone,
    )
    return _to_inbox_comment_response(comment)


@router.post(
    "/comments/{comment_id}/custom-draft",
    response_model=InboxCommentResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_custom_reply_draft(
    comment_id: int,
    payload: InboxCustomDraftRequest,
    workspace_id: WorkspaceWrite,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> InboxCommentResponse:
    """Save a custom reply as approved so it can be reviewed and published."""
    clean_text = " ".join(payload.text.split())
    if not clean_text:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Reply text cannot be empty",
        )

    comment = await get_owned_inbox_comment(db, comment_id, workspace_id, for_update=True)
    await db.execute(
        update(InboxReplyDraft)
        .where(
            InboxReplyDraft.workspace_id == workspace_id,
            InboxReplyDraft.inbox_comment_id == comment_id,
            InboxReplyDraft.state == "approved",
        )
        .values(state="superseded", approved_at=None, approved_text=None)
    )
    now = datetime.now(UTC)
    db.add(
        InboxReplyDraft(
            workspace_id=workspace_id,
            inbox_comment_id=comment_id,
            tone="custom",
            text=clean_text,
            quality_score=100,
            state="approved",
            is_initial=False,
            approved_at=now,
            approved_text=clean_text,
        )
    )
    await db.flush()
    await db.refresh(comment, attribute_names=["drafts"])
    comment.status = compute_inbox_status(comment, force_unignore=True)
    await db.commit()
    refreshed = await get_owned_inbox_comment(db, comment_id, workspace_id)
    return _to_inbox_comment_response(refreshed)


@router.get("/comments/{comment_id}/publish-preview", response_model=InboxPublishPreviewResponse)
async def preview_publish_reply(
    comment_id: int,
    response: Response,
    workspace_id: WorkspaceRead,
    db: Annotated[AsyncSession, Depends(get_db)],
    draft_id: Annotated[int | None, Query(ge=1)] = None,
    text: Annotated[str | None, Query(max_length=2000)] = None,
) -> InboxPublishPreviewResponse:
    """Show exact reply text, viewer comment, video, and channel before explicit publish."""
    preview = await build_inbox_publish_preview(
        db,
        comment_id=comment_id,
        workspace_id=workspace_id,
        draft_id=draft_id,
        text=text,
    )
    response.headers["Cache-Control"] = "no-store"
    return InboxPublishPreviewResponse(**preview)


@router.post("/comments/{comment_id}/publish-reply", response_model=InboxCommentResponse)
async def publish_reply(
    comment_id: int,
    payload: InboxPublishReplyRequest,
    workspace_id: WorkspaceWrite,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> InboxCommentResponse:
    """Publish a confirmed reply under a viewer comment on YouTube."""
    comment = await publish_inbox_reply(
        db,
        comment_id=comment_id,
        workspace_id=workspace_id,
        draft_id=payload.draft_id,
        text=payload.text,
        confirmation=payload.confirmation,
    )
    return _to_inbox_comment_response(comment)


async def _get_owned_draft(
    db: AsyncSession, draft_id: int, workspace_id: int | None
) -> tuple[InboxReplyDraft, InboxComment]:
    draft = await db.scalar(
        select(InboxReplyDraft)
        .where(InboxReplyDraft.id == draft_id, InboxReplyDraft.workspace_id == workspace_id)
        .with_for_update()
    )
    if draft is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Reply draft not found")
    comment = await get_owned_inbox_comment(
        db, draft.inbox_comment_id, workspace_id, for_update=True
    )
    return draft, comment


@router.post("/drafts/{draft_id}/approve", response_model=InboxCommentResponse)
async def approve_reply_draft(
    draft_id: int,
    workspace_id: WorkspaceWrite,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> InboxCommentResponse:
    """Approve an inbox reply draft for explicit publishing."""
    draft, comment = await _get_owned_draft(db, draft_id, workspace_id)
    if draft.state != "approved":
        if draft.state != "pending_review":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cannot approve reply draft in state '{draft.state}'",
            )
        await db.execute(
            update(InboxReplyDraft)
            .where(
                InboxReplyDraft.workspace_id == workspace_id,
                InboxReplyDraft.inbox_comment_id == comment.id,
                InboxReplyDraft.id != draft.id,
                InboxReplyDraft.state == "approved",
            )
            .values(state="superseded", approved_at=None, approved_text=None)
        )
        draft.state = "approved"
        draft.approved_at = datetime.now(UTC)
        draft.approved_text = draft.text
        await db.flush()
        await db.refresh(comment, attribute_names=["drafts"])
        comment.status = compute_inbox_status(comment, force_unignore=True)
        await db.commit()
    refreshed = await get_owned_inbox_comment(db, comment.id, workspace_id)
    return _to_inbox_comment_response(refreshed)


@router.patch("/drafts/{draft_id}", response_model=InboxCommentResponse)
async def edit_reply_draft(
    draft_id: int,
    payload: CommentEditRequest,
    workspace_id: WorkspaceWrite,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> InboxCommentResponse:
    """Update an inbox reply draft's text and reset prior approval."""
    draft, comment = await _get_owned_draft(db, draft_id, workspace_id)
    if draft.state in _LOCKED_DRAFT_STATES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot edit reply draft in state '{draft.state}'",
        )
    clean_text = " ".join(payload.text.split())
    if not clean_text:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Reply text cannot be empty",
        )
    draft.text = clean_text
    draft.state = "pending_review"
    draft.is_initial = False
    draft.approved_at = None
    draft.approved_text = None
    draft.last_error = None
    await db.flush()
    await db.refresh(comment, attribute_names=["drafts"])
    comment.status = compute_inbox_status(comment)
    await db.commit()
    refreshed = await get_owned_inbox_comment(db, comment.id, workspace_id)
    return _to_inbox_comment_response(refreshed)


@router.post("/drafts/{draft_id}/regenerate", response_model=InboxCommentResponse)
async def regenerate_reply_draft_route(
    draft_id: int,
    workspace_id: WorkspaceWrite,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> InboxCommentResponse:
    """Regenerate an individual inbox reply draft with AI."""
    comment = await regenerate_inbox_reply_draft(db, draft_id, workspace_id=workspace_id)
    return _to_inbox_comment_response(comment)


@router.post("/drafts/{draft_id}/reject", response_model=InboxCommentResponse)
async def reject_reply_draft(
    draft_id: int,
    workspace_id: WorkspaceWrite,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> InboxCommentResponse:
    """Reject a reply draft alternative."""
    draft, comment = await _get_owned_draft(db, draft_id, workspace_id)
    if draft.state in _LOCKED_DRAFT_STATES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot reject reply draft in state '{draft.state}'",
        )
    draft.state = "rejected"
    draft.approved_at = None
    draft.approved_text = None
    await db.flush()
    await db.refresh(comment, attribute_names=["drafts"])
    comment.status = compute_inbox_status(comment)
    await db.commit()
    refreshed = await get_owned_inbox_comment(db, comment.id, workspace_id)
    return _to_inbox_comment_response(refreshed)
