import asyncio
import hmac
import re
from datetime import UTC, datetime, timedelta
from typing import Literal

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.db import async_session_factory
from app.models import (
    AppSettings,
    Comment,
    CommentReply,
    TelegramAlert,
    TelegramBinding,
    TelegramUpdate,
    Video,
    WorkspaceFollow,
)
from app.services.oauth import OAuthError, decrypt_token
from app.services.telegram import TelegramError, telegram_api

_RETRY_DELAYS = (timedelta(minutes=1), timedelta(minutes=5))
_DELIVERY_ERROR = "Telegram did not confirm an alert. Check that the bot is unblocked."
_REVIEW_DATA = re.compile(r"([ar]):([1-9][0-9]{0,9}):([0-9a-f]{24})")
REVIEW_LIFETIME = timedelta(days=2)


def _allows_alert(binding: TelegramBinding, kind: str) -> bool:
    return binding.draft_alerts if kind == "drafts" else binding.reply_alerts


async def is_workspace_automation_enabled(db: AsyncSession, workspace_id: int) -> bool:
    enabled = await db.scalar(
        select(AppSettings.automation_enabled).where(AppSettings.workspace_id == workspace_id)
    )
    return True if enabled is None else bool(enabled)


async def is_video_automation_enabled(
    db: AsyncSession, workspace_id: int, video_id: int
) -> bool:
    row = (
        await db.execute(
            select(WorkspaceFollow.automation_enabled, AppSettings.automation_enabled)
            .select_from(Video)
            .outerjoin(
                WorkspaceFollow,
                (WorkspaceFollow.workspace_id == workspace_id)
                & (WorkspaceFollow.channel_id == Video.channel_id),
            )
            .outerjoin(AppSettings, AppSettings.workspace_id == workspace_id)
            .where(Video.id == video_id)
        )
    ).one_or_none()
    if row is None:
        return await is_workspace_automation_enabled(db, workspace_id)
    channel_override, global_enabled = row
    if channel_override is not None:
        return bool(channel_override)
    return True if global_enabled is None else bool(global_enabled)


async def clear_pending_alerts(db: AsyncSession, workspace_id: int) -> None:
    """Clear pending alerts for channels inheriting global pause (preserving True overrides)."""
    kept_channels = select(WorkspaceFollow.channel_id).where(
        WorkspaceFollow.workspace_id == workspace_id,
        WorkspaceFollow.automation_enabled.is_(True),
    )
    kept_videos = select(Video.id).where(Video.channel_id.in_(kept_channels))
    kept_replies = (
        select(CommentReply.id)
        .join(Comment, Comment.id == CommentReply.comment_id)
        .where(Comment.workspace_id == workspace_id, Comment.video_id.in_(kept_videos))
    )
    await db.execute(
        delete(TelegramAlert).where(
            TelegramAlert.workspace_id == workspace_id,
            ~((TelegramAlert.kind == "drafts") & TelegramAlert.target_id.in_(kept_videos)),
            ~((TelegramAlert.kind == "reply") & TelegramAlert.target_id.in_(kept_replies)),
        )
    )


async def clear_pending_channel_alerts(
    db: AsyncSession, workspace_id: int, channel_id: int
) -> None:
    channel_videos = select(Video.id).where(Video.channel_id == channel_id)
    channel_replies = (
        select(CommentReply.id)
        .join(Comment, Comment.id == CommentReply.comment_id)
        .join(Video, Video.id == Comment.video_id)
        .where(Comment.workspace_id == workspace_id, Video.channel_id == channel_id)
    )
    await db.execute(
        delete(TelegramAlert).where(
            TelegramAlert.workspace_id == workspace_id,
            ((TelegramAlert.kind == "drafts") & TelegramAlert.target_id.in_(channel_videos))
            | ((TelegramAlert.kind == "reply") & TelegramAlert.target_id.in_(channel_replies)),
        )
    )


