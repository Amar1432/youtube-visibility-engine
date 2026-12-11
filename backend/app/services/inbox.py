import re
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from fastapi import HTTPException, status
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.models import InboxComment, InboxReplyDraft, OAuthAccount
from app.security import token_digest
from app.services.app_settings import get_or_create_app_settings
from app.services.limits import get_workspace_limits
from app.services.nebius import NebiusError, generate_inbox_reply_candidates
from app.services.oauth import OAuthError, get_valid_access_token
from app.services.publishing import (
    count_daily_capacity_used,
    lock_posting_identity,
    lock_publish_scope,
)
from app.services.workspace_videos import (
    generation_resumes_at,
    global_generation_used_today,
    lock_global_generation_budget,
    lock_workspace,
    next_kolkata_midnight,
    record_generation_attempt,
)
from app.services.youtube import (
    YouTubeAPIError,
    YouTubePublishError,
    YouTubeTransientError,
    YouTubeUncertainError,
    fetch_channel_comment_threads,
    fetch_videos_metadata_batch,
    post_comment_reply,
)

VALID_INBOX_INTENTS = frozenset({"question", "feedback", "praise", "discussion"})
VALID_INBOX_TONES = ("helpful", "concise", "technical")
_URL_RE = re.compile(r"https?://\S+|www\.\S+", re.I)

_QUESTION_START_RE = re.compile(
    r"^(?:how|what|why|when|where|which|who|whom|can|could|would|should|does|do|did|is|are|will)\b",
    re.I,
)
_PRAISE_RE = re.compile(
    r"\b(?:thank(?:s| you)?|saved me|helpful|awesome|amazing|great|love this|"
    r"loved this|super clear|well explained|appreciate)\b",
    re.I,
)
_FEEDBACK_RE = re.compile(
    r"\b(?:would love|follow-up|followup|suggest|feature|issue|bug|"
    r"could you cover|next video|missing|improve|feedback)\b",
    re.I,
)

_PUBLISH_ERROR_STATUS: dict[str, int] = {
    "auth_expired": status.HTTP_401_UNAUTHORIZED,
    "disabled_comments": status.HTTP_409_CONFLICT,
    "not_found": status.HTTP_404_NOT_FOUND,
    "quota_exceeded": status.HTTP_429_TOO_MANY_REQUESTS,
}


def classify_comment_intent(text: str) -> str:
    """Classify a viewer comment into question, feedback, praise, or discussion."""
    stripped = text.strip()
    if "?" in stripped or _QUESTION_START_RE.search(stripped):
        return "question"
    if _FEEDBACK_RE.search(stripped):
        return "feedback"
    if _PRAISE_RE.search(stripped):
        return "praise"
    return "discussion"


def _serialize_thread_replies(replies: list[Any]) -> list[dict[str, Any]]:
    serialized: list[dict[str, Any]] = []
    for r in replies:
        published = r.published_at.isoformat() if r.published_at else None
        serialized.append(
            {
                "youtube_reply_id": r.youtube_reply_id,
                "author_display_name": r.author_display_name,
                "author_channel_id": r.author_channel_id,
                "text": r.text,
                "published_at": published,
            }
        )
    return serialized


def compute_inbox_status(
    comment: InboxComment,
    drafts: list[InboxReplyDraft] | None = None,
    *,
    force_unignore: bool = False,
) -> str:
    """Compute canonical inbox status from owner replies, drafts, and ignore state."""
    thread_replies = comment.thread_replies_json or []
    owner_replied_on_yt = any(
        isinstance(item, dict)
        and item.get("author_channel_id")
        and item.get("author_channel_id") == comment.posting_channel_id
        for item in thread_replies
    )
    active_drafts = list(drafts if drafts is not None else comment.drafts)
    if owner_replied_on_yt or any(d.state == "posted" for d in active_drafts):
        return "replied"
    if comment.status == "ignored" and not force_unignore:
        return "ignored"
    if any(d.state == "approved" for d in active_drafts):
        return "approved"
    if any(d.state in ("pending_review", "failed") for d in active_drafts):
        return "draft_ready"
    return "needs_reply"


