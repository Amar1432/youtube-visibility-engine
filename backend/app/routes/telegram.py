import re
import secrets
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import legacy_owner_migrated
from app.config import get_settings
from app.db import get_db
from app.models import Comment, OAuthAccount, Video
from app.routes.comments import (
    perform_approve_comment,
    perform_publish_comment,
    perform_reject_comment,
)
from app.schemas import StatusResponse
from app.services.oauth import OAuthError, get_valid_access_token
from app.services.telegram import answer_callback_query, get_telegram_chat_ids, send_telegram_reply
from app.services.workspace_videos import legacy_video
from app.services.youtube import YouTubeAPIError, rate_video

router = APIRouter(tags=["telegram"])

_YT_URL_RE = re.compile(r"(?:v=|youtu\.be/)([A-Za-z0-9_-]{6,32})")
_YT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


def _extract_video_id(text: str) -> str | None:
    match = _YT_URL_RE.search(text)
    if match:
        return match.group(1)
    token = text.strip().split()[0] if text.strip() else ""
    if _YT_ID_RE.match(token):
        return token
    return None


async def _like_youtube_video(db: AsyncSession, youtube_video_id: str) -> str:
    account = (
        await db.execute(select(OAuthAccount).where(OAuthAccount.workspace_id.is_(None)).limit(1))
    ).scalar_one_or_none()
    if account is None:
        return "Connect a YouTube publishing account in Settings first."
    try:
        access_token = await get_valid_access_token(db, account)
        await rate_video(access_token, youtube_video_id, rating="like")
        return f"Liked video {youtube_video_id}."
    except (OAuthError, YouTubeAPIError) as exc:
        return f"Like failed: {exc}"


async def _create_and_schedule_custom_comment(
    db: AsyncSession,
    youtube_video_id: str,
    text: str,
) -> str:
    clean_text = " ".join(text.split())
    if not clean_text:
        return "Comment text cannot be empty."

    video = (
        await db.execute(
            select(Video)
            .where(Video.youtube_video_id == youtube_video_id, legacy_video())
            .with_for_update()
        )
    ).scalar_one_or_none()
    if video is None:
        return f"Video '{youtube_video_id}' not found in monitored videos."

    await db.execute(
        update(Comment)
        .where(
            Comment.workspace_id.is_(None),
            Comment.video_id == video.id,
            Comment.state == "approved",
        )
        .values(state="pending_review", approved_at=None)
    )

    now = datetime.now(UTC)
    custom_comment = Comment(
        video_id=video.id,
        tone="custom",
        text=clean_text,
        relevance_score=100,
        originality_score=100,
        engagement_score=100,
        naturalness_score=100,
        rank_score=100,
        state="approved",
        is_initial=False,
        approved_at=now,
    )
    db.add(custom_comment)
    await db.commit()
    await db.refresh(custom_comment)

    try:
        await perform_publish_comment(db, custom_comment.id, delay_seconds=30)
        return f"Custom comment approved & scheduled for {youtube_video_id} in 30s."
    except HTTPException as exc:
        return f"Custom comment saved as approved (publish skipped: {exc.detail})."


