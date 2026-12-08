from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.db import async_session_factory
from app.main import app
from app.models import Channel, Comment, CommentReply, OAuthAccount, User, Video, Workspace
from app.security import hash_password
from app.services import replies as replies_service
from app.services import youtube as youtube_service
from app.services.oauth import encrypt_token
from app.services.youtube import CommentReplyInfo, YouTubePublishError
from app.setup_admin import ensure_admin_user


@pytest.mark.asyncio
async def test_sync_comment_replies_stores_dedups_and_notifies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime.now(UTC)
    async with async_session_factory() as session:
        ch = Channel(
            youtube_channel_id="UC_REPLY_TEST_1",
            resolved_name="Tech Channel",
            display_name="Tech Channel",
        )
        session.add(ch)
        await session.flush()

        video = Video(
            channel_id=ch.id,
            youtube_video_id="vid_reply_1",
            title="Testing Replies",
            processing_state="ready",
            detected_at=now,
        )
        session.add(video)
        await session.flush()

        comment = Comment(
            video_id=video.id,
            tone="insightful",
            text="Great breakdown of the architecture.",
            relevance_score=90,
            originality_score=90,
            engagement_score=90,
            naturalness_score=90,
            rank_score=90,
            state="posted",
            posting_channel_id="UC_OUR_CHANNEL",
            posted_at=now,
            youtube_comment_id="yt_parent_1",
        )
        session.add(comment)
        await session.commit()
        comment_id = comment.id

    mock_fetch = AsyncMock(
        return_value={
            "yt_parent_1": [
                CommentReplyInfo(
                    youtube_reply_id="yt_reply_other",
                    author_display_name="Viewer One",
                    author_channel_id="UC_VIEWER_1",
                    text="Totally agree with this!",
                    published_at=now,
                ),
                CommentReplyInfo(
                    youtube_reply_id="yt_reply_self",
                    author_display_name="Our Channel",
                    author_channel_id="UC_OUR_CHANNEL",
                    text="Thanks for watching!",
                    published_at=now,
                ),
            ]
        }
    )
    mock_alert = AsyncMock(return_value=True)
    monkeypatch.setattr(replies_service, "fetch_comment_replies", mock_fetch)
    monkeypatch.setattr(replies_service, "send_reply_alert", mock_alert)

    first = await replies_service.sync_comment_replies()
    assert first == {"checked_comments": 1, "new_replies": 2}
    # Only the non-self reply should trigger a Telegram alert
    assert mock_alert.await_count == 1
    assert mock_alert.await_args.kwargs["author_name"] == "Viewer One"
    assert mock_alert.await_args.kwargs["youtube_reply_id"] == "yt_reply_other"

    # Second run should deduplicate and send 0 new alerts
    second = await replies_service.sync_comment_replies()
    assert second == {"checked_comments": 1, "new_replies": 0}
    assert mock_alert.await_count == 1

    async with async_session_factory() as session:
        rows = (
            await session.execute(
                select(CommentReply).where(CommentReply.comment_id == comment_id)
            )
        ).scalars().all()
        assert len(rows) == 2


@pytest.mark.asyncio
async def test_replies_exposed_in_report_and_check_replies_endpoint(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime.now(UTC)
    async with async_session_factory() as session:
        await ensure_admin_user(session, "admin", "StrongPass123!")
        ch = Channel(
            youtube_channel_id="UC_REPLY_TEST_2",
            resolved_name="AI Lab",
            display_name="AI Lab",
        )
        session.add(ch)
        await session.flush()

        video = Video(
            channel_id=ch.id,
            youtube_video_id="vid_reply_2",
            title="Report Replies Video",
            processing_state="ready",
            detected_at=now,
        )
        session.add(video)
        await session.flush()

        comment = Comment(
            video_id=video.id,
            tone="curious",
            text="How did you benchmark latency?",
            relevance_score=88,
            originality_score=88,
            engagement_score=88,
            naturalness_score=88,
            rank_score=88,
            state="posted",
            posted_at=now,
            youtube_comment_id="yt_parent_2",
        )
        session.add(comment)
        await session.commit()

    login_res = await client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "StrongPass123!"},
    )
    assert login_res.status_code == 200
    csrf = login_res.json()["csrf_token"]

    mock_fetch = AsyncMock(
        return_value={
            "yt_parent_2": [
                CommentReplyInfo(
                    youtube_reply_id="yt_reply_2a",
                    author_display_name="Creator",
                    author_channel_id="UC_CREATOR",
                    text="We used p95 over 1k requests.",
                    published_at=now,
                )
            ]
        }
    )
    monkeypatch.setattr(replies_service, "fetch_comment_replies", mock_fetch)
    monkeypatch.setattr(replies_service, "send_reply_alert", AsyncMock(return_value=True))

    check_res = await client.post(
        "/api/comments/check-replies",
        headers={"X-CSRF-Token": csrf},
    )
    assert check_res.status_code == 200
    assert check_res.json() == {"checked_comments": 1, "new_replies": 1}

    report_res = await client.get("/api/comments/report")
    assert report_res.status_code == 200
    items = report_res.json()["items"]
    assert len(items) == 1
    assert len(items[0]["replies"]) == 1
    assert items[0]["replies"][0]["author_display_name"] == "Creator"
    assert items[0]["replies"][0]["text"] == "We used p95 over 1k requests."


