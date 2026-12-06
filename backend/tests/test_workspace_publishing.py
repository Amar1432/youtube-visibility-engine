import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient, MockTransport, Response
from sqlalchemy import select, update

from app.config import get_settings
from app.db import async_session_factory
from app.jobs import process_pending_videos
from app.main import app
from app.models import (
    Channel,
    Comment,
    OAuthAccount,
    Video,
    Workspace,
    WorkspaceFollow,
    WorkspaceVideo,
)
from app.routes.analytics import get_kolkata_period_bounds
from app.services.oauth import encrypt_token
from app.services.publishing import count_daily_capacity_used
from app.services.youtube import YouTubeUncertainError, post_top_level_comment
from tests.test_shared_websub import setup_workspaces
from tests.test_workspace_api import sign_in
from tests.test_workspace_processing import DRAFT_TEXT
from tests.test_workspace_schema import draft


async def seed_queue(video_count=1):
    await setup_workspaces()
    now = datetime.now(UTC)
    async with async_session_factory.begin() as db:
        source = Channel(
            youtube_channel_id="UC_SOURCE", resolved_name="Source", display_name="Source"
        )
        db.add(source)
        await db.flush()
        owners = (await db.scalars(select(Workspace).order_by(Workspace.id))).all()
        video_rows = [
            Video(
                youtube_video_id=f"upload-{index}",
                channel_id=source.id,
                title="Growing herbs on a shaded balcony",
                detected_at=now,
            )
            for index in range(video_count)
        ]
        db.add_all(video_rows)
        for index, owner in enumerate(owners):
            db.add(
                WorkspaceFollow(
                    workspace_id=owner.id,
                    channel_id=source.id,
                    display_name="Source",
                    monitoring_started_at=now - timedelta(days=1),
                )
            )
            db.add(
                OAuthAccount(
                    workspace_id=owner.id,
                    posting_channel_id=f"UC_POSTER_{index}",
                    posting_channel_name=f"Poster {index}",
                    encrypted_access_token=encrypt_token(f"synthetic-access-{index}"),
                    publishing_enabled=True,
                )
            )
        await db.flush()
        for owner in owners:
            for video in video_rows:
                db.add(
                    WorkspaceVideo(
                        workspace_id=owner.id,
                        video_id=video.id,
                        channel_id=source.id,
                        processing_state="ready",
                    )
                )
        await db.flush()
        rows = []
        for owner in owners:
            owned = []
            for index, video in enumerate(video_rows):
                comment = draft(owner.id, video.id, state="pending_review")
                comment.text = (
                    DRAFT_TEXT
                    if index == 0
                    else (
                        "Focusing on shade-tolerant herbs like mint and parsley makes small "
                        "apartment spaces productive without needing expensive indoor grow lights."
                    )
                )
                db.add(comment)
                owned.append(comment)
            rows.append(owned)
        await db.flush()
        return [[comment.id for comment in owned] for owned in rows]


async def approve_and_preview(api, comment_id, headers):
    approved = await api.post(f"/api/comments/{comment_id}/approve", headers=headers)
    assert approved.status_code == 200, approved.text
    preview = await api.get(f"/api/comments/{comment_id}/publish-preview")
    assert preview.status_code == 200, preview.text
    assert preview.headers["cache-control"] == "no-store"
    return preview.json()


async def confirm(api, comment_id, headers, preview):
    return await api.post(
        f"/api/comments/{comment_id}/publish",
        headers=headers,
        json={"confirmation": preview["confirmation"], "delay_seconds": 30},
    )


async def make_due(*comment_ids):
    async with async_session_factory.begin() as db:
        await db.execute(
            update(Comment)
            .where(Comment.id.in_(comment_ids))
            .values(due_at=datetime.now(UTC) - timedelta(seconds=1))
        )