async def _resolve_alert_video_id(
    db: AsyncSession, workspace_id: int, kind: str, target_id: int
) -> int | None:
    if kind == "drafts":
        return target_id
    return await db.scalar(
        select(Comment.video_id)
        .join(CommentReply, CommentReply.comment_id == Comment.id)
        .where(Comment.workspace_id == workspace_id, CommentReply.id == target_id)
    )


async def enqueue_alert(
    db: AsyncSession, workspace_id: int, kind: Literal["drafts", "reply"], target_id: int
) -> None:
    # Read a snapshot without locking the binding inside the draft/reply transaction.
    # Delivery verifies the current binding again under lock before sending.
    video_id = await _resolve_alert_video_id(db, workspace_id, kind, target_id)
    if video_id is not None:
        if not await is_video_automation_enabled(db, workspace_id, video_id):
            return
    elif not await is_workspace_automation_enabled(db, workspace_id):
        return
    binding = await db.get(TelegramBinding, workspace_id)
    if (
        binding is None
        or binding.chat_id is None
        or binding.chat_confirmed_at is None
        or not _allows_alert(binding, kind)
    ):
        return
    now = datetime.now(UTC)
    await db.execute(
        insert(TelegramAlert)
        .values(
            workspace_id=workspace_id,
            kind=kind,
            target_id=target_id,
            webhook_id=binding.webhook_id,
            chat_id=binding.chat_id,
            chat_confirmed_at=binding.chat_confirmed_at,
            due_at=now,
            expires_at=now + timedelta(hours=1),
        )
        .on_conflict_do_nothing()
    )


async def record_update(db: AsyncSession, binding: TelegramBinding, update_id: int) -> bool:
    saved = await db.scalar(
        insert(TelegramUpdate)
        .values(
            workspace_id=binding.workspace_id, webhook_id=binding.webhook_id, update_id=update_id
        )
        .on_conflict_do_nothing()
        .returning(TelegramUpdate.update_id)
    )
    return saved is not None


def _review_data(binding: TelegramBinding, action: str, comment_id: int) -> str:
    key = binding.webhook_secret_digest.encode()
    accepted_at = binding.chat_confirmed_at.astimezone(UTC).isoformat()
    content = f"{binding.webhook_id}:{accepted_at}:{action}:{comment_id}"
    signature = hmac.digest(key, content.encode(), "sha256").hex()[:24]
    return f"{action}:{comment_id}:{signature}"


def parse_review_data(binding: TelegramBinding, data: str) -> tuple[str, int] | None:
    match = _REVIEW_DATA.fullmatch(data)
    if match is None:
        return None
    action, comment_id = match[1], int(match[2])
    if not hmac.compare_digest(data, _review_data(binding, action, comment_id)):
        return None
    return action, comment_id


async def _draft_alert(
    db: AsyncSession, alert: TelegramAlert, binding: TelegramBinding
) -> tuple[str, list[list[dict[str, str]]], int] | None:
    comments = (
        await db.scalars(
            select(Comment)
            .options(selectinload(Comment.video))
            .where(
                Comment.workspace_id == alert.workspace_id,
                Comment.video_id == alert.target_id,
                Comment.is_initial.is_(True),
                Comment.state.in_(("pending_review", "approved")),
            )
            .order_by(Comment.rank_score.desc(), Comment.id)
            .limit(5)
        )
    ).all()
    if not comments:
        return None
    video = comments[0].video
    title = (video.title or video.youtube_video_id)[:250]
    text = [f"Drafts ready for {title}"]
    buttons = []
    for number, comment in enumerate(comments, 1):
        excerpt = comment.text if len(comment.text) <= 450 else comment.text[:449] + "…"
        text.append(f"{number}. {excerpt}")
        if binding.review_callbacks_enabled and excerpt == comment.text:
            buttons.append(
                [
                    {
                        "text": f"{label} {number}",
                        "callback_data": _review_data(binding, action, comment.id),
                    }
                    for action, label in (("a", "Approve"), ("r", "Reject"))
                ]
            )
    return "\n\n".join(text), buttons, video.id