async def get_owned_inbox_comment(
    db: AsyncSession, comment_id: int, workspace_id: int | None, *, for_update: bool = False
) -> InboxComment:
    stmt = (
        select(InboxComment)
        .options(selectinload(InboxComment.drafts))
        .where(InboxComment.id == comment_id, InboxComment.workspace_id == workspace_id)
    )
    if for_update:
        stmt = stmt.with_for_update(of=InboxComment).execution_options(populate_existing=True)
    comment = await db.scalar(stmt)
    if comment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Inbox comment not found")
    return comment


async def sync_workspace_inbox(
    db: AsyncSession, workspace_id: int | None, *, max_results: int = 50
) -> dict[str, int]:
    """Fetch recent viewer comments across the connected channel's own videos."""
    account = await db.scalar(
        select(OAuthAccount).where(OAuthAccount.workspace_id == workspace_id).limit(1)
    )
    if account is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Connect your YouTube channel in Settings before syncing Comment Inbox",
        )

    channel_id = account.posting_channel_id
    try:
        access_token = await get_valid_access_token(
            db, account, workspace_id=workspace_id, commit=True
        )
    except OAuthError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    try:
        threads = await fetch_channel_comment_threads(
            channel_id,
            access_token=access_token,
            max_results=max_results,
        )
        video_ids = [t.youtube_video_id for t in threads]
        video_map = await fetch_videos_metadata_batch(video_ids, access_token=access_token)
    except YouTubePublishError as exc:
        raise HTTPException(
            status_code=_PUBLISH_ERROR_STATUS.get(exc.category, status.HTTP_400_BAD_REQUEST),
            detail=str(exc),
        ) from exc
    except YouTubeTransientError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"YouTube temporarily unavailable: {exc}",
        ) from exc
    except YouTubeAPIError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    if not threads:
        return {"synced_comments": 0, "new_comments": 0, "updated_comments": 0}

    await lock_publish_scope(db, workspace_id)
    new_count = 0
    updated_count = 0

    yt_ids = [t.youtube_comment_id for t in threads]
    existing_rows = (
        await db.scalars(
            select(InboxComment)
            .options(selectinload(InboxComment.drafts))
            .where(
                InboxComment.workspace_id == workspace_id,
                InboxComment.youtube_comment_id.in_(yt_ids),
            )
            .with_for_update(of=InboxComment)
        )
    ).all()
    by_yt_id = {row.youtube_comment_id: row for row in existing_rows}

    for thread in threads:
        video_info = video_map.get(thread.youtube_video_id)
        serialized_replies = _serialize_thread_replies(thread.replies)
        existing = by_yt_id.get(thread.youtube_comment_id)

        if existing is None:
            intent = classify_comment_intent(thread.text)
            index_where = (
                InboxComment.workspace_id.is_not(None)
                if workspace_id is not None
                else InboxComment.workspace_id.is_(None)
            )
            index_elements = (
                [InboxComment.workspace_id, InboxComment.youtube_comment_id]
                if workspace_id is not None
                else [InboxComment.youtube_comment_id]
            )
            owner_replied = any(
                r.get("author_channel_id") == channel_id for r in serialized_replies
            )
            inserted = await db.scalar(
                insert(InboxComment)
                .values(
                    workspace_id=workspace_id,
                    posting_channel_id=channel_id,
                    youtube_comment_id=thread.youtube_comment_id,
                    youtube_video_id=thread.youtube_video_id,
                    video_title=video_info.title if video_info else None,
                    video_published_at=video_info.published_at if video_info else None,
                    video_view_count=video_info.view_count if video_info else None,
                    video_comment_count=video_info.comment_count if video_info else None,
                    video_duration=video_info.duration if video_info else None,
                    author_display_name=thread.author_display_name,
                    author_channel_id=thread.author_channel_id,
                    text=thread.text,
                    like_count=thread.like_count,
                    total_reply_count=thread.total_reply_count,
                    thread_replies_json=serialized_replies,
                    published_at=thread.published_at,
                    intent=intent,
                    status="replied" if owner_replied else "needs_reply",
                )
                .on_conflict_do_nothing(
                    index_elements=index_elements,
                    index_where=index_where,
                )
                .returning(InboxComment)
            )
            if inserted is not None:
                new_count += 1
                continue
            existing = await db.scalar(
                select(InboxComment)
                .options(selectinload(InboxComment.drafts))
                .where(
                    InboxComment.workspace_id == workspace_id,
                    InboxComment.youtube_comment_id == thread.youtube_comment_id,
                )
            )
            if existing is None:
                continue

        existing.posting_channel_id = channel_id
        existing.youtube_video_id = thread.youtube_video_id
        if video_info is not None:
            existing.video_title = video_info.title
            existing.video_published_at = video_info.published_at
            existing.video_view_count = video_info.view_count
            existing.video_comment_count = video_info.comment_count
            existing.video_duration = video_info.duration
        existing.author_display_name = thread.author_display_name
        existing.author_channel_id = thread.author_channel_id
        existing.text = thread.text
        existing.like_count = thread.like_count
        existing.total_reply_count = thread.total_reply_count
        existing.thread_replies_json = serialized_replies
        existing.published_at = thread.published_at
        existing.status = compute_inbox_status(existing)
        updated_count += 1

    await db.commit()
    return {
        "synced_comments": len(threads),
        "new_comments": new_count,
        "updated_comments": updated_count,
    }


