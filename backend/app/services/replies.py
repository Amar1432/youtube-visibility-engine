import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import exists, func, literal, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import selectinload

from app.auth import legacy_owner_migrated
from app.db import async_session_factory
from app.models import AppSettings, Comment, CommentReply, User, Video, Workspace
from app.services.app_settings import get_or_create_app_settings
from app.services.telegram import send_reply_alert
from app.services.workspace_telegram import enqueue_alert
from app.services.youtube import YouTubeAPIError, fetch_comment_replies

logger = logging.getLogger(__name__)


def _recently_posted(cutoff: datetime):
    return (
        (Comment.state == "posted")
        & Comment.youtube_comment_id.is_not(None)
        & (func.coalesce(Comment.posted_at, Comment.created_at) >= cutoff)
    )


async def poll_workspace_replies() -> None:
    """Poll due workspaces independently of the private install's scheduler settings."""
    now = datetime.now(UTC)
    cutoff = now - timedelta(days=30)
    async with async_session_factory() as session:
        due = (
            await session.scalars(
                select(Workspace.id)
                .join(User, User.id == Workspace.owner_user_id)
                .outerjoin(AppSettings)
                .where(
                    User.is_active.is_(True),
                    Workspace.closed_at.is_(None),
                    func.coalesce(AppSettings.automation_enabled, True),
                    func.coalesce(AppSettings.reply_polling_enabled, True),
                    (AppSettings.last_reply_poll_at.is_(None))
                    | (
                        AppSettings.last_reply_poll_at
                        + AppSettings.reply_check_interval_seconds * literal(timedelta(seconds=1))
                        <= now
                    ),
                    exists().where(Comment.workspace_id == Workspace.id, _recently_posted(cutoff)),
                )
                .order_by(AppSettings.last_reply_poll_at.asc().nullsfirst(), Workspace.id)
                .limit(100)
            )
        ).all()

    for workspace_id in due:
        async with async_session_factory.begin() as session:
            app_settings = await get_or_create_app_settings(session, workspace_id)
            app_settings = await session.scalar(
                select(AppSettings)
                .where(AppSettings.id == app_settings.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            interval = timedelta(seconds=app_settings.reply_check_interval_seconds)
            if (
                not app_settings.automation_enabled
                or not app_settings.reply_polling_enabled
                or (
                    app_settings.last_reply_poll_at is not None
                    and app_settings.last_reply_poll_at + interval > now
                )
            ):
                continue
            app_settings.last_reply_poll_at = now
        await sync_comment_replies(workspace_id=workspace_id)


async def sync_comment_replies(
    *, force: bool = False, workspace_id: int | None = None
) -> dict[str, int]:
    """Poll YouTube for replies to recently posted comments and notify on new ones."""
    now = datetime.now(UTC)
    cutoff = now - timedelta(days=30)

    async with async_session_factory() as session:
        if workspace_id is None and not force and await legacy_owner_migrated(session):
            return {"checked_comments": 0, "new_replies": 0}
        app_settings = await get_or_create_app_settings(session, workspace_id)
        if not force and (
            not app_settings.automation_enabled or not app_settings.reply_polling_enabled
        ):
            return {"checked_comments": 0, "new_replies": 0}
        alerts_enabled = app_settings.automation_enabled
        stmt = (
            select(Comment)
            .options(selectinload(Comment.video).selectinload(Video.channel))
            .where(
                Comment.workspace_id == workspace_id,
                _recently_posted(cutoff),
            )
            .order_by(Comment.id.desc())
            .limit(200)
        )
        comments = (await session.execute(stmt)).scalars().all()
        if not comments:
            return {"checked_comments": 0, "new_replies": 0}

        by_yt_id: dict[str, Comment] = {}
        for c in comments:
            if c.youtube_comment_id:
                by_yt_id[c.youtube_comment_id] = c

        try:
            fetched = await fetch_comment_replies(list(by_yt_id.keys()))
        except YouTubeAPIError as exc:
            logger.warning("Failed to fetch YouTube comment replies: %s", exc)
            return {"checked_comments": len(by_yt_id), "new_replies": 0}

        new_replies: list[tuple[Comment, CommentReply]] = []
        for yt_comment_id, reply_infos in fetched.items():
            comment = by_yt_id.get(yt_comment_id)
            if comment is None:
                continue
            for info in reply_infos:
                reply_row = await session.scalar(
                    insert(CommentReply)
                    .values(
                        comment_id=comment.id,
                        youtube_reply_id=info.youtube_reply_id,
                        author_display_name=info.author_display_name,
                        author_channel_id=info.author_channel_id,
                        text=info.text,
                        published_at=info.published_at,
                    )
                    .on_conflict_do_nothing(index_elements=[CommentReply.youtube_reply_id])
                    .returning(CommentReply)
                )
                if reply_row is not None:
                    new_replies.append((comment, reply_row))

        if not new_replies:
            return {"checked_comments": len(by_yt_id), "new_replies": 0}

        if not alerts_enabled:
            await session.commit()
            return {"checked_comments": len(by_yt_id), "new_replies": len(new_replies)}

        for comment, reply_row in new_replies:
            is_self_reply = bool(
                reply_row.author_channel_id
                and comment.posting_channel_id
                and reply_row.author_channel_id == comment.posting_channel_id
            )
            if is_self_reply:
                continue
            if workspace_id is not None:
                await enqueue_alert(session, workspace_id, "reply", reply_row.id)
                continue
            sent = await send_reply_alert(
                channel_name=comment.video.channel.display_name,
                video_title=comment.video.title or comment.video.youtube_video_id,
                youtube_video_id=comment.video.youtube_video_id,
                original_comment=comment.confirmed_text or comment.text,
                author_name=reply_row.author_display_name,
                reply_text=reply_row.text,
                youtube_reply_id=reply_row.youtube_reply_id,
            )
            if sent:
                reply_row.notified_at = now

        await session.commit()
        return {"checked_comments": len(by_yt_id), "new_replies": len(new_replies)}
