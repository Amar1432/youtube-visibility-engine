import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, update

from app.config import get_settings
from app.db import async_session_factory
from app.jobs import cleanup_stored_youtube_data, process_pending_videos
from app.main import app
from app.models import (
    AppSettings,
    Channel,
    Comment,
    CommentReply,
    User,
    Video,
    Workspace,
    WorkspaceFollow,
    WorkspaceVideo,
)
from app.services.nebius import NebiusTransientError
from app.services.replies import poll_workspace_replies
from app.services.youtube import (
    CommentReplyInfo,
    YouTubeChannelInfo,
    YouTubeTransientError,
    YouTubeVideoMetadata,
)
from tests.test_channels_websub_videos import _atom_payload, _sign_body
from tests.test_shared_websub import setup_workspaces, verify
from tests.test_workspace_api import sign_in

VIDEO_ID = "shared-upload"
SOURCE_ID = "UC_SHARED"
DRAFT_TEXT = (
    "Which herbs would you start with if the balcony only gets an hour "
    "of direct sunlight in the morning?"
)


def metadata(published_at):
    return YouTubeVideoMetadata(
        VIDEO_ID,
        SOURCE_ID,
        "Shared source",
        "Growing Herbs on a Shaded Balcony",
        "How to grow basil, mint, and parsley with limited morning sun.",
        published_at,
        10,
        "public",
    )


def draft_output(topic):
    return {
        "context": {
            "topic": topic,
            "content_style": "Practical guide",
            "key_points": ["Limited direct sunlight"],
        },
        "comments": [
            {
                "type": "curious",
                "text": DRAFT_TEXT,
                "relevance": 94,
                "originality": 74,
                "engagement": 84,
                "naturalness": 92,
            }
        ],
    }


async def deliver_upload(client, other, monkeypatch):
    await setup_workspaces()
    first_headers = await sign_in(client, username="legacy")
    second_headers = await sign_in(other, email="new@example.test")
    monkeypatch.setattr(
        "app.routes.channels.fetch_channel_info",
        AsyncMock(return_value=YouTubeChannelInfo(SOURCE_ID, "Shared source")),
    )
    hub = AsyncMock()
    monkeypatch.setattr("app.services.subscriptions.request_hub_subscription", hub)
    for api, headers, category in (
        (client, first_headers, "Balcony gardening"),
        (other, second_headers, "Growing herbs"),
    ):
        response = await api.post(
            "/api/channels",
            headers=headers,
            json={"youtube_channel_id": SOURCE_ID, "category": category},
        )
        assert response.status_code == 201
    assert (await verify(client, "subscribe", "120")).status_code == 200
    upload_time = datetime.now(UTC)
    body = _atom_payload(SOURCE_ID, VIDEO_ID)
    secret = hub.await_args.kwargs["hub_secret"]
    signed = {"X-Hub-Signature": _sign_body(body, secret)}
    assert (await client.post("/webhook", content=body, headers=signed)).status_code == 202
    return response.json()["id"], first_headers, second_headers, upload_time, body, secret