@pytest.mark.asyncio
async def test_multi_telegram_chat_ids_alert_and_webhook(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import httpx

    from app.config import get_settings
    from app.services import telegram as telegram_service

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "bot-token-test")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "111111, 222222")
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "webhook-secret-test")
    get_settings.cache_clear()

    sent_chat_ids: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        body = json.loads(request.content.decode())
        sent_chat_ids.append(str(body["chat_id"]))
        return httpx.Response(200, json={"ok": True})

    try:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as mock_client:
            ok = await telegram_service.send_reply_alert(
                channel_name="Chan",
                video_title="Vid",
                youtube_video_id="vid12345678",
                original_comment="Nice!",
                author_name="User",
                reply_text="Thanks!",
                youtube_reply_id="rep_1",
                client=mock_client,
            )
        assert ok is True
        assert sent_chat_ids == ["111111", "222222"]

        # Second chat ID is authorized on webhook
        res_ok = await client.post(
            "/telegram/webhook",
            headers={"X-Telegram-Bot-Api-Secret-Token": "webhook-secret-test"},
            json={"message": {"chat": {"id": 222222}, "from": {"id": 222222}, "text": "hello"}},
        )
        assert res_ok.status_code == 200

        # Unlisted chat ID is rejected
        res_denied = await client.post(
            "/telegram/webhook",
            headers={"X-Telegram-Bot-Api-Secret-Token": "webhook-secret-test"},
            json={"message": {"chat": {"id": 999999}, "from": {"id": 999999}, "text": "/like abc"}},
        )
        assert res_denied.status_code == 403
    finally:
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_post_comment_reply_youtube_client_and_error_mapping() -> None:
    captured: list[tuple[str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        body = json.loads(request.content.decode())
        captured.append((str(request.url), body))
        if body["snippet"]["textOriginal"] == "disabled":
            return httpx.Response(
                403,
                json={"error": {"errors": [{"reason": "commentsDisabled"}]}},
            )
        return httpx.Response(
            200,
            json={
                "id": "yt_created_reply_1",
                "snippet": {
                    "authorDisplayName": "My Channel",
                    "authorChannelId": {"value": "UC_MY_CHANNEL"},
                    "textOriginal": body["snippet"]["textOriginal"],
                    "publishedAt": "2026-12-08T10:00:00Z",
                },
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as mock_client:
        reply = await youtube_service.post_comment_reply(
            access_token="tok-123",
            parent_youtube_comment_id="yt_parent_comment_1",
            text="@Viewer Glad that helped!",
            client=mock_client,
        )
        assert reply.youtube_reply_id == "yt_created_reply_1"
        assert reply.author_display_name == "My Channel"
        assert reply.author_channel_id == "UC_MY_CHANNEL"
        assert reply.text == "@Viewer Glad that helped!"
        assert captured[0][0].endswith("/comments?part=snippet")
        assert captured[0][1] == {
            "snippet": {
                "parentId": "yt_parent_comment_1",
                "textOriginal": "@Viewer Glad that helped!",
            }
        }

        with pytest.raises(YouTubePublishError) as exc_info:
            await youtube_service.post_comment_reply(
                access_token="tok-123",
                parent_youtube_comment_id="yt_parent_comment_1",
                text="disabled",
                client=mock_client,
            )
        assert exc_info.value.category == "disabled_comments"


@pytest.mark.asyncio
async def test_reply_to_comment_thread_route_guards_isolation_and_dedup(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime.now(UTC)
    async with async_session_factory() as session:
        await ensure_admin_user(session, "admin", "correct-horse-battery")
        ch = Channel(
            youtube_channel_id="UC_THREAD_SRC",
            resolved_name="Source",
            display_name="Source",
        )
        session.add(ch)
        await session.flush()

        video = Video(
            channel_id=ch.id,
            youtube_video_id="vid_thread_1",
            title="Thread Video",
            processing_state="ready",
            detected_at=now,
        )
        session.add(video)
        await session.flush()

        posted_comment = Comment(
            video_id=video.id,
            tone="insightful",
            text="Original posted insight.",
            relevance_score=90,
            originality_score=90,
            engagement_score=90,
            naturalness_score=90,
            rank_score=90,
            state="posted",
            posting_channel_id="UC_OUR_CHANNEL",
            posted_at=now,
            youtube_comment_id="yt_thread_root_1",
        )
        approved_comment = Comment(
            video_id=video.id,
            tone="curious",
            text="Not posted yet.",
            relevance_score=80,
            originality_score=80,
            engagement_score=80,
            naturalness_score=80,
            rank_score=80,
            state="approved",
        )
        account = OAuthAccount(
            workspace_id=None,
            posting_channel_id="UC_OUR_CHANNEL",
            posting_channel_name="Our Channel",
            encrypted_access_token=encrypt_token("valid-access"),
            encrypted_refresh_token=encrypt_token("valid-refresh"),
            token_expires_at=now + timedelta(hours=1),
            publishing_enabled=False,
        )
        other_user = User(
            email="outsider@example.test",
            email_verified_at=now,
            password_hash=hash_password("outsider-pass-1234"),
        )
        session.add_all([posted_comment, approved_comment, account, other_user])
        await session.flush()
        session.add(Workspace(owner_user_id=other_user.id))
        await session.commit()
        posted_id = posted_comment.id
        approved_id = approved_comment.id
        account_id = account.id

    login_res = await client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "correct-horse-battery"},
    )
    csrf = login_res.json()["csrf_token"]

    # CSRF required
    assert (
        await client.post(f"/api/comments/{posted_id}/replies", json={"text": "Hello"})
    ).status_code == 403

    # Empty whitespace rejected
    assert (
        await client.post(
            f"/api/comments/{posted_id}/replies",
            headers={"X-CSRF-Token": csrf},
            json={"text": "   "},
        )
    ).status_code == 422

    # Unposted comment cannot receive replies
    assert (
        await client.post(
            f"/api/comments/{approved_id}/replies",
            headers={"X-CSRF-Token": csrf},
            json={"text": "Reply before publish"},
        )
    ).status_code == 409

    # Publishing switch disabled returns 400
    assert (
        await client.post(
            f"/api/comments/{posted_id}/replies",
            headers={"X-CSRF-Token": csrf},
            json={"text": "Publishing disabled"},
        )
    ).status_code == 400

    # Enable publishing
    async with async_session_factory.begin() as session:
        acc = await session.get(OAuthAccount, account_id)
        acc.publishing_enabled = True

    # Other workspace cannot reply to admin's comment thread
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as other:
        other_login = await other.post(
            "/api/auth/login",
            json={"email": "outsider@example.test", "password": "outsider-pass-1234"},
        )
        other_csrf = other_login.json()["csrf_token"]
        assert (
            await other.post(
                f"/api/comments/{posted_id}/replies",
                headers={"X-CSRF-Token": other_csrf},
                json={"text": "Cross-tenant reply"},
            )
        ).status_code == 404

    post_reply_mock = AsyncMock(
        return_value=CommentReplyInfo(
            youtube_reply_id="yt_reply_created_99",
            author_display_name="Our Channel",
            author_channel_id="UC_OUR_CHANNEL",
            text="@Viewer Thanks for watching!",
            published_at=now,
        )
    )
    monkeypatch.setattr("app.routes.comments.post_comment_reply", post_reply_mock)

    reply_res = await client.post(
        f"/api/comments/{posted_id}/replies",
        headers={"X-CSRF-Token": csrf},
        json={"text": "  @Viewer Thanks for watching!  "},
    )
    assert reply_res.status_code == 201
    reply_json = reply_res.json()
    assert reply_json["youtube_reply_id"] == "yt_reply_created_99"
    assert reply_json["author_display_name"] == "Our Channel"
    assert reply_json["text"] == "@Viewer Thanks for watching!"
    post_reply_mock.assert_awaited_once_with(
        access_token="valid-access",
        parent_youtube_comment_id="yt_thread_root_1",
        text="@Viewer Thanks for watching!",
    )

    # Reply appears in both report and queue reads immediately
    report_items = (await client.get("/api/comments/report")).json()["items"]
    posted_report = next(item for item in report_items if item["id"] == posted_id)
    assert len(posted_report["replies"]) == 1
    assert posted_report["replies"][0]["youtube_reply_id"] == "yt_reply_created_99"
    queue_groups = (await client.get("/api/comments")).json()
    posted_queue = next(c for c in queue_groups[0]["comments"] if c["id"] == posted_id)
    assert posted_queue["replies"][0]["youtube_reply_id"] == "yt_reply_created_99"

    # Subsequent sync sees the same YouTube reply and deduplicates cleanly without self-alerting
    monkeypatch.setattr(
        replies_service,
        "fetch_comment_replies",
        AsyncMock(
            return_value={
                "yt_thread_root_1": [
                    CommentReplyInfo(
                        youtube_reply_id="yt_reply_created_99",
                        author_display_name="Our Channel",
                        author_channel_id="UC_OUR_CHANNEL",
                        text="@Viewer Thanks for watching!",
                        published_at=now,
                    )
                ]
            }
        ),
    )
    mock_alert = AsyncMock(return_value=True)
    monkeypatch.setattr(replies_service, "send_reply_alert", mock_alert)
    sync_result = await replies_service.sync_comment_replies(force=True)
    assert sync_result == {"checked_comments": 1, "new_replies": 0}
    mock_alert.assert_not_awaited()

    # YouTube publish error maps cleanly (e.g. comments disabled -> 409)
    monkeypatch.setattr(
        "app.routes.comments.post_comment_reply",
        AsyncMock(side_effect=YouTubePublishError("disabled_comments", "Comments disabled")),
    )
    err_res = await client.post(
        f"/api/comments/{posted_id}/replies",
        headers={"X-CSRF-Token": csrf},
        json={"text": "Second reply"},
    )
    assert err_res.status_code == 409
