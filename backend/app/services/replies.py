import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.auth import legacy_owner_migrated
from app.db import async_session_factory
from app.models import Comment, CommentReply, Video
from app.services.app_settings import get_or_create_app_settings
from app.services.telegram import send_reply_alert
from app.services.youtube import YouTubeAPIError, fetch_comment_replies

logger = logging.getLogger(__name__)


async def sync_comment_replies(
    *, force: bool = False, workspace_id: int | None = None
) -> dict[str, int]:
    """Poll YouTube for replies to recently posted comments and notify on new ones."""
    now = datetime.now(UTC)
    cutoff = now - timedelta(days=30)

    async with async_session_factory() as session:
        if not force:
            if workspace_id is None and await legacy_owner_migrated(session):
                return {"checked_comments": 0, "new_replies": 0}
            app_settings = await get_or_create_app_settings(session, workspace_id)
            if not app_settings.reply_polling_enabled:
                return {"checked_comments": 0, "new_replies": 0}
        stmt = (
            select(Comment)
            .options(selectinload(Comment.video).selectinload(Video.channel))
            .where(
                Comment.workspace_id == workspace_id,
                Comment.state == "posted",
                Comment.youtube_comment_id.is_not(None),
                (Comment.posted_at >= cutoff)
                | ((Comment.posted_at.is_(None)) & (Comment.created_at >= cutoff)),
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

        all_reply_ids = [
            info.youtube_reply_id for reply_list in fetched.values() for info in reply_list
        ]
        if not all_reply_ids:
            return {"checked_comments": len(by_yt_id), "new_replies": 0}

        existing_ids = set(
            (
                await session.execute(
                    select(CommentReply.youtube_reply_id).where(
                        CommentReply.youtube_reply_id.in_(all_reply_ids)
                    )
                )
            ).scalars()
        )

        new_replies: list[tuple[Comment, CommentReply]] = []
        for yt_comment_id, reply_infos in fetched.items():
            comment = by_yt_id.get(yt_comment_id)
            if comment is None:
                continue
            for info in reply_infos:
                if info.youtube_reply_id in existing_ids:
                    continue
                existing_ids.add(info.youtube_reply_id)
                reply_row = CommentReply(
                    comment_id=comment.id,
                    youtube_reply_id=info.youtube_reply_id,
                    author_display_name=info.author_display_name,
                    author_channel_id=info.author_channel_id,
                    text=info.text,
                    published_at=info.published_at,
                )
                session.add(reply_row)
                new_replies.append((comment, reply_row))

        if not new_replies:
            return {"checked_comments": len(by_yt_id), "new_replies": 0}

        await session.flush()

        for comment, reply_row in new_replies:
            is_self_reply = bool(
                reply_row.author_channel_id
                and comment.posting_channel_id
                and reply_row.author_channel_id == comment.posting_channel_id
            )
            if is_self_reply or workspace_id is not None:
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
