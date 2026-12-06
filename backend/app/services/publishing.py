from datetime import UTC, datetime

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.models import Comment, OAuthAccount, Video
from app.routes.analytics import get_kolkata_period_bounds
from app.services.comment_checks import check_draft_text
from app.services.oauth import OAuthError, get_valid_access_token
from app.services.youtube import YouTubePublishError, YouTubeUncertainError, post_top_level_comment

_CAPACITY_STATES = ("posted", "scheduled", "publishing", "uncertain")


async def count_daily_capacity_used(
    db: AsyncSession,
    posting_channel_id: str,
    now_utc: datetime | None = None,
    exclude_comment_id: int | None = None,
    *,
    workspace_id: int | None = None,
) -> int:
    """Count posted + reserved/in-flight comments for a posting account on the Kolkata day."""
    start_utc, end_utc = get_kolkata_period_bounds("day", now_utc)
    stmt = (
        select(func.count())
        .select_from(Comment)
        .where(
            Comment.workspace_id == workspace_id,
            Comment.posting_channel_id == posting_channel_id,
            Comment.state.in_(_CAPACITY_STATES),
            or_(
                (Comment.posted_at.is_not(None))
                & (Comment.posted_at >= start_utc)
                & (Comment.posted_at < end_utc),
                (Comment.posted_at.is_(None))
                & (Comment.due_at.is_not(None))
                & (Comment.due_at >= start_utc)
                & (Comment.due_at < end_utc),
                (Comment.posted_at.is_(None))
                & (Comment.due_at.is_(None))
                & (Comment.in_flight_at.is_not(None))
                & (Comment.in_flight_at >= start_utc)
                & (Comment.in_flight_at < end_utc),
            ),
        )
    )
    if exclude_comment_id is not None:
        stmt = stmt.where(Comment.id != exclude_comment_id)
    return (await db.scalar(stmt)) or 0


def _reset_to_approved(comment: Comment, reason: str) -> None:
    comment.state = "approved"
    comment.due_at = None
    comment.in_flight_at = None
    comment.confirmed_text = None
    comment.posting_channel_id = None
    comment.posting_identity = None
    comment.last_error = reason


async def recover_interrupted_in_flight(session: AsyncSession) -> None:
    """Mark any in-flight 'publishing' comments from a prior process as 'uncertain'."""
    await session.execute(
        update(Comment)
        .where(Comment.workspace_id.is_(None), Comment.state == "publishing")
        .values(
            state="uncertain",
            last_error="Dispatch interrupted by worker restart; verify on YouTube before retrying",
        )
    )
    await session.commit()


async def dispatch_due_comments(session: AsyncSession) -> int:
    """Claim and dispatch due scheduled comments one at a time with full rechecks."""
    settings = get_settings()
    dispatched = 0

    while True:
        now = datetime.now(UTC)
        stmt = (
            select(Comment)
            .where(
                Comment.workspace_id.is_(None),
                Comment.state == "scheduled",
                Comment.due_at.is_not(None),
                Comment.due_at <= now,
            )
            .order_by(Comment.due_at.asc(), Comment.id.asc())
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        comment = (await session.execute(stmt)).scalar_one_or_none()
        if comment is None:
            await session.commit()
            break

        # Lock parent video and OAuth account rows to serialize capacity and per-video checks.
        video = (
            await session.execute(
                select(Video)
                .options(selectinload(Video.channel))
                .where(Video.id == comment.video_id)
                .with_for_update()
            )
        ).scalar_one()

        account = (
            await session.execute(
                select(OAuthAccount)
                .where(OAuthAccount.workspace_id.is_(None))
                .limit(1)
                .with_for_update()
            )
        ).scalar_one_or_none()

        # Recheck 1: OAuth account, switch, and identity match
        if (
            account is None
            or not account.publishing_enabled
            or account.posting_channel_id != comment.posting_channel_id
        ):
            _reset_to_approved(
                comment,
                "Publishing disabled, disconnected, or posting identity changed",
            )
            await session.commit()
            continue

        # Recheck 2: Source channel active
        if not video.channel.is_active:
            _reset_to_approved(comment, "Source channel removed")
            await session.commit()
            continue

        # Recheck 3: Approval and unchanged confirmed text
        if (
            comment.approved_at is None
            or comment.confirmed_text is None
            or comment.text != comment.confirmed_text
        ):
            comment.state = "pending_review"
            comment.due_at = None
            comment.confirmed_text = None
            comment.posting_channel_id = None
            comment.posting_identity = None
            comment.last_error = "Approval or confirmed text changed"
            await session.commit()
            continue

        # Recheck 4: One in-flight/uncertain send per video at a time
        conflict = (
            await session.execute(
                select(Comment.id).where(
                    Comment.workspace_id.is_(None),
                    Comment.video_id == video.id,
                    Comment.id != comment.id,
                    Comment.state.in_(("publishing", "uncertain")),
                )
            )
        ).first()
        if conflict is not None:
            comment.state = "rejected"
            comment.due_at = None
            comment.last_error = (
                "Another comment is currently in-flight or uncertain for this video"
            )
            await session.commit()
            continue

        # Recheck 5: Draft checks still pass (skip length/AI checks for explicit custom comments)
        if comment.tone != "custom":
            other_texts = list(
                (
                    await session.execute(
                        select(Comment.text)
                        .where(
                            Comment.workspace_id.is_(None),
                            Comment.video_id != video.id,
                            Comment.state.in_(("posted", "approved")),
                        )
                        .limit(settings.recent_comments_comparison_limit)
                    )
                ).scalars()
            )
            source_meta = f"{video.title or ''}\n{video.description or ''}"
            reasons = check_draft_text(
                comment.confirmed_text,
                existing_texts=other_texts,
                source_metadata_text=source_meta,
            )
            if reasons:
                comment.state = "pending_review"
                comment.approved_at = None
                comment.due_at = None
                comment.confirmed_text = None
                comment.posting_channel_id = None
                comment.posting_identity = None
                comment.last_error = f"Draft checks failed at dispatch: {'; '.join(reasons)}"
                await session.commit()
                continue

        # Recheck 6: Daily capacity on the current Kolkata day (handles midnight rollover)
        used = await count_daily_capacity_used(
            session,
            account.posting_channel_id,
            now_utc=now,
            exclude_comment_id=comment.id,
        )
        if used >= settings.daily_publish_limit:
            _reset_to_approved(
                comment,
                "Daily publishing limit reached; draft remains approved",
            )
            await session.commit()
            continue

        # Persist in-flight marker BEFORE calling YouTube so a crash cannot resend.
        comment.state = "publishing"
        comment.in_flight_at = now
        comment.last_error = None
        await session.commit()

        try:
            access_token = await get_valid_access_token(session, account)
            yt_comment_id = await post_top_level_comment(
                access_token=access_token,
                youtube_video_id=video.youtube_video_id,
                text=comment.confirmed_text,
            )
        except YouTubeUncertainError as exc:
            comment.state = "uncertain"
            comment.last_error = str(exc)
            await session.commit()
            dispatched += 1
            continue
        except (YouTubePublishError, OAuthError) as exc:
            comment.state = "failed"
            comment.due_at = None
            comment.in_flight_at = None
            comment.last_error = str(exc)
            await session.commit()
            dispatched += 1
            continue

        # Success: save YouTube comment ID and posted time (leave remaining drafts available).
        comment.state = "posted"
        comment.youtube_comment_id = yt_comment_id
        comment.posted_at = datetime.now(UTC)
        comment.last_error = None
        await session.commit()
        dispatched += 1

    return dispatched