async def test_upload_fans_out_once_with_private_settings_and_reviews(client, monkeypatch):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as other:
        source, first_headers, second_headers, upload_time, body, secret = await deliver_upload(
            client, other, monkeypatch
        )
        async with async_session_factory.begin() as db:
            first, second = (await db.scalars(select(Workspace).order_by(Workspace.id))).all()
            db.add_all(
                (
                    AppSettings(
                        workspace_id=first.id,
                        comment_language="hindi",
                        custom_generation_prompt="Focus on morning sunlight",
                    ),
                    AppSettings(
                        workspace_id=second.id,
                        comment_language="english",
                        custom_generation_prompt="Focus on seed selection",
                    ),
                )
            )
            late = User(
                email="late@example.test",
                email_verified_at=upload_time,
                password_hash=(await db.get(User, first.owner_user_id)).password_hash,
            )
            db.add(late)
            await db.flush()
            late_workspace = Workspace(owner_user_id=late.id)
            db.add(late_workspace)
            await db.flush()
            db.add(
                WorkspaceFollow(
                    workspace_id=late_workspace.id, channel_id=source, display_name="Late follower"
                )
            )

        fetch = AsyncMock(return_value=metadata(upload_time))
        model = AsyncMock(side_effect=[draft_output("First topic"), draft_output("Second topic")])
        alert = AsyncMock()
        monkeypatch.setattr("app.jobs.fetch_video_metadata", fetch)
        monkeypatch.setattr("app.services.draft_generation.generate_initial_drafts", model)
        monkeypatch.setattr("app.services.draft_generation.send_drafts_alert", alert)
        assert await process_pending_videos() == 3
        fetch.assert_awaited_once_with(VIDEO_ID)
        alert.assert_not_awaited()
        assert [(call.args[1], call.kwargs) for call in model.await_args_list] == [
            (
                "Balcony gardening",
                {"comment_language": "hindi", "custom_prompt": "Focus on morning sunlight"},
            ),
            (
                "Growing herbs",
                {"comment_language": "english", "custom_prompt": "Focus on seed selection"},
            ),
        ]

        for replay in (body, body.replace(b"</entry>", b"<title>Updated title</title></entry>")):
            signed = {"X-Hub-Signature": _sign_body(replay, secret)}
            assert (
                await client.post("/webhook", content=replay, headers=signed)
            ).status_code == 202
        assert await process_pending_videos() == 0
        assert fetch.await_count == 1 and model.await_count == 2

        for api, topic in ((client, "First topic"), (other, "Second topic")):
            [review] = (await api.get("/api/comments")).json()
            [comment] = review["comments"]
            assert comment["text"] == DRAFT_TEXT
            assert review["context_json"]["topic"] == topic
            analytics = (await api.get("/api/analytics", params={"period": "month"})).json()
            assert (analytics["videos_detected"], analytics["comments_generated"]) == (1, 1)
        [review] = (await client.get("/api/comments")).json()
        path = f"/api/comments/{review['comments'][0]['id']}/approve"
        assert (await other.post(path, headers=second_headers)).status_code == 404
        assert (await client.post(path, headers=first_headers)).status_code == 200

        await sign_in(other, email="late@example.test")
        assert (await other.get("/api/videos")).json() == []


async def test_workspace_claim_retries_and_discards_result_after_unfollow(client, monkeypatch):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as other:
        source, first_headers, _, upload_time, _, _ = await deliver_upload(
            client, other, monkeypatch
        )
        fetch = AsyncMock(side_effect=[YouTubeTransientError("try again"), metadata(upload_time)])
        monkeypatch.setattr("app.jobs.fetch_video_metadata", fetch)
        assert await process_pending_videos() == 1
        assert await process_pending_videos() == 0
        async with async_session_factory.begin() as db:
            assert await db.scalar(select(WorkspaceVideo.video_id)) is None
            await db.execute(update(Video).values(next_retry_at=upload_time))

        generating = asyncio.Event()
        released = asyncio.Event()

        async def generate(title, category, description, **kwargs):
            if category == "Balcony gardening":
                generating.set()
                await released.wait()
                return draft_output("Removed")
            raise NebiusTransientError("try again")

        monkeypatch.setattr("app.services.draft_generation.generate_initial_drafts", generate)
        worker = asyncio.create_task(process_pending_videos())
        try:
            await asyncio.wait_for(generating.wait(), timeout=5)
            assert (
                await client.delete(f"/api/channels/{source}", headers=first_headers)
            ).status_code == 200
        finally:
            released.set()
            await worker

        async with async_session_factory.begin() as db:
            first, second = (
                await db.scalars(select(WorkspaceVideo).order_by(WorkspaceVideo.workspace_id))
            ).all()
            assert first.processing_state == "skipped"
            assert second.processing_state == "eligible"
            assert second.retry_count == 1 and second.next_retry_at > upload_time
            assert await db.scalar(select(Comment.id)) is None
            # Simulate a worker stopping after committing its next claim.
            second.processing_state = "generating"
            second.claimed_at = upload_time - timedelta(minutes=5)

        monkeypatch.setattr(
            "app.services.draft_generation.generate_initial_drafts",
            AsyncMock(return_value=draft_output("Remaining")),
        )
        assert await process_pending_videos() == 1
        assert fetch.await_count == 2
        assert (await client.get("/api/comments")).json() == []
        [review] = (await other.get("/api/comments")).json()
        assert review["context_json"]["topic"] == "Remaining"


