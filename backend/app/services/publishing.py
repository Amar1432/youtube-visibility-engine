from datetime import UTC, datetime, timedelta

import jwt
from sqlalchemy import case, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.models import (
    Comment,
    InboxReplyDraft,
    OAuthAccount,
    User,
    Video,
    Workspace,
    WorkspaceFollow,
)
from app.routes.analytics import get_kolkata_period_bounds
from app.security import token_digest
from app.services.comment_checks import check_draft_text
from app.services.limits import get_workspace_limits
from app.services.oauth import OAuthError, get_valid_access_token
from app.services.workspace_videos import lock_video_state
from app.services.youtube import YouTubePublishError, YouTubeUncertainError, post_top_level_comment

RESERVATION_STATES = ("posted", "scheduled", "publishing", "uncertain")
_RESERVATION_STATES = RESERVATION_STATES


def counted_comment_at():
    """Return the SQL expression used to bucket reserved/posted comments by Kolkata day."""
    return case(
        (Comment.state == "posted", Comment.posted_at),
        (Comment.state == "scheduled", Comment.due_at),
        else_=func.coalesce(Comment.in_flight_at, Comment.due_at),
    )


async def lock_publish_scope(db: AsyncSession, workspace_id: int | None) -> None:
    """Serialize publishing and changes that invalidate its authorization within one owner."""
    await db.execute(
        select(func.pg_advisory_xact_lock(func.hashtext("publish workspace"), workspace_id or 0))
    )


async def lock_posting_identity(db: AsyncSession, channel_id: str) -> None:
    """Serialize usage for a posting channel even after it changes workspaces."""
    await db.execute(
        select(
            func.pg_advisory_xact_lock(
                func.hashtext("youtube posting channel"), func.hashtext(channel_id)
            )
        )
    )


async def active_source(db: AsyncSession, video: Video, workspace_id: int | None) -> bool:
    if workspace_id is None:
        return video.channel.is_active
    return bool(
        await db.scalar(
            select(WorkspaceFollow.is_active).where(
                WorkspaceFollow.workspace_id == workspace_id,
                WorkspaceFollow.channel_id == video.channel_id,
                WorkspaceFollow.monitoring_started_at <= video.detected_at,
            )
        )
    )


def _confirmation_claims(comment: Comment, account: OAuthAccount) -> dict:
    return {
        "type": "publish_confirmation",
        "workspace": comment.workspace_id,
        "draft": comment.id,
        "revision": comment.publish_revision,
        "approved_at": comment.approved_at.isoformat(),
        "text": token_digest(comment.text),
        "video": comment.video_id,
        "channel": account.posting_channel_id,
        "authorization": str(account.authorization_version),
    }