def _clean_reply_text(text: str) -> str:
    return " ".join(text.split())


def _parse_ai_reply_candidates(
    raw: dict[str, Any],
    *,
    requested_tones: list[str],
    fallback_text: str,
) -> tuple[str | None, list[tuple[str, str, int]]]:
    raw_intent = str(raw.get("intent") or "").strip().lower()
    model_intent = raw_intent if raw_intent in VALID_INBOX_INTENTS else None

    raw_replies = raw.get("replies")
    if not isinstance(raw_replies, list):
        return model_intent, []

    parsed: list[tuple[str, str, int]] = []
    seen_texts: set[str] = set()
    for idx, item in enumerate(raw_replies):
        if not isinstance(item, dict):
            continue
        raw_tone = str(item.get("type") or "").strip().lower()
        tone = (
            raw_tone
            if raw_tone in VALID_INBOX_TONES
            else requested_tones[idx % len(requested_tones)]
        )
        text = _clean_reply_text(str(item.get("text") or ""))
        if not text or len(text) > 2000 or _URL_RE.search(text):
            continue
        if text.lower() == fallback_text.lower() or text.lower() in seen_texts:
            continue
        seen_texts.add(text.lower())

        raw_score = item.get("quality_score")
        if isinstance(raw_score, int) and not isinstance(raw_score, bool):
            score = max(0, min(100, raw_score))
        else:
            score = 86
        parsed.append((tone, text, score))
    return model_intent, parsed


async def _charge_generation_budget_if_needed(db: AsyncSession, workspace_id: int | None) -> None:
    app_settings = await get_or_create_app_settings(db, workspace_id)
    if not app_settings.automation_enabled:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Draft generation and alerts are paused in Settings",
        )
    if workspace_id is None:
        return
    await lock_global_generation_budget(db)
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
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Daily draft generation limit reached. Try again after midnight IST.",
            headers={"Retry-After": str(int((resumes_at - now).total_seconds()) + 1)},
        )
    record_generation_attempt(workspace, now)
    await db.commit()