async def test_workspace_polling_and_retention_respect_owner_state(client, monkeypatch):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as other:
        source, first_headers, second_headers, upload_time, _, _ = await deliver_upload(
            client, other, monkeypatch
        )
        fetch = AsyncMock(return_value=metadata(upload_time))
        monkeypatch.setattr("app.jobs.fetch_video_metadata", fetch)
        monkeypatch.setattr(
            "app.services.draft_generation.generate_initial_drafts",
            AsyncMock(return_value=draft_output("Private review")),
        )
        await process_pending_videos()
        async with async_session_factory.begin() as db:
            first, second = (await db.scalars(select(Comment).order_by(Comment.workspace_id))).all()
            for draft in (first, second):
                draft.state = "posted"
                draft.youtube_comment_id = f"comment-{draft.workspace_id}"
                draft.posting_channel_id = f"posting-channel-{draft.workspace_id}"
                draft.posted_at = upload_time
            first_settings = await db.scalar(
                select(AppSettings).where(AppSettings.workspace_id == first.workspace_id)
            )
            first_settings.reply_polling_enabled = False
            second_post_id = second.youtube_comment_id

        replies = AsyncMock(
            return_value={
                second_post_id: [
                    CommentReplyInfo("reply-id", "Reader", "UC_READER", "Thanks!", upload_time)
                ],
            }
        )
        monkeypatch.setattr("app.services.replies.fetch_comment_replies", replies)
        await poll_workspace_replies()
        await poll_workspace_replies()
        replies.assert_awaited_once_with([second_post_id])
        async with async_session_factory.begin() as db:
            reply = (await db.scalars(select(CommentReply))).one()
            assert (await db.get(Comment, reply.comment_id)).youtube_comment_id == second_post_id
            first, second = (
                await db.scalars(select(WorkspaceVideo).order_by(WorkspaceVideo.workspace_id))
            ).all()
            first.last_error = "Expired detail"
            second.last_error = "Recent detail"
            first.detected_at = upload_time - timedelta(days=45)
            await db.execute(update(Video).values(updated_at=upload_time - timedelta(days=45)))

        assert (
            await client.delete(f"/api/channels/{source}", headers=first_headers)
        ).status_code == 200
        stats = await cleanup_stored_youtube_data(now_utc=upload_time)
        assert stats == {"cleared_retries": 1, "refreshed": 1, "scrubbed": 0}
        assert fetch.await_count == 2
        assert (
            await other.delete(f"/api/channels/{source}", headers=second_headers)
        ).status_code == 200
        async with async_session_factory.begin() as db:
            await db.execute(update(Video).values(updated_at=upload_time - timedelta(days=45)))
        stats = await cleanup_stored_youtube_data(now_utc=upload_time)
        assert stats == {"cleared_retries": 0, "refreshed": 0, "scrubbed": 1}
        assert fetch.await_count == 2
        async with async_session_factory() as db:
            first, second = (
                await db.scalars(select(WorkspaceVideo).order_by(WorkspaceVideo.workspace_id))
            ).all()
            assert first.last_error is None and second.last_error == "Recent detail"
            assert (await db.get(Video, second.video_id)).title is None
            assert len((await db.scalars(select(Comment))).all()) == 2


async def test_copied_pending_video_resumes_after_legacy_migration(client, monkeypatch):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as other:
        source, _, _, upload_time, _, _ = await deliver_upload(client, other, monkeypatch)
        async with async_session_factory.begin() as db:
            video = (await db.scalars(select(Video))).one()
            video.processing_state = "processing"
            owner = await db.scalar(select(Workspace).join(User).where(User.username == "legacy"))
            db.add(
                WorkspaceVideo(
                    workspace_id=owner.id,
                    video_id=video.id,
                    channel_id=source,
                    detected_at=video.detected_at,
                    processing_state="pending",
                )
            )
        fetch = AsyncMock(return_value=metadata(upload_time))
        monkeypatch.setattr("app.jobs.fetch_video_metadata", fetch)
        monkeypatch.setattr(
            "app.services.draft_generation.generate_initial_drafts",
            AsyncMock(return_value=draft_output("Recovered upload")),
        )
        assert await process_pending_videos() == 3
        fetch.assert_awaited_once_with(VIDEO_ID)
        for api in (client, other):
            [review] = (await api.get("/api/comments")).json()
            assert review["context_json"]["topic"] == "Recovered upload"


