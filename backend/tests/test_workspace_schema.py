import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import DeclarativeBase

from app.db import async_session_factory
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


async def assert_constraint(session: AsyncSession, row: DeclarativeBase, constraint: str):
    with pytest.raises(IntegrityError) as error:
        async with session.begin_nested():
            session.add(row)
            await session.flush()
    assert error.value.orig.diag.constraint_name == constraint


def draft(workspace_id, video_id, *, state="approved", identity=None):
    return Comment(
        workspace_id=workspace_id,
        video_id=video_id,
        tone="curious",
        text="Example draft",
        relevance_score=80,
        originality_score=80,
        engagement_score=80,
        naturalness_score=80,
        rank_score=80,
        state=state,
        posting_channel_id=identity,
    )


def account(workspace_id, identity):
    return OAuthAccount(
        workspace_id=workspace_id,
        posting_channel_id=identity,
        posting_channel_name=identity,
        encrypted_access_token="test-placeholder",
    )


async def test_workspace_ownership_and_reservations():
    async with async_session_factory() as session:
        first, second = [User(username=name, password_hash="test") for name in ("first", "second")]
        source, other = [
            Channel(youtube_channel_id=name, resolved_name=name, display_name=name)
            for name in ("source", "other")
        ]
        session.add_all([first, second, source, other])
        await session.flush()
        a, b = Workspace(owner_user_id=first.id), Workspace(owner_user_id=second.id)
        video = Video(youtube_video_id="upload", channel_id=source.id)
        session.add_all([a, b, video])
        await session.flush()
        await assert_constraint(
            session, Workspace(owner_user_id=first.id), "workspaces_owner_user_id_key"
        )
        session.add_all(
            [
                WorkspaceFollow(
                    workspace_id=a.id, channel_id=source.id, display_name="First label"
                ),
                WorkspaceFollow(workspace_id=b.id, channel_id=other.id, display_name="Other"),
            ]
        )
        await session.flush()
        await assert_constraint(
            session,
            WorkspaceVideo(workspace_id=b.id, video_id=video.id, channel_id=source.id),
            "fk_workspace_videos_follow",
        )
        await assert_constraint(
            session,
            WorkspaceVideo(workspace_id=b.id, video_id=video.id, channel_id=other.id),
            "fk_workspace_videos_source",
        )
        session.add(WorkspaceVideo(workspace_id=a.id, video_id=video.id, channel_id=source.id))
        await session.flush()
        await assert_constraint(session, draft(b.id, video.id), "fk_comments_workspace_video")
        session.add(WorkspaceFollow(workspace_id=b.id, channel_id=source.id, display_name="Second"))
        await session.flush()
        session.add(WorkspaceVideo(workspace_id=b.id, video_id=video.id, channel_id=source.id))
        first_account = account(a.id, "first-identity")
        session.add_all([AppSettings(workspace_id=a.id), first_account])
        await session.flush()
        await assert_constraint(
            session,
            AppSettings(workspace_id=a.id),
            "app_settings_workspace_id_key",
        )
        await assert_constraint(
            session,
            account(b.id, "first-identity"),
            "uq_oauth_accounts_workspace_posting_channel",
        )
        await assert_constraint(
            session,
            draft(a.id, video.id, state="scheduled"),
            "ck_comments_workspace_reservation_identity",
        )
        session.add(draft(a.id, video.id, state="uncertain", identity="first-identity"))
        await session.flush()
        await assert_constraint(
            session,
            draft(a.id, video.id, state="scheduled", identity="second-identity"),
            "uq_comments_workspace_video_reservation",
        )
        await session.delete(first_account)
        await session.flush()
        await assert_constraint(
            session,
            draft(b.id, video.id, state="scheduled", identity="first-identity"),
            "uq_comments_identity_video_reservation",
        )
        session.add(draft(b.id, video.id, state="scheduled", identity="second-identity"))
        await session.flush()
        await session.rollback()