async def test_two_workspaces_confirm_the_same_video_with_their_own_channels(client, monkeypatch):
    [first], [second] = await seed_queue()
    headers = await sign_in(client, username="legacy")
    post = AsyncMock(side_effect=["youtube-first", "youtube-second"])
    monkeypatch.setattr("app.services.publishing.post_top_level_comment", post)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as other:
        other_headers = await sign_in(other, email="new@example.test")
        first_view = await approve_and_preview(client, first, headers)
        second_view = await approve_and_preview(other, second, other_headers)
        for index, preview in enumerate((first_view, second_view)):
            assert preview["text"] == DRAFT_TEXT
            assert preview["youtube_video_id"] == "upload-0"
            assert preview["posting_channel_id"] == f"UC_POSTER_{index}"
        assert await process_pending_videos() == 0
        post.assert_not_awaited()

        assert (await other.get(f"/api/comments/{first}/publish-preview")).status_code == 404
        assert (await confirm(other, second, other_headers, first_view)).status_code == 409
        assert (
            await client.post(f"/api/comments/{first}/publish", headers=headers, json={})
        ).status_code == 409

        one, two = await asyncio.gather(
            confirm(client, first, headers, first_view),
            confirm(other, second, other_headers, second_view),
        )
        assert [one.status_code, two.status_code] == [200, 200]
        assert (await confirm(client, first, headers, first_view)).status_code == 409
        post.assert_not_awaited()
        await make_due(first, second)
        assert await process_pending_videos() == 2
        assert await process_pending_videos() == 0
        assert {call.kwargs["access_token"] for call in post.await_args_list} == {
            "synthetic-access-0",
            "synthetic-access-1",
        }
        for call in post.await_args_list:
            assert call.kwargs["text"] == DRAFT_TEXT
            assert call.kwargs["youtube_video_id"] == "upload-0"
        for api, comment_id in ((client, first), (other, second)):
            [group] = (await api.get("/api/comments")).json()
            [comment] = group["comments"]
            assert comment["id"] == comment_id and comment["state"] == "posted"


async def test_cancel_and_reconnect_require_a_fresh_preview(client, monkeypatch):
    [first], _ = await seed_queue()
    headers = await sign_in(client, username="legacy")
    first_view = await approve_and_preview(client, first, headers)
    assert (await confirm(client, first, headers, first_view)).status_code == 200
    assert (await client.post(f"/api/comments/{first}/cancel", headers=headers)).status_code == 200
    assert (await confirm(client, first, headers, first_view)).status_code == 409

    second_view = await approve_and_preview(client, first, headers)
    async with async_session_factory.begin() as db:
        await db.execute(
            update(OAuthAccount)
            .where(OAuthAccount.posting_channel_id == "UC_POSTER_0")
            .values(authorization_version=uuid4())
        )
    assert (await confirm(client, first, headers, second_view)).status_code == 409
    latest = await approve_and_preview(client, first, headers)
    assert (await confirm(client, first, headers, latest)).status_code == 200
    await make_due(first)
    post = AsyncMock()
    monkeypatch.setattr("app.services.publishing.post_top_level_comment", post)
    async with async_session_factory.begin() as db:
        await db.execute(
            update(Comment).where(Comment.id == first).values(text="Changed after approval")
        )
    assert await process_pending_videos() == 0
    post.assert_not_awaited()
    async with async_session_factory() as db:
        row = await db.get(Comment, first)
        assert row.state == "pending_review"
        assert row.approved_text is None and row.confirmed_text is None


async def test_capacity_follows_transferred_channel(client, monkeypatch):
    (_, _), (same_video, next_video) = await seed_queue(video_count=2)
    headers = await sign_in(client, email="new@example.test")
    now = datetime.now(UTC)
    start, _ = get_kolkata_period_bounds("day", now)
    target_time = start + timedelta(hours=12)

    class BeforeCutoff(datetime):
        @classmethod
        def now(cls, tz=None):
            return (
                target_time.astimezone(tz) if tz is not None else target_time.replace(tzinfo=None)
            )

    monkeypatch.setattr("app.routes.comments.datetime", BeforeCutoff)
    async with async_session_factory.begin() as db:
        first, second = (await db.scalars(select(OAuthAccount).order_by(OAuthAccount.id))).all()
        old_post = await db.scalar(
            select(Comment)
            .where(Comment.workspace_id == first.workspace_id)
            .order_by(Comment.id)
            .limit(1)
        )
        old_post.state = "posted"
        old_post.posting_channel_id = first.posting_channel_id
        old_post.posted_at = target_time
        await db.delete(first)
        await db.flush()
        second.posting_channel_id = old_post.posting_channel_id

    approved = await client.post(f"/api/comments/{same_video}/approve", headers=headers)
    assert approved.status_code == 200
    assert (await client.get(f"/api/comments/{same_video}/publish-preview")).status_code == 409

    monkeypatch.setattr(get_settings(), "daily_publish_limit", 1)
    assert (await client.get("/api/settings")).json()["daily_used_count"] == 1
    preview = await approve_and_preview(client, next_video, headers)
    response = await confirm(client, next_video, headers, preview)
    assert response.status_code == 429
    async with async_session_factory() as db:
        assert await count_daily_capacity_used(db, "UC_POSTER_0", now_utc=now) == 1
        assert (
            await count_daily_capacity_used(db, "UC_POSTER_0", now_utc=now - timedelta(days=1)) == 0
        )