async def test_concurrent_additions_respect_independent_follow_limits(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "workspace_follow_limit", 1)
    await setup_workspaces()
    headers = await sign_in(client, username="legacy")
    fetch = AsyncMock(side_effect=lambda identifier: YouTubeChannelInfo(identifier, identifier))
    monkeypatch.setattr("app.routes.channels.fetch_channel_info", fetch)
    monkeypatch.setattr("app.services.subscriptions.request_hub_subscription", AsyncMock())

    first, second = await asyncio.gather(
        *(
            client.post("/api/channels", headers=headers, json={"youtube_channel_id": source})
            for source in ("UC_FIRST", "UC_SECOND")
        )
    )
    assert sorted(result.status_code for result in (first, second)) == [201, 409]
    assert fetch.await_count == 1
    [follow] = (await client.get("/api/channels")).json()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as other:
        other_headers = await sign_in(other, email="new@example.test")
        status = await other.post(
            "/api/channels",
            headers=other_headers,
            json={"youtube_channel_id": follow["youtube_channel_id"]},
        )
        assert status.status_code == 201
        assert (
            await client.delete(f"/api/channels/{follow['id']}", headers=headers)
        ).status_code == 200
        assert (
            await client.post(
                "/api/channels", headers=headers, json={"youtube_channel_id": "UC_REPLACEMENT"}
            )
        ).status_code == 201
        assert (await other.get("/api/channels")).json()[0]["id"] == follow["id"]


async def test_generation_batches_rotate_and_limits_resume_after_reset(client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "video_generation_batch_size", 1)
    monkeypatch.setattr(settings, "workspace_daily_generation_limit", 1)
    await setup_workspaces()
    first_headers = await sign_in(client, username="legacy")
    now = datetime.now(UTC)
    async with async_session_factory.begin() as db:
        first, second = (await db.scalars(select(Workspace).order_by(Workspace.id))).all()
        source = Channel(
            youtube_channel_id=SOURCE_ID,
            resolved_name="Shared",
            display_name="Shared",
            is_active=False,
        )
        db.add(source)
        await db.flush()
        for owner, category in ((first, "First"), (second, "Second")):
            db.add(
                WorkspaceFollow(
                    workspace_id=owner.id,
                    channel_id=source.id,
                    display_name="Shared",
                    category=category,
                    monitoring_started_at=now - timedelta(hours=1),
                )
            )
        for index, owner in enumerate((first, first, second)):
            detected = now + timedelta(seconds=index)
            video = Video(
                youtube_video_id=f"{VIDEO_ID}-{index}",
                channel_id=source.id,
                processing_state="shared:eligible",
                published_at=detected,
                detected_at=detected,
                title="Growing Herbs on a Shaded Balcony",
            )
            db.add(video)
            await db.flush()
            db.add(
                WorkspaceVideo(
                    workspace_id=owner.id,
                    video_id=video.id,
                    channel_id=source.id,
                    processing_state="eligible",
                    detected_at=detected,
                )
            )
        first_id = first.id

    model = AsyncMock(return_value=draft_output("Queued"))
    replacement = AsyncMock(return_value=draft_output("Replacement"))
    monkeypatch.setattr("app.services.draft_generation.generate_initial_drafts", model)
    monkeypatch.setattr("app.routes.comments.request_replacement_drafts", replacement)
    monkeypatch.setattr(
        "app.services.draft_generation.request_replacement_drafts",
        AsyncMock(return_value={"comments": []}),
    )
    assert await process_pending_videos() == 1
    assert model.await_args.args[1] == "First"
    [queued, ready] = (await client.get("/api/videos")).json()
    assert ready["processing_state"] == "ready"
    assert queued["processing_state"] == "generation_limited"
    resumes_at = datetime.fromisoformat(queued["next_retry_at"])
    local_now = now.astimezone(ZoneInfo("Asia/Kolkata"))
    assert resumes_at.date() == local_now.date() + timedelta(days=1)
    assert (resumes_at.hour, resumes_at.minute) == (0, 0)
    [review] = (await client.get("/api/comments")).json()
    response = await client.post(
        f"/api/comments/{review['comments'][0]['id']}/regenerate", headers=first_headers
    )
    assert response.status_code == 429
    assert int(response.headers["Retry-After"]) > 0
    replacement.assert_not_awaited()

    # Raise the cap to prove queue order is fair even with capacity left in the older queue.
    monkeypatch.setattr(settings, "workspace_daily_generation_limit", 2)
    assert await process_pending_videos() == 1
    assert model.await_args.args[1] == "Second"
    monkeypatch.setattr(settings, "workspace_daily_generation_limit", 1)
    assert await process_pending_videos() == 0

    async with async_session_factory.begin() as db:
        workspace = await db.get(Workspace, first_id)
        workspace.generation_day = local_now.date() - timedelta(days=1)
    assert await process_pending_videos() == 1
    assert model.await_args.args[1] == "First"


