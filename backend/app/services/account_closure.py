"""Account closure, credential revocation, data deletion, and retention purge."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AccountLink,
    AppSettings,
    Channel,
    Comment,
    CommentReply,
    GoogleLoginAttempt,
    GoogleLoginIdentity,
    InboxComment,
    InboxReplyDraft,
    OAuthAccount,
    TelegramBinding,
    User,
    Workspace,
    WorkspaceFollow,
    WorkspaceVideo,
    YouTubeOAuthAttempt,
)
from app.services.oauth import OAuthError, decrypt_token, revoke_google_token
from app.services.publishing import lock_publish_scope
from app.services.subscriptions import send_hub_request, stage_hub_request
from app.services.telegram import TelegramError, telegram_api

_PRESERVED_COMMENT_STATES = ("publishing", "uncertain", "posted")


async def close_account(db: AsyncSession, user_id: int) -> None:
    """Disable sessions/jobs, revoke integrations, and delete or minimize private data."""
    now = datetime.now(UTC)
    user = await db.scalar(select(User).where(User.id == user_id).with_for_update())
    if user is None:
        return

    old_email = user.email
    user.is_active = False
    user.session_version += 1
    user.closed_at = now
    user.email = None
    user.email_verified_at = None
    user.username = None

    await db.execute(delete(GoogleLoginIdentity).where(GoogleLoginIdentity.user_id == user.id))
    await db.execute(delete(GoogleLoginAttempt).where(GoogleLoginAttempt.user_id == user.id))
    await db.execute(delete(YouTubeOAuthAttempt).where(YouTubeOAuthAttempt.user_id == user.id))
    link_filter = AccountLink.user_id == user.id
    if old_email is not None:
        link_filter = or_(link_filter, AccountLink.email == old_email)
    await db.execute(delete(AccountLink).where(link_filter))

    workspace = await db.scalar(
        select(Workspace).where(Workspace.owner_user_id == user.id).with_for_update()
    )
    hub_operations = []

    if workspace is not None:
        workspace.closed_at = now
        await lock_publish_scope(db, workspace.id)

        account = await db.scalar(
            select(OAuthAccount)
            .where(OAuthAccount.workspace_id == workspace.id)
            .with_for_update()
        )
        if account is not None:
            try:
                token = decrypt_token(
                    account.encrypted_refresh_token or account.encrypted_access_token
                )
            except OAuthError:
                token = ""
            if token:
                await revoke_google_token(token)
            await db.delete(account)

        binding = await db.scalar(
            select(TelegramBinding)
            .where(TelegramBinding.workspace_id == workspace.id)
            .with_for_update()
        )
        if binding is not None:
            if binding.webhook_id is not None:
                try:
                    bot_token = decrypt_token(binding.encrypted_token)
                    await telegram_api(
                        bot_token, "deleteWebhook", {"drop_pending_updates": True}
                    )
                except (OAuthError, TelegramError):
                    pass
            await db.delete(binding)

        await db.execute(delete(AppSettings).where(AppSettings.workspace_id == workspace.id))
        await db.execute(
            delete(InboxReplyDraft).where(InboxReplyDraft.workspace_id == workspace.id)
        )
        await db.execute(delete(InboxComment).where(InboxComment.workspace_id == workspace.id))

        followed_channels = (
            await db.scalars(
                select(Channel)
                .join(WorkspaceFollow, WorkspaceFollow.channel_id == Channel.id)
                .where(
                    WorkspaceFollow.workspace_id == workspace.id,
                    WorkspaceFollow.is_active.is_(True),
                )
                .order_by(Channel.id.asc())
                .with_for_update()
            )
        ).all()
        if followed_channels:
            await db.execute(
                update(WorkspaceFollow)
                .where(WorkspaceFollow.workspace_id == workspace.id)
                .values(is_active=False)
            )
            for channel in followed_channels:
                operation = await stage_hub_request(db, channel)
                if operation is not None:
                    hub_operations.append(operation)

        workspace_comment_ids = select(Comment.id).where(Comment.workspace_id == workspace.id)
        await db.execute(
            delete(CommentReply).where(CommentReply.comment_id.in_(workspace_comment_ids))
        )
        await db.execute(
            delete(Comment).where(
                Comment.workspace_id == workspace.id,
                Comment.state.notin_(_PRESERVED_COMMENT_STATES),
            )
        )
        await db.execute(
            update(Comment)
            .where(
                Comment.workspace_id == workspace.id,
                Comment.state.in_(_PRESERVED_COMMENT_STATES),
            )
            .values(
                text="",
                approved_text=None,
                confirmed_text=None,
                last_error=None,
            )
        )

        has_preserved_comments = exists(
            select(Comment.id).where(
                Comment.workspace_id == WorkspaceVideo.workspace_id,
                Comment.video_id == WorkspaceVideo.video_id,
            )
        )
        await db.execute(
            delete(WorkspaceVideo).where(
                WorkspaceVideo.workspace_id == workspace.id,
                ~has_preserved_comments,
            )
        )
        await db.execute(
            update(WorkspaceVideo)
            .where(WorkspaceVideo.workspace_id == workspace.id)
            .values(
                processing_state="skipped",
                status_reason="Account closed",
                next_retry_at=None,
                claimed_at=None,
                last_error=None,
                context_json=None,
            )
        )

        has_preserved_videos = exists(
            select(WorkspaceVideo.video_id).where(
                WorkspaceVideo.workspace_id == WorkspaceFollow.workspace_id,
                WorkspaceVideo.channel_id == WorkspaceFollow.channel_id,
            )
        )
        await db.execute(
            delete(WorkspaceFollow).where(
                WorkspaceFollow.workspace_id == workspace.id,
                ~has_preserved_videos,
            )
        )

        remaining_video = await db.scalar(
            select(WorkspaceVideo.video_id)
            .where(WorkspaceVideo.workspace_id == workspace.id)
            .limit(1)
        )
        if remaining_video is None:
            await db.delete(workspace)
            await db.flush()
            await db.delete(user)
    else:
        await db.delete(user)

    await db.commit()
    for operation in hub_operations:
        await send_hub_request(operation)


async def purge_closed_accounts(
    db: AsyncSession, now: datetime, retention_days: int
) -> int:
    """Delete closed workspaces and users once preserved send/cap records age out."""
    cutoff = now - timedelta(days=retention_days)
    active_reservation = exists(
        select(Comment.id).where(
            Comment.workspace_id == Workspace.id,
            (Comment.state == "publishing")
            | (
                (Comment.state.in_(("uncertain", "posted")))
                & (
                    func.coalesce(Comment.posted_at, Comment.in_flight_at, Comment.updated_at)
                    > cutoff
                )
            ),
        )
    )
    expired_workspaces = (
        await db.scalars(
            select(Workspace).where(
                Workspace.closed_at.is_not(None),
                Workspace.closed_at <= cutoff,
                ~active_reservation,
            )
        )
    ).all()

    purged = 0
    for workspace in expired_workspaces:
        owner_id = workspace.owner_user_id
        await db.execute(delete(Comment).where(Comment.workspace_id == workspace.id))
        await db.execute(delete(WorkspaceVideo).where(WorkspaceVideo.workspace_id == workspace.id))
        await db.execute(
            delete(WorkspaceFollow).where(WorkspaceFollow.workspace_id == workspace.id)
        )
        await db.delete(workspace)
        await db.flush()
        await db.execute(delete(User).where(User.id == owner_id))
        purged += 1

    orphan_closed = await db.execute(
        delete(User).where(
            User.closed_at.is_not(None),
            User.closed_at <= cutoff,
            ~exists(select(Workspace.id).where(Workspace.owner_user_id == User.id)),
        )
    )
    return purged + (orphan_closed.rowcount or 0)