def create_publish_confirmation(comment: Comment, account: OAuthAccount) -> str:
    settings = get_settings()
    claims = _confirmation_claims(comment, account)
    claims["exp"] = datetime.now(UTC) + timedelta(minutes=5)
    return jwt.encode(claims, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def matches_publish_confirmation(token: str, comment: Comment, account: OAuthAccount) -> bool:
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
    return all(
        claims.get(key) == value for key, value in _confirmation_claims(comment, account).items()
    )


async def reserved_video(db: AsyncSession, comment: Comment, channel_id: str) -> bool:
    conflict = select(Comment.id).where(
        Comment.video_id == comment.video_id,
        Comment.id != comment.id,
    )
    if comment.workspace_id is None:
        # Preserve the private installation's existing pending-send checks.
        conflict = conflict.where(
            Comment.workspace_id.is_(None),
            Comment.state.in_(("scheduled", "publishing", "uncertain")),
        )
    else:
        conflict = conflict.where(
            Comment.state.in_(_RESERVATION_STATES),
            or_(
                Comment.workspace_id == comment.workspace_id,
                Comment.posting_channel_id == channel_id,
            ),
        )
    return await db.scalar(conflict.limit(1)) is not None


async def count_daily_capacity_used(
    db: AsyncSession,
    posting_channel_id: str | None = None,
    now_utc: datetime | None = None,
    exclude_comment_id: int | None = None,
) -> int:
    """Count posts, reservations, and published inbox replies for one channel or globally."""
    start_utc, end_utc = get_kolkata_period_bounds("day", now_utc)
    counted_at = counted_comment_at()
    stmt = (
        select(func.count())
        .select_from(Comment)
        .where(
            Comment.state.in_(_RESERVATION_STATES),
            counted_at >= start_utc,
            counted_at < end_utc,
        )
    )
    if posting_channel_id is not None:
        stmt = stmt.where(Comment.posting_channel_id == posting_channel_id)
    if exclude_comment_id is not None:
        stmt = stmt.where(Comment.id != exclude_comment_id)
    comment_count = (await db.scalar(stmt)) or 0

    inbox_stmt = (
        select(func.count())
        .select_from(InboxReplyDraft)
        .where(
            InboxReplyDraft.state == "posted",
            InboxReplyDraft.posted_at >= start_utc,
            InboxReplyDraft.posted_at < end_utc,
        )
    )
    if posting_channel_id is not None:
        inbox_stmt = inbox_stmt.where(InboxReplyDraft.posting_channel_id == posting_channel_id)
    inbox_count = (await db.scalar(inbox_stmt)) or 0
    return int(comment_count) + int(inbox_count)


def reset_to_approved(comment: Comment, reason: str | None = None) -> None:
    comment.state = "approved"
    comment.due_at = None
    comment.in_flight_at = None
    comment.confirmed_text = None
    comment.posting_channel_id = None
    comment.posting_identity = None
    comment.posting_authorization_version = None
    comment.last_error = reason


async def cancel_pending_posts(db: AsyncSession, workspace_id: int | None, reason: str) -> None:
    await db.execute(
        update(Comment)
        .where(
            Comment.workspace_id == workspace_id,
            Comment.state == "scheduled",
            Comment.in_flight_at.is_(None),
        )
        .values(
            state="approved",
            due_at=None,
            confirmed_text=None,
            posting_channel_id=None,
            posting_identity=None,
            posting_authorization_version=None,
            last_error=reason,
        )
    )


async def close_published_alternatives(db: AsyncSession, comment: Comment) -> None:
    if comment.workspace_id is None:
        return
    await db.execute(
        update(Comment)
        .where(
            Comment.workspace_id == comment.workspace_id,
            Comment.video_id == comment.video_id,
            Comment.id != comment.id,
            Comment.state.in_(("pending_review", "approved")),
        )
        .values(state="superseded")
    )


async def recover_interrupted_in_flight(
    session: AsyncSession, *, include_legacy: bool = True
) -> None:
    """Recover in-flight markers when the single scheduler resumes."""
    statement = update(Comment).where(
        (Comment.state == "publishing")
        | ((Comment.state == "scheduled") & Comment.in_flight_at.is_not(None))
    )
    if not include_legacy:
        statement = statement.where(Comment.workspace_id.is_not(None))
    await session.execute(
        statement.values(
            state="uncertain",
            last_error="Dispatch interrupted by worker restart. Verify on YouTube before retrying.",
        )
    )
    await session.commit()


async def _lock_dispatch_comment(
    session: AsyncSession, comment_id: int, workspace_id: int | None, video_id: int
) -> Comment | None:
    await lock_publish_scope(session, workspace_id)
    if workspace_id is not None and await lock_video_state(session, video_id, workspace_id) is None:
        return None
    return await session.scalar(
        select(Comment)
        .options(selectinload(Comment.video).selectinload(Video.channel))
        .where(Comment.id == comment_id, Comment.workspace_id == workspace_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


async def _validate_send(
    session: AsyncSession, comment: Comment, now: datetime
) -> OAuthAccount | None:
    if not comment.posting_channel_id or not comment.posting_authorization_version:
        reset_to_approved(comment, "Publish confirmation is missing. Confirm Publish again.")
        return None
    await lock_posting_identity(session, comment.posting_channel_id)
    account = await session.scalar(
        select(OAuthAccount)
        .where(OAuthAccount.workspace_id == comment.workspace_id)
        .limit(1)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if (
        account is None
        or not account.publishing_enabled
        or account.posting_channel_id != comment.posting_channel_id
        or account.authorization_version != comment.posting_authorization_version
    ):
        reset_to_approved(comment, "Publishing disabled, disconnected, or posting identity changed")
    elif not await active_source(session, comment.video, comment.workspace_id):
        reset_to_approved(comment, "Source channel removed")
    elif (
        comment.approved_at is None
        or comment.confirmed_text != comment.text
        or comment.approved_text != comment.confirmed_text
    ):
        reset_to_approved(comment, "Approval or confirmed text changed")
        comment.state = "pending_review"
        comment.approved_at = None
        comment.approved_text = None
    elif await reserved_video(session, comment, account.posting_channel_id):
        reset_to_approved(comment, "This video already has a post or reservation for this identity")
    elif (
        comment.workspace_id is not None
        and not await session.scalar(
            select(User.is_active)
            .join(Workspace, Workspace.owner_user_id == User.id)
            .where(
                Workspace.id == comment.workspace_id,
                Workspace.closed_at.is_(None),
                User.is_active.is_(True),
            )
        )
    ):
        reset_to_approved(comment, "Account is suspended or closed")
    else:
        platform, ws_limits = await get_workspace_limits(session, comment.workspace_id)
        if (
            await count_daily_capacity_used(
                session, account.posting_channel_id, now_utc=now, exclude_comment_id=comment.id
            )
            >= ws_limits.daily_publish_limit
            or await count_daily_capacity_used(
                session, None, now_utc=now, exclude_comment_id=comment.id
            )
            >= platform.global_daily_publish_limit
        ):
            reset_to_approved(comment, "Daily publishing limit reached. Draft remains approved.")
        else:
            return account
    return None


async def _check_dispatch_text(session: AsyncSession, comment: Comment) -> bool:
    if comment.tone == "custom":
        return True
    other_texts = list(
        await session.scalars(
            select(Comment.text)
            .where(
                Comment.workspace_id == comment.workspace_id,
                Comment.video_id != comment.video_id,
                Comment.state.in_(("posted", "approved")),
            )
            .order_by(Comment.created_at.desc(), Comment.id.desc())
            .limit(get_settings().recent_comments_comparison_limit)
        )
    )
    video = comment.video
    reasons = check_draft_text(
        comment.confirmed_text,
        existing_texts=other_texts,
        source_metadata_text=f"{video.title or ''}\n{video.description or ''}",
    )
    if reasons:
        reset_to_approved(comment, f"Draft checks failed at dispatch: {'; '.join(reasons)}")
        comment.state = "pending_review"
        comment.approved_at = None
        comment.approved_text = None
        return False
    return True


async def _send_claimed_comment(
    session: AsyncSession,
    comment_id: int,
    workspace_id: int | None,
    video_id: int,
    marker: datetime,
) -> bool:
    while True:
        # A disconnect or unfollow can win the gap after the marker commits. Hold the
        # workspace gate through the write once its authorization is checked again.
        comment = await _lock_dispatch_comment(session, comment_id, workspace_id, video_id)
        if comment is None or comment.state != "publishing" or comment.in_flight_at != marker:
            await session.commit()
            return False
        account = await _validate_send(session, comment, datetime.now(UTC))
        if account is None:
            await session.commit()
            return False

        try:
            access_token = await get_valid_access_token(
                session, account, workspace_id=workspace_id, commit=False
            )
            sending_at = datetime.now(UTC)
            marker_day, _ = get_kolkata_period_bounds("day", marker)
            sending_day, _ = get_kolkata_period_bounds("day", sending_at)
            if marker_day != sending_day:
                # Persist the actual dispatch day's marker. The next pass checks that day's cap.
                comment.in_flight_at = marker = sending_at
                await session.commit()
                continue
            youtube_comment_id = await post_top_level_comment(
                access_token=access_token,
                youtube_video_id=comment.video.youtube_video_id,
                text=comment.confirmed_text,
            )
        except YouTubeUncertainError as exc:
            comment.state = "uncertain"
            comment.last_error = str(exc)
        except (YouTubePublishError, OAuthError) as exc:
            comment.state = "failed"
            comment.due_at = None
            comment.in_flight_at = None
            comment.last_error = str(exc)
        else:
            comment.state = "posted"
            comment.youtube_comment_id = youtube_comment_id
            comment.posted_at = sending_at
            comment.last_error = None
            await close_published_alternatives(session, comment)
        await session.commit()
        return True


async def dispatch_due_comments(session: AsyncSession, *, include_legacy: bool = True) -> int:
    """Dispatch confirmed posts, keeping the durable marker ahead of every provider write."""
    candidates = select(Comment.id, Comment.workspace_id, Comment.video_id).where(
        Comment.state == "scheduled",
        Comment.due_at <= datetime.now(UTC),
        Comment.in_flight_at.is_(None),
    )
    if not include_legacy:
        candidates = candidates.where(Comment.workspace_id.is_not(None))
    batch = (await session.execute(candidates.order_by(Comment.due_at, Comment.id).limit(20))).all()
    await session.commit()

    dispatched = 0
    for comment_id, workspace_id, video_id in batch:
        comment = await _lock_dispatch_comment(session, comment_id, workspace_id, video_id)
        now = datetime.now(UTC)
        if (
            comment is None
            or comment.state != "scheduled"
            or comment.in_flight_at is not None
            or not comment.due_at
            or comment.due_at > now
        ):
            await session.commit()
            continue
        if await _validate_send(session, comment, now) is None or not await _check_dispatch_text(
            session, comment
        ):
            await session.commit()
            continue

        comment.state = "publishing"
        comment.in_flight_at = now
        comment.last_error = None
        await session.commit()

        dispatched += await _send_claimed_comment(session, comment_id, workspace_id, video_id, now)

    return dispatched