async def test_metadata_batches_retry_and_stop_after_last_eligible_follower_leaves(
    client, monkeypatch
):
    monkeypatch.setattr(get_settings(), "video_metadata_batch_size", 1)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as other:
        source, first_headers, second_headers, upload_time, _, _ = await deliver_upload(
            client, other, monkeypatch
        )
        async with async_session_factory.begin() as db:
            db.add(
                Video(
                    youtube_video_id="another",
                    channel_id=source,
                    processing_state="received",
                    detected_at=upload_time + timedelta(seconds=5),
                )
            )
        fetch = AsyncMock(side_effect=YouTubeTransientError("try again"))
        monkeypatch.setattr("app.jobs.fetch_video_metadata", fetch)
        assert await process_pending_videos() == 1
        fetch.assert_awaited_once_with(VIDEO_ID)
        for api in (client, other):
            [channel] = (await api.get("/api/channels")).json()
            assert channel["metadata_retry_at"] is not None
        for api, headers in ((client, first_headers), (other, second_headers)):
            assert (await api.delete(f"/api/channels/{source}", headers=headers)).status_code == 200

        assert await process_pending_videos() == 1
        async with async_session_factory.begin() as db:
            await db.execute(
                update(Video)
                .where(Video.youtube_video_id == VIDEO_ID)
                .values(next_retry_at=upload_time)
            )
        assert await process_pending_videos() == 1
        assert fetch.await_count == 1
        async with async_session_factory() as db:
            assert set((await db.scalars(select(Video.processing_state))).all()) == {
                "shared:skipped"
            }
            assert await db.scalar(select(WorkspaceVideo.video_id)) is None


async def test_failed_manual_regeneration_still_consumes_owner_budget(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "workspace_daily_generation_limit", 2)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as other:
        _, first_headers, _, upload_time, _, _ = await deliver_upload(client, other, monkeypatch)
        monkeypatch.setattr(
            "app.jobs.fetch_video_metadata", AsyncMock(return_value=metadata(upload_time))
        )
        monkeypatch.setattr(
            "app.services.draft_generation.generate_initial_drafts",
            AsyncMock(return_value=draft_output("First upload")),
        )
        await process_pending_videos()
        [review] = (await client.get("/api/comments")).json()
        comment_id = review["comments"][0]["id"]
        failed_model = AsyncMock(side_effect=NebiusTransientError("model unavailable"))
        monkeypatch.setattr("app.routes.comments.request_replacement_drafts", failed_model)
        retry = f"/api/comments/{comment_id}/regenerate"
        assert (await client.post(retry, headers=first_headers)).status_code == 502
        assert (await client.post(retry, headers=first_headers)).status_code == 429
        failed_model.assert_awaited_once()
        [review] = (await client.get("/api/comments")).json()
        assert review["comments"][0]["id"] == comment_id
        async with async_session_factory() as db:
            counts = await db.scalars(select(Workspace.generation_attempts).order_by(Workspace.id))
            assert counts.all() == [2, 1]
