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
from app.services import publishing
from app.services.oauth import encrypt_token
from app.services.publishing import count_daily_capacity_used
from app.services.youtube import YouTubeUncertainError, post_top_level_comment
from tests.test_shared_websub import setup_workspaces
from tests.test_workspace_api import sign_in
from tests.test_workspace_oauth import OAUTH, complete, mock_google, start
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


async def test_concurrent_workspace_confirmations_reserve_capacity_and_cancel(client, monkeypatch):
    (first, second), _ = await seed_queue(video_count=2)
    headers = await sign_in(client, username="legacy")
    monkeypatch.setattr(get_settings(), "daily_publish_limit", 1)
    previews = [await approve_and_preview(client, row, headers) for row in (first, second)]
    contenders = [(first, previews[0]), (first, previews[0]), (second, previews[1])]
    results = await asyncio.gather(
        *(confirm(client, row, headers, preview) for row, preview in contenders)
    )
    assert sum(result.status_code == 200 for result in results) == 1
    assert all(result.status_code in (200, 409, 429) for result in results)
    winner = next(result.json() for result in results if result.status_code == 200)
    winning_id = winner["id"]
    winning_preview = previews[(first, second).index(winning_id)]
    other_id = second if winning_id == first else first
    async with async_session_factory() as db:
        due_at = datetime.fromisoformat(winner["due_at"])
        assert await count_daily_capacity_used(db, "UC_POSTER_0", now_utc=due_at) == 1
    assert (
        await client.post(f"/api/comments/{winning_id}/cancel", headers=headers)
    ).status_code == 200
    response = await confirm(client, winning_id, headers, winning_preview)
    assert response.status_code == 409
    preview = await approve_and_preview(client, other_id, headers)
    assert (await confirm(client, other_id, headers, preview)).status_code == 200


@pytest.mark.parametrize("action", ["disconnect", "unfollow"])
async def test_publish_rechecks_owner_after_in_flight_marker(client, monkeypatch, action):
    (first, queued), (second, _) = await seed_queue(video_count=2)
    first_headers = await sign_in(client, username="legacy")
    _, revoke = mock_google(monkeypatch)
    hub = AsyncMock()
    monkeypatch.setattr("app.services.subscriptions.request_hub_subscription", hub)
    post = AsyncMock(return_value="surviving-post")
    monkeypatch.setattr("app.services.publishing.post_top_level_comment", post)
    claimed = asyncio.Event()
    resume = asyncio.Event()
    send = publishing._send_claimed_comment

    async def pause_after_marker(db, comment_id, workspace_id, video_id, marker):
        if comment_id == first:
            claimed.set()
            await resume.wait()
        return await send(db, comment_id, workspace_id, video_id, marker)

    monkeypatch.setattr(publishing, "_send_claimed_comment", pause_after_marker)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as other:
        second_headers = await sign_in(other, email="new@example.test")
        for api, row, headers in (
            (client, first, first_headers),
            (client, queued, first_headers),
            (other, second, second_headers),
        ):
            preview = await approve_and_preview(api, row, headers)
            assert (await confirm(api, row, headers, preview)).status_code == 200
        await make_due(first, second)
        worker = asyncio.create_task(process_pending_videos())
        try:
            await asyncio.wait_for(claimed.wait(), timeout=5)
            async with async_session_factory() as db:
                assert (await db.get(Comment, first)).state == "publishing"
            if action == "disconnect":
                result = await client.delete(OAUTH, headers=first_headers)
                revoke.assert_awaited_once_with("synthetic-access-0")
            else:
                [channel] = (await client.get("/api/channels")).json()
                result = await client.delete(
                    f"/api/channels/{channel['id']}", headers=first_headers
                )
                revoke.assert_not_awaited()
                assert len((await other.get("/api/channels")).json()) == 1
                assert all(call.args[1] != "unsubscribe" for call in hub.await_args_list)
            assert result.status_code == 200, result.text
            async with async_session_factory() as db:
                assert (await db.get(Comment, queued)).state == "approved"
                assert (await db.get(Comment, queued)).confirmed_text is None
                assert (await db.get(Comment, second)).state == "scheduled"
            post.assert_not_awaited()
        finally:
            resume.set()
            result_count = await asyncio.wait_for(worker, timeout=5)

        assert result_count == 1
        post.assert_awaited_once_with(
            access_token="synthetic-access-1",
            youtube_video_id="upload-0",
            text=DRAFT_TEXT,
        )
        async with async_session_factory() as db:
            cancelled = await db.get(Comment, first)
            assert cancelled.state == "approved"
            assert cancelled.in_flight_at is None and cancelled.posting_channel_id is None
            assert (await db.get(Comment, second)).state == "posted"


