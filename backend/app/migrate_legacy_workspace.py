"""Assign the private deployment's data to its owner with the API stopped."""

import argparse
import asyncio
import sys

from sqlalchemy import and_, case, insert, literal, or_, select, text, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import async_session_factory, engine
from app.models import (
    AppSettings,
    Channel,
    Comment,
    OAuthAccount,
    User,
    Video,
    Workspace,
    WorkspaceFollow,
    WorkspaceVideo,
)
from app.services.workspace_videos import legacy_video


async def migrate_legacy_workspace(session: AsyncSession, username: str) -> int:
    """Perform the handoff in one transaction. The caller owns the transaction."""
    await session.execute(
        text(
            "LOCK TABLE users, workspaces, channels, workspace_follows, subscriptions, videos, "
            "workspace_videos, comments, comment_replies, app_settings, oauth_accounts "
            "IN SHARE ROW EXCLUSIVE MODE NOWAIT"
        )
    )
    users = (await session.execute(select(User.id, User.username, User.is_active).limit(2))).all()
    if len(users) != 1 or users[0].username != username or not users[0].is_active:
        raise ValueError("Expected exactly one user matching the active legacy admin username.")
    if await session.scalar(select(Workspace.id).limit(1)) is not None:
        raise ValueError("Workspace data already exists. Legacy assignment stopped.")
    for table in (AppSettings, OAuthAccount):
        if await session.scalar(select(table.id).offset(1).limit(1)) is not None:
            raise ValueError(f"Multiple rows in {table.__tablename__}. Legacy assignment stopped.")

    workspace = Workspace(owner_user_id=users[0].id)
    session.add(workspace)
    await session.flush()

    await session.execute(
        insert(WorkspaceFollow).from_select(
            [
                "workspace_id",
                "channel_id",
                "display_name",
                "category",
                "monitoring_started_at",
                "is_active",
            ],
            select(
                literal(workspace.id),
                Channel.id,
                Channel.display_name,
                Channel.category,
                Channel.monitoring_started_at,
                Channel.is_active,
            ),
        )
    )
    # The stopped worker cannot still own a processing or generation claim.
    work_state = case(
        (Video.processing_state == "processing", "pending"),
        (Video.processing_state == "generating", "eligible"),
        else_=Video.processing_state,
    )
    await session.execute(
        insert(WorkspaceVideo).from_select(
            [
                "workspace_id",
                "video_id",
                "channel_id",
                "context_json",
                "detected_at",
                "ready_at",
                "processing_state",
                "status_reason",
                "retry_count",
                "replacement_used",
                "next_retry_at",
                "last_error",
            ],
            select(
                literal(workspace.id),
                Video.id,
                Video.channel_id,
                Video.context_json,
                Video.detected_at,
                Video.ready_at,
                work_state,
                Video.status_reason,
                Video.retry_count,
                Video.replacement_used,
                Video.next_retry_at,
                Video.last_error,
            ).where(legacy_video()),
        )
    )

    # A send may have reached YouTube once its in-flight marker was committed.
    await session.execute(
        update(Comment)
        .where(
            or_(
                Comment.state == "publishing",
                and_(Comment.state == "scheduled", Comment.in_flight_at.is_not(None)),
            )
        )
        .values(
            state="uncertain", last_error="Interrupted send. Verify on YouTube before retrying."
        )
    )
    await session.execute(
        update(Comment)
        .where(Comment.state == "scheduled")
        .values(
            state=case((Comment.approved_at.is_(None), "pending_review"), else_="approved"),
            due_at=None,
            confirmed_text=None,
            posting_channel_id=None,
            posting_identity=None,
            last_error="Schedule canceled during workspace migration. Confirm Publish again.",
        )
    )
    missing_identity = await session.scalar(
        select(Comment.id)
        .where(
            Comment.state.in_(("uncertain", "posted")),
            or_(Comment.posting_channel_id.is_(None), Comment.posting_channel_id == ""),
        )
        .limit(1)
    )
    if missing_identity is not None:
        raise ValueError(
            "A posted or uncertain comment has no recorded posting channel. Reconcile it first."
        )

    await session.execute(update(Comment).values(workspace_id=workspace.id))
    await session.execute(
        update(AppSettings).values(
            workspace_id=workspace.id, auto_like_enabled=False, auto_reply_enabled=False
        )
    )
    await session.execute(
        update(OAuthAccount).values(workspace_id=workspace.id, publishing_enabled=False)
    )
    return workspace.id


async def run(username: str) -> int:
    settings = get_settings()
    if settings.enable_scheduler or any(
        (
            settings.telegram_bot_token,
            settings.telegram_chat_id,
            settings.telegram_webhook_secret,
        )
    ):
        print("Set ENABLE_SCHEDULER=false and clear legacy Telegram settings.", file=sys.stderr)
        return 1
    try:
        async with async_session_factory.begin() as session:
            workspace_id = await migrate_legacy_workspace(session, username)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except SQLAlchemyError as exc:
        # SQL errors may carry parameters. Report the category without exposing stored data.
        state = getattr(exc.orig, "sqlstate", None) if hasattr(exc, "orig") else None
        print(
            f"Legacy assignment rolled back (SQLSTATE {state or 'unavailable'}).", file=sys.stderr
        )
        return 1
    finally:
        await engine.dispose()
    print(f"Assigned legacy records to workspace {workspace_id}.")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner", required=True, help="Exact username of the sole legacy admin")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(run(args.owner)))


if __name__ == "__main__":
    main()
