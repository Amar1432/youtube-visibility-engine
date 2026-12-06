from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.db import async_session_factory
from app.models import Channel, Comment, CommentReply, Video
from app.services import replies as replies_service
from app.services.youtube import CommentReplyInfo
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