async def generate_inbox_reply_drafts(
    db: AsyncSession,
    comment_id: int,
    *,
    workspace_id: int | None,
    preferred_tone: str = "helpful",
) -> InboxComment:
    """Generate AI reply alternatives for one viewer comment inside the inbox."""
    comment = await get_owned_inbox_comment(db, comment_id, workspace_id)
    if comment.status == "ignored":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Restore ignored comment before generating reply drafts",
        )

    await _charge_generation_budget_if_needed(db, workspace_id)

    comment = await get_owned_inbox_comment(db, comment_id, workspace_id)
    app_settings = await get_or_create_app_settings(db, workspace_id)
    requested_tones = list(dict.fromkeys([preferred_tone, *VALID_INBOX_TONES]))
    reply_snippets = [
        f"{r.get('author_display_name', 'Viewer')}: {r.get('text', '')}"
        for r in (comment.thread_replies_json or [])
        if isinstance(r, dict)
    ]
    existing_texts = [d.text for d in comment.drafts if d.state in ("approved", "posted")]

    try:
        raw = await generate_inbox_reply_candidates(
            video_title=comment.video_title or comment.youtube_video_id,
            comment_author=comment.author_display_name,
            comment_text=comment.text,
            thread_replies=reply_snippets,
            preferred_tone=preferred_tone,
            target_tones=requested_tones[:3],
            avoid_texts=existing_texts,
            comment_language=app_settings.comment_language,
        )
    except NebiusError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Reply generation failed: {exc}",
        ) from exc

    model_intent, candidates = _parse_ai_reply_candidates(
        raw,
        requested_tones=requested_tones[:3],
        fallback_text=comment.text,
    )
    if not candidates:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Model returned no usable reply drafts",
        )

    comment = await get_owned_inbox_comment(db, comment_id, workspace_id, for_update=True)
    if model_intent is not None:
        comment.intent = model_intent

    await db.execute(
        update(InboxReplyDraft)
        .where(
            InboxReplyDraft.workspace_id == workspace_id,
            InboxReplyDraft.inbox_comment_id == comment_id,
            InboxReplyDraft.state == "pending_review",
        )
        .values(state="superseded")
    )
    for tone, text, score in candidates:
        db.add(
            InboxReplyDraft(
                workspace_id=workspace_id,
                inbox_comment_id=comment_id,
                tone=tone,
                text=text,
                quality_score=score,
                state="pending_review",
                is_initial=True,
            )
        )
    await db.flush()
    await db.refresh(comment, attribute_names=["drafts"])
    comment.status = compute_inbox_status(comment)
    await db.commit()
    return await get_owned_inbox_comment(db, comment_id, workspace_id)


async def regenerate_inbox_reply_draft(
    db: AsyncSession,
    draft_id: int,
    *,
    workspace_id: int | None,
) -> InboxComment:
    """Regenerate a single inbox reply draft while keeping prior drafts if generation fails."""
    draft = await db.scalar(
        select(InboxReplyDraft)
        .options(selectinload(InboxReplyDraft.inbox_comment))
        .where(InboxReplyDraft.id == draft_id, InboxReplyDraft.workspace_id == workspace_id)
    )
    if draft is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Reply draft not found")
    if draft.state in ("posted", "superseded"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot regenerate reply draft in state '{draft.state}'",
        )

    comment_id = draft.inbox_comment_id
    tone = draft.tone if draft.tone in VALID_INBOX_TONES else "helpful"

    await _charge_generation_budget_if_needed(db, workspace_id)

    draft = await db.scalar(
        select(InboxReplyDraft)
        .options(selectinload(InboxReplyDraft.inbox_comment).selectinload(InboxComment.drafts))
        .where(InboxReplyDraft.id == draft_id, InboxReplyDraft.workspace_id == workspace_id)
    )
    if draft is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Reply draft not found")
    comment = draft.inbox_comment
    app_settings = await get_or_create_app_settings(db, workspace_id)

    try:
        raw = await generate_inbox_reply_candidates(
            video_title=comment.video_title or comment.youtube_video_id,
            comment_author=comment.author_display_name,
            comment_text=comment.text,
            preferred_tone=tone,
            target_tones=[tone],
            avoid_texts=[draft.text],
            comment_language=app_settings.comment_language,
        )
    except NebiusError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Regeneration failed; original retained: {exc}",
        ) from exc

    _, candidates = _parse_ai_reply_candidates(
        raw,
        requested_tones=[tone],
        fallback_text=draft.text,
    )
    if not candidates:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Regeneration returned no usable reply draft; original retained",
        )

    comment = await get_owned_inbox_comment(db, comment_id, workspace_id, for_update=True)
    locked_draft = await db.scalar(
        select(InboxReplyDraft)
        .where(InboxReplyDraft.id == draft_id, InboxReplyDraft.workspace_id == workspace_id)
        .with_for_update()
    )
    if locked_draft is None or locked_draft.state in ("posted", "superseded"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Reply draft state changed before replacement could be saved",
        )
    locked_draft.state = "superseded"
    chosen_tone, chosen_text, score = candidates[0]
    db.add(
        InboxReplyDraft(
            workspace_id=workspace_id,
            inbox_comment_id=comment_id,
            tone=chosen_tone,
            text=chosen_text,
            quality_score=score,
            state="pending_review",
            is_initial=False,
        )
    )
    await db.flush()
    await db.refresh(comment, attribute_names=["drafts"])
    comment.status = compute_inbox_status(comment)
    await db.commit()
    return await get_owned_inbox_comment(db, comment_id, workspace_id)