async def connect_channel(api, headers, code):
    [state] = (await start(api, headers))["state"]
    response = await complete(api, state, code=code)
    assert response.headers["location"] == "/settings?oauth=connected"
    settings = (await api.get("/api/settings")).json()
    assert settings["posting_channel_id"] == f"UC_{code}"
    assert not settings["publishing_enabled"]
    enabled = await api.patch("/api/settings", headers=headers, json={"publishing_enabled": True})
    assert enabled.status_code == 200, enabled.text


async def test_uncertain_timeout_follows_original_identity_through_account_swap(
    client, monkeypatch
):
    (first, queued), (second, _) = await seed_queue(video_count=2)
    first_headers = await sign_in(client, username="legacy")
    mock_google(monkeypatch)
    post = AsyncMock(side_effect=[YouTubeUncertainError("synthetic timeout"), "verified-retry"])
    monkeypatch.setattr("app.services.publishing.post_top_level_comment", post)
    for row in (first, queued):
        preview = await approve_and_preview(client, row, first_headers)
        assert (await confirm(client, row, first_headers, preview)).status_code == 200
    await make_due(first)
    assert await process_pending_videos() == 1
    assert await process_pending_videos() == 0
    post.assert_awaited_once()

    await connect_channel(client, first_headers, "replacement")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as other:
        second_headers = await sign_in(other, email="new@example.test")
        await connect_channel(other, second_headers, "POSTER_0")
        recover_path = f"/api/comments/{first}/recover"
        approve = await other.post(f"/api/comments/{second}/approve", headers=second_headers)
        assert approve.status_code == 200
        assert (await other.get(f"/api/comments/{second}/publish-preview")).status_code == 409
        assert (await client.get(f"/api/comments/{first}/publish-preview")).status_code == 409
        async with async_session_factory() as db:
            assert (await db.get(Comment, queued)).state == "approved"
            uncertain = await db.get(Comment, first)
            assert uncertain.state == "uncertain"
            assert uncertain.posting_channel_id == "UC_POSTER_0"
            assert uncertain.confirmed_text == DRAFT_TEXT
        body = {"outcome": "confirmed_not_sent"}
        assert (
            await other.post(recover_path, headers=second_headers, json=body)
        ).status_code == 404
        inconclusive = await client.post(
            recover_path,
            headers=first_headers,
            json={"outcome": "inconclusive"},
        )
        assert inconclusive.json()["state"] == "uncertain"
        released = await client.post(recover_path, headers=first_headers, json=body)
        assert released.json()["state"] == "approved"

        preview = await approve_and_preview(other, second, second_headers)
        assert (await confirm(other, second, second_headers, preview)).status_code == 200
        await make_due(second)
        assert await process_pending_videos() == 1
        assert post.await_args.kwargs["access_token"] == "access-POSTER_0"
        await connect_channel(other, second_headers, "POSTER_0")
        assert (await other.get("/api/settings")).json()["daily_used_count"] == 1
        assert (await confirm(other, second, second_headers, preview)).status_code == 409
        assert await process_pending_videos() == 0
        assert post.await_count == 2


@pytest.mark.parametrize("provider_timeout", [False, True])
async def test_success_closes_only_the_posting_workspaces_alternatives(
    client, monkeypatch, provider_timeout
):
    [first], [second] = await seed_queue()
    headers = await sign_in(client, username="legacy")
    preview = await approve_and_preview(client, first, headers)
    assert (await confirm(client, first, headers, preview)).status_code == 200
    await make_due(first)
    async with async_session_factory.begin() as db:
        primary = await db.get(Comment, first)
        alternative_state = "approved" if provider_timeout else "pending_review"
        alternative = draft(primary.workspace_id, primary.video_id, state=alternative_state)
        if provider_timeout:
            alternative.approved_at = primary.approved_at
            alternative.approved_text = alternative.text
        db.add(alternative)
        await db.flush()
        alternative_id = alternative.id

    post = AsyncMock(return_value="posted-id")
    if provider_timeout:
        post.side_effect = YouTubeUncertainError("synthetic timeout")
    monkeypatch.setattr("app.services.publishing.post_top_level_comment", post)
    assert await process_pending_videos() == 1
    if provider_timeout:
        async with async_session_factory() as db:
            assert (await db.get(Comment, alternative_id)).state == "approved"
        result = await client.post(
            f"/api/comments/{first}/recover",
            headers=headers,
            json={"outcome": "verified_posted", "youtube_comment_id": "posted-id"},
        )
        assert result.status_code == 200

    async with async_session_factory() as db:
        assert (await db.get(Comment, first)).state == "posted"
        alternative = await db.get(Comment, alternative_id)
        assert alternative.state == "superseded"
        if provider_timeout:
            assert alternative.approved_text == alternative.text
        assert (await db.get(Comment, second)).state == "pending_review"
    post.assert_awaited_once()