async def _reply_alert(
    db: AsyncSession, alert: TelegramAlert
) -> tuple[str, CommentReply, int] | None:
    row = (
        await db.execute(
            select(CommentReply, Video)
            .join(Comment, Comment.id == CommentReply.comment_id)
            .join(Video, Video.id == Comment.video_id)
            .where(Comment.workspace_id == alert.workspace_id, CommentReply.id == alert.target_id)
        )
    ).one_or_none()
    if row is None:
        return None
    reply, video = row
    title = (video.title or video.youtube_video_id)[:250]
    return (
        f"New reply on {title}\n\n{reply.author_display_name}: {reply.text[:1500]}",
        reply,
        video.id,
    )


async def _deliver_alert(key: tuple[int, str, int]) -> None:
    async with async_session_factory.begin() as db:
        binding = await db.get(TelegramBinding, key[0], with_for_update=True)
        alert = await db.get(TelegramAlert, key, with_for_update=True)
        now = datetime.now(UTC)
        if alert is None or alert.due_at > now:
            return
        if (
            binding is None
            or binding.webhook_id != alert.webhook_id
            or binding.chat_id != alert.chat_id
            or binding.chat_confirmed_at != alert.chat_confirmed_at
            or not _allows_alert(binding, alert.kind)
            or alert.expires_at <= now
        ):
            await db.delete(alert)
            return

        reply = None
        if alert.kind == "drafts":
            draft = await _draft_alert(db, alert, binding)
            if draft is None:
                await db.delete(alert)
                return
            text, buttons, video_id = draft
        else:
            result = await _reply_alert(db, alert)
            if result is None:
                await db.delete(alert)
                return
            text, reply, video_id = result
            buttons = []
        if not await is_video_automation_enabled(db, alert.workspace_id, video_id):
            await db.delete(alert)
            return
        queue_url = f"{get_settings().public_base_url.rstrip('/')}/queue?video={video_id}"
        buttons.append([{"text": "Open review queue", "url": queue_url}])
        try:
            async with asyncio.timeout(10):
                sent = await telegram_api(
                    decrypt_token(binding.encrypted_token),
                    "sendMessage",
                    {
                        "chat_id": alert.chat_id,
                        "text": text,
                        "link_preview_options": {"is_disabled": True},
                        "reply_markup": {"inline_keyboard": buttons},
                    },
                )
            if not isinstance(sent, dict) or type(sent.get("message_id")) is not int:
                raise TelegramError("Telegram did not confirm message delivery")
        except (OAuthError, TelegramError, TimeoutError):
            binding.last_error = _DELIVERY_ERROR
            alert.attempts += 1
            if alert.attempts <= len(_RETRY_DELAYS):
                alert.due_at = datetime.now(UTC) + _RETRY_DELAYS[alert.attempts - 1]
                return
        else:
            if binding.last_error == _DELIVERY_ERROR:
                binding.last_error = None
            if reply is not None:
                reply.notified_at = datetime.now(UTC)
        await db.delete(alert)


async def deliver_telegram_alerts() -> None:
    """Send a bounded batch. Each alert rechecks its destination in its own transaction."""
    now = datetime.now(UTC)
    async with async_session_factory.begin() as db:
        keys = (
            await db.execute(
                select(TelegramAlert.workspace_id, TelegramAlert.kind, TelegramAlert.target_id)
                .where(TelegramAlert.due_at <= now)
                .order_by(TelegramAlert.due_at, TelegramAlert.workspace_id, TelegramAlert.target_id)
                .limit(10)
            )
        ).all()
    for workspace_id, kind, target_id in keys:
        await _deliver_alert((workspace_id, kind, target_id))


async def prune_telegram_updates(db: AsyncSession, now: datetime) -> None:
    await db.execute(
        delete(TelegramUpdate).where(TelegramUpdate.received_at < now - timedelta(days=7))
    )