def _inbox_confirmation_claims(
    *,
    workspace_id: int | None,
    inbox_comment_id: int,
    draft_id: int | None,
    text: str,
    account: OAuthAccount,
) -> dict[str, Any]:
    return {
        "type": "inbox_reply_confirmation",
        "workspace": workspace_id,
        "inbox_comment": inbox_comment_id,
        "draft": draft_id,
        "text": token_digest(_clean_reply_text(text)),
        "channel": account.posting_channel_id,
        "authorization": str(account.authorization_version),
    }


def create_inbox_publish_confirmation(
    *,
    workspace_id: int | None,
    inbox_comment_id: int,
    draft_id: int | None,
    text: str,
    account: OAuthAccount,
) -> str:
    settings = get_settings()
    claims = _inbox_confirmation_claims(
        workspace_id=workspace_id,
        inbox_comment_id=inbox_comment_id,
        draft_id=draft_id,
        text=text,
        account=account,
    )
    claims["exp"] = datetime.now(UTC) + timedelta(minutes=5)
    return jwt.encode(claims, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def matches_inbox_publish_confirmation(
    token: str,
    *,
    workspace_id: int | None,
    inbox_comment_id: int,
    draft_id: int | None,
    text: str,
    account: OAuthAccount,
) -> bool:
    settings = get_settings()
    try:
        claims = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["exp"]},
        )
    except jwt.PyJWTError:
        return False
    expected = _inbox_confirmation_claims(
        workspace_id=workspace_id,
        inbox_comment_id=inbox_comment_id,
        draft_id=draft_id,
        text=text,
        account=account,
    )
    return all(claims.get(k) == v for k, v in expected.items())


async def build_inbox_publish_preview(
    db: AsyncSession,
    *,
    comment_id: int,
    workspace_id: int | None,
    draft_id: int | None = None,
    text: str | None = None,
) -> dict[str, Any]:
    comment = await get_owned_inbox_comment(db, comment_id, workspace_id)
    account = await db.scalar(
        select(OAuthAccount).where(OAuthAccount.workspace_id == workspace_id).limit(1)
    )
    if account is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Connect a YouTube publishing account in Settings first",
        )
    if not account.publishing_enabled:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Enable YouTube publishing in Settings first",
        )

    reply_text: str
    resolved_draft_id: int | None = None
    if draft_id is not None:
        draft = next((d for d in comment.drafts if d.id == draft_id), None)
        if draft is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Reply draft not found"
            )
        if draft.state != "approved":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Approve the current reply draft before publishing",
            )
        reply_text = draft.text
        resolved_draft_id = draft.id
    else:
        reply_text = _clean_reply_text(text or "")
        if not reply_text:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Reply text cannot be empty",
            )

    return {
        "confirmation": create_inbox_publish_confirmation(
            workspace_id=workspace_id,
            inbox_comment_id=comment.id,
            draft_id=resolved_draft_id,
            text=reply_text,
            account=account,
        ),
        "inbox_comment_id": comment.id,
        "draft_id": resolved_draft_id,
        "text": reply_text,
        "author_display_name": comment.author_display_name,
        "youtube_video_id": comment.youtube_video_id,
        "video_title": comment.video_title,
        "posting_channel_id": account.posting_channel_id,
        "posting_channel_name": account.posting_channel_name,
    }


