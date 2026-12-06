from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from app.db import async_session_factory
from app.migrate_legacy_workspace import migrate_legacy_workspace
from app.models import (
    AppSettings,
    Channel,
    Comment,
    CommentReply,
    OAuthAccount,
    User,
    Video,
    Workspace,
    WorkspaceFollow,
    WorkspaceVideo,
)
from tests.test_workspace_schema import account, draft


async def test_assign_legacy_records_and_disable_dispatch():
    now = datetime.now(UTC)
    async with async_session_factory() as session:
        user = User(username="legacy", password_hash="original-hash")
        source = Channel(
            youtube_channel_id="source",
            resolved_name="Source",
            display_name="Mine",
            category="News",
            monitoring_started_at=now,
        )
        session.add_all([user, source])
        await session.flush()
        videos = [
            Video(youtube_video_id=f"upload-{i}", channel_id=source.id, processing_state=state)
            for i, state in enumerate(("ready", "ready", "generating"))
        ]
        session.add_all(videos)
        await session.flush()
        scheduled, in_flight, posted = [
            draft(None, video.id, state=state, identity="original-channel")
            for video, state in zip(videos, ("scheduled", "publishing", "posted"), strict=True)
        ]
        scheduled.approved_at = scheduled.due_at = now
        scheduled.confirmed_text = scheduled.text
        in_flight.in_flight_at = now
        posted.posted_at = now
        posted.youtube_comment_id = "posted-id"
        settings = AppSettings(auto_like_enabled=True, auto_reply_enabled=True)
        oauth = account(None, "original-channel")
        oauth.publishing_enabled = True
        session.add_all([scheduled, in_flight, posted, settings, oauth])
        await session.flush()
        reply = CommentReply(
            comment_id=posted.id,
            youtube_reply_id="reply-id",
            author_display_name="Reader",
            text="Existing reply",
        )
        session.add(reply)
        await session.flush()

        workspace_id = await migrate_legacy_workspace(session, "legacy")
        for row in (scheduled, in_flight, posted, settings, oauth):
            await session.refresh(row)
            assert row.workspace_id == workspace_id
        workspace = await session.get(Workspace, workspace_id)
        follow = await session.get(WorkspaceFollow, (workspace_id, source.id))
        work = await session.get(WorkspaceVideo, (workspace_id, videos[-1].id))
        assert workspace.owner_user_id == user.id
        assert user.password_hash == "original-hash"
        assert (follow.display_name, follow.category, follow.monitoring_started_at) == (
            "Mine",
            "News",
            now,
        )
        assert work.processing_state == "eligible"
        assert scheduled.state == "approved"
        assert scheduled.approved_at == now
        assert scheduled.due_at is None
        assert scheduled.confirmed_text is None
        assert scheduled.posting_channel_id is None
        assert in_flight.state == "uncertain"
        assert in_flight.in_flight_at == now
        assert in_flight.posting_channel_id == "original-channel"
        assert posted.youtube_comment_id == "posted-id"
        assert posted.posted_at == now
        assert reply.comment_id == posted.id
        assert not settings.auto_like_enabled
        assert not settings.auto_reply_enabled
        assert not oauth.publishing_enabled
        assert oauth.encrypted_access_token == "test-placeholder"
        with pytest.raises(ValueError, match="Workspace data already exists"):
            await migrate_legacy_workspace(session, "legacy")

        newcomer = User(username="newcomer", password_hash="other-hash")
        session.add(newcomer)
        await session.flush()
        empty = Workspace(owner_user_id=newcomer.id)
        session.add(empty)
        await session.flush()

        for model in (WorkspaceFollow, WorkspaceVideo, Comment, AppSettings, OAuthAccount):
            assert not (
                await session.scalars(select(model).where(model.workspace_id == empty.id))
            ).all()

        legacy_replies = await session.scalars(
            select(CommentReply).join(Comment).where(Comment.workspace_id == workspace_id)
        )
        assert legacy_replies.one().id == reply.id


async def test_ambiguous_owner_stops_migration():
    async with async_session_factory.begin() as session:
        session.add_all([User(username=name, password_hash="test") for name in ("legacy", "other")])
    with pytest.raises(ValueError, match="exactly one user"):
        async with async_session_factory.begin() as session:
            await migrate_legacy_workspace(session, "legacy")
    async with async_session_factory() as session:
        assert await session.scalar(select(Workspace.id)) is None
        assert await session.scalar(select(Comment.workspace_id)) is None