async def _handle_message(
    db: AsyncSession,
    message: dict,
    allowed_chats: set[str],
) -> StatusResponse:
    chat_id = str((message.get("chat") or {}).get("id") or "")
    from_id = str((message.get("from") or {}).get("id") or "")
    if chat_id not in allowed_chats and from_id not in allowed_chats:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Unauthorized chat")

    raw_text = str(message.get("text") or "").strip()
    if not raw_text.startswith("/"):
        return StatusResponse(status="ignored")

    reply_text = str((message.get("reply_to_message") or {}).get("text") or "")
    parts = raw_text.split(maxsplit=1)
    cmd = parts[0].split("@", 1)[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""

    if cmd == "/like":
        video_id = _extract_video_id(arg) or _extract_video_id(reply_text)
        if not video_id:
            await send_telegram_reply(
                chat_id,
                "Usage: /like <video_id_or_url> (or reply to an alert with /like)",
            )
            return StatusResponse(status="ignored")
        result_msg = await _like_youtube_video(db, video_id)
        await send_telegram_reply(chat_id, result_msg)
        return StatusResponse(status="ok")

    if cmd == "/comment":
        video_id: str | None = None
        comment_body = ""
        if arg:
            first_token, *rest = arg.split(maxsplit=1)
            candidate_vid = _extract_video_id(first_token)
            if candidate_vid and rest:
                video_id = candidate_vid
                comment_body = rest[0].strip()
            else:
                video_id = _extract_video_id(reply_text)
                comment_body = arg
        if not video_id or not comment_body:
            await send_telegram_reply(
                chat_id,
                "Usage: /comment <video_id_or_url> <text> "
                "(or reply to an alert with /comment <text>)",
            )
            return StatusResponse(status="ignored")
        result_msg = await _create_and_schedule_custom_comment(db, video_id, comment_body)
        await send_telegram_reply(chat_id, result_msg)
        return StatusResponse(status="ok")

    return StatusResponse(status="ignored")


@router.post("/telegram/webhook", response_model=StatusResponse)
async def telegram_webhook(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> StatusResponse:
    """Handle Telegram inline buttons and /like, /comment commands for the admin chat."""
    settings = get_settings()
    expected_secret = settings.telegram_webhook_secret.strip()
    if not expected_secret:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Telegram webhook is not configured",
        )

    provided_secret = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
    if not secrets.compare_digest(expected_secret, provided_secret):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid Telegram webhook secret",
        )

    if await legacy_owner_migrated(db):
        raise HTTPException(status_code=404, detail="Telegram webhook is not configured")

    payload = await request.json()
    if not isinstance(payload, dict):
        return StatusResponse(status="ignored")

    allowed_chats = set(get_telegram_chat_ids(settings.telegram_chat_id))
    if not allowed_chats:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Unauthorized chat")

    message = payload.get("message")
    if isinstance(message, dict):
        return await _handle_message(db, message, allowed_chats)

    callback = payload.get("callback_query")
    if not isinstance(callback, dict):
        return StatusResponse(status="ignored")

    callback_id = str(callback.get("id") or "")
    chat_id = str(((callback.get("message") or {}).get("chat") or {}).get("id") or "")
    from_id = str((callback.get("from") or {}).get("id") or "")

    if chat_id not in allowed_chats and from_id not in allowed_chats:
        if callback_id:
            await answer_callback_query(callback_id, "Unauthorized chat")
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Unauthorized chat")

    data = str(callback.get("data") or "")
    if ":" not in data:
        if callback_id:
            await answer_callback_query(callback_id, "Unsupported action")
        return StatusResponse(status="ignored")

    action, target = data.split(":", 1)
    if action == "like":
        msg = await _like_youtube_video(db, target.strip())
        if callback_id:
            await answer_callback_query(callback_id, msg)
        return StatusResponse(status="ok")

    try:
        comment_id = int(target)
    except ValueError:
        if callback_id:
            await answer_callback_query(callback_id, "Invalid comment ID")
        return StatusResponse(status="ignored")

    try:
        if action == "approve":
            comment = await perform_approve_comment(db, comment_id)
            try:
                comment = await perform_publish_comment(db, comment_id, delay_seconds=30)
                if callback_id:
                    await answer_callback_query(
                        callback_id,
                        f"Approved & scheduled ({comment.tone}) to publish in 30s.",
                    )
            except HTTPException as pub_exc:
                if callback_id:
                    await answer_callback_query(
                        callback_id,
                        f"Approved ({comment.tone}); publish skipped: {pub_exc.detail}",
                    )
        elif action == "reject":
            comment = await perform_reject_comment(db, comment_id)
            if callback_id:
                await answer_callback_query(callback_id, f"Rejected ({comment.tone}).")
        else:
            if callback_id:
                await answer_callback_query(callback_id, "Unknown action")
            return StatusResponse(status="ignored")
    except HTTPException as exc:
        if callback_id:
            await answer_callback_query(callback_id, str(exc.detail))
        return StatusResponse(status="error")

    return StatusResponse(status="ok")