async def publish_inbox_reply(
    db: AsyncSession,
    *,
    comment_id: int,
    workspace_id: int | None,
    draft_id: int | None,
    text: str | None,
    confirmation: str,
) -> InboxComment:
    """Verify explicit confirmation and publish a reply under a viewer comment on YouTube."""
    await db.execute(select(func.pg_advisory_xact_lock(func.hashtext("global publish budget"))))
    await lock_publish_scope(db, workspace_id)

    comment = await get_owned_inbox_comment(db, comment_id, workspace_id, for_update=True)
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

    draft: InboxReplyDraft | None = None
    if draft_id is not None:
        draft = next((d for d in comment.drafts if d.id == draft_id), None)
        if draft is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Reply draft not found"
            )
        if draft.state != "approved":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Approve the current reply draft before publishing",
            )
        reply_text = draft.text
    else:
        reply_text = _clean_reply_text(text or "")
        if not reply_text:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Reply text cannot be empty",
            )

    if not matches_inbox_publish_confirmation(
        confirmation,
        workspace_id=workspace_id,
        inbox_comment_id=comment.id,
        draft_id=draft.id if draft else None,
        text=reply_text,
        account=account,
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Publish confirmation changed or expired. Open Publish Reply again.",
        )

    platform, ws_limits = await get_workspace_limits(db, workspace_id)
    used = await count_daily_capacity_used(db, account.posting_channel_id)
    global_used = await count_daily_capacity_used(db, None)
    if used >= ws_limits.daily_publish_limit or global_used >= platform.global_daily_publish_limit:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Daily publishing limit reached.",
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

    # Commit any refreshed token and release DB locks before contacting YouTube.
    await db.commit()

    try:
        reply_info = await post_comment_reply(
            access_token=access_token,
            parent_youtube_comment_id=parent_comment_id,
            text=reply_text,
        )
    except YouTubeUncertainError as exc:
        if draft_id is not None:
            draft_row = await db.get(InboxReplyDraft, draft_id)
            if draft_row is not None and draft_row.workspace_id == workspace_id:
                draft_row.last_error = (
                    f"{exc}. Sync Comments before retrying to avoid duplicate replies."
                )
                await db.commit()
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail=f"{exc}. Sync Comments before retrying to avoid duplicate replies.",
        ) from exc
    except YouTubePublishError as exc:
        if draft_id is not None:
            draft_row = await db.get(InboxReplyDraft, draft_id)
            if draft_row is not None and draft_row.workspace_id == workspace_id:
                draft_row.state = "failed"
                draft_row.last_error = str(exc)
                await db.commit()
        raise HTTPException(
            status_code=_PUBLISH_ERROR_STATUS.get(exc.category, status.HTTP_400_BAD_REQUEST),
            detail=str(exc),
        ) from exc

    now = datetime.now(UTC)
    published_at = reply_info.published_at or now
    author_display_name = reply_info.author_display_name or fallback_author_name
    author_channel_id = reply_info.author_channel_id or fallback_author_channel_id
    saved_text = reply_info.text or reply_text

    comment = await get_owned_inbox_comment(db, comment_id, workspace_id, for_update=True)
    if draft_id is not None:
        target_draft = next((d for d in comment.drafts if d.id == draft_id), None)
    else:
        target_draft = None

    if target_draft is None:
        target_draft = InboxReplyDraft(
            workspace_id=workspace_id,
            inbox_comment_id=comment.id,
            tone="custom",
            text=saved_text,
            quality_score=100,
            is_initial=False,
            approved_at=now,
            approved_text=saved_text,
        )
        db.add(target_draft)
        await db.flush()

    target_draft.state = "posted"
    target_draft.text = saved_text
    target_draft.posted_at = published_at
    target_draft.posting_channel_id = fallback_author_channel_id
    target_draft.posting_identity = fallback_author_name
    target_draft.youtube_reply_id = reply_info.youtube_reply_id
    target_draft.last_error = None

    await db.execute(
        update(InboxReplyDraft)
        .where(
            InboxReplyDraft.workspace_id == workspace_id,
            InboxReplyDraft.inbox_comment_id == comment.id,
            InboxReplyDraft.id != target_draft.id,
            InboxReplyDraft.state.in_(("pending_review", "approved")),
        )
        .values(state="superseded")
    )

    existing_replies = list(comment.thread_replies_json or [])
    if not any(
        isinstance(item, dict) and item.get("youtube_reply_id") == reply_info.youtube_reply_id
        for item in existing_replies
    ):
        existing_replies.append(
            {
                "youtube_reply_id": reply_info.youtube_reply_id,
                "author_display_name": author_display_name,
                "author_channel_id": author_channel_id,
                "text": saved_text,
                "published_at": published_at.isoformat(),
            }
        )
        comment.total_reply_count = max(comment.total_reply_count + 1, len(existing_replies))
    comment.thread_replies_json = existing_replies
    comment.status = "replied"
    await db.commit()
    return await get_owned_inbox_comment(db, comment_id, workspace_id)