async def test_restart_keeps_workspace_send_uncertain_and_recovery_keeps_original_channel(
    client, monkeypatch
):
    [first], [second] = await seed_queue()
    first_headers = await sign_in(client, username="legacy")
    preview = await approve_and_preview(client, first, first_headers)
    assert (await confirm(client, first, first_headers, preview)).status_code == 200
    async with async_session_factory.begin() as db:
        row = await db.get(Comment, first)
        row.state = "publishing"
        row.in_flight_at = datetime.now(UTC) - timedelta(days=1)
    post = AsyncMock()
    monkeypatch.setattr("app.services.publishing.post_top_level_comment", post)
    assert await process_pending_videos() == 0
    post.assert_not_awaited()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as other:
        second_headers = await sign_in(other, email="new@example.test")
        action = f"/api/comments/{first}/recover"
        payload = {"outcome": "verified_posted", "youtube_comment_id": "youtube-verified"}
        assert (await other.post(action, headers=second_headers, json=payload)).status_code == 404
        assert (await other.get(f"/api/comments/{first}/publish-preview")).status_code == 404
        resolved = await client.post(action, headers=first_headers, json=payload)
        assert resolved.status_code == 200
        assert resolved.json()["posting_channel_id"] == "UC_POSTER_0"
        assert resolved.json()["youtube_comment_id"] == "youtube-verified"
        own_preview = await approve_and_preview(other, second, second_headers)
        assert own_preview["posting_channel_id"] == "UC_POSTER_1"


async def test_publish_provider_returns_top_level_comment_id_and_treats_bad_json_as_uncertain(
    monkeypatch,
):
    monkeypatch.setattr(get_settings(), "youtube_api_base_url", "https://youtube.test")

    async def google(_request):
        return Response(
            200, json={"id": "thread-id", "snippet": {"topLevelComment": {"id": "comment-id"}}}
        )

    async with AsyncClient(transport=MockTransport(google)) as api:
        assert (
            await post_top_level_comment("token", "video", "exact text", client=api) == "comment-id"
        )
    async with AsyncClient(transport=MockTransport(lambda _: Response(200, text="invalid"))) as api:
        with pytest.raises(YouTubeUncertainError):
            await post_top_level_comment("token", "video", "exact text", client=api)


async def test_overdue_reservation_checks_capacity_on_dispatch_day(client, monkeypatch):
    (scheduled, used), _ = await seed_queue(video_count=2)
    headers = await sign_in(client, username="legacy")
    preview = await approve_and_preview(client, scheduled, headers)
    assert (await confirm(client, scheduled, headers, preview)).status_code == 200

    _, midnight = get_kolkata_period_bounds("day")
    dispatch_time = midnight + timedelta(seconds=10)
    async with async_session_factory.begin() as db:
        pending = await db.get(Comment, scheduled)
        pending.due_at = midnight - timedelta(seconds=20)
        posted = await db.get(Comment, used)
        posted.state = "posted"
        posted.posted_at = midnight + timedelta(seconds=5)
        posted.posting_channel_id = pending.posting_channel_id

    class AfterMidnight(datetime):
        @classmethod
        def now(cls, tz=None):
            return dispatch_time.astimezone(tz) if tz else dispatch_time.replace(tzinfo=None)

    monkeypatch.setattr("app.services.publishing.datetime", AfterMidnight)
    monkeypatch.setattr(get_settings(), "daily_publish_limit", 1)
    post = AsyncMock()
    monkeypatch.setattr("app.services.publishing.post_top_level_comment", post)
    assert await process_pending_videos() == 0
    post.assert_not_awaited()
    async with async_session_factory() as db:
        pending = await db.get(Comment, scheduled)
        assert pending.state == "approved"
        assert "Daily publishing limit" in pending.last_error
