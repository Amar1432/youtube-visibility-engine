from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.db import async_session_factory
from app.jobs import cleanup_stored_youtube_data, process_pending_videos
from app.main import app
from app.models import (
    AppSettings,
    Channel,
    Comment,
    CommentReply,
    OAuthAccount,
    Subscription,
    TelegramAlert,
    TelegramBinding,
    TelegramUpdate,
    User,
    Video,
    Workspace,
    WorkspaceFollow,
    WorkspaceVideo,
)
from app.security import hash_password
from app.services.oauth import encrypt_token
from app.services.publishing import count_daily_capacity_used, dispatch_due_comments
from app.services.replies import sync_comment_replies


async def _create_verified_user(email: str, password: str = "StrongPass123!") -> tuple[int, int]:
    async with async_session_factory.begin() as db:
        user = User(
            email=email,
            email_verified_at=datetime.now(UTC),
            password_hash=hash_password(password),
            is_active=True,
        )
        db.add(user)
        await db.flush()
        workspace = Workspace(owner_user_id=user.id)
        db.add(workspace)
        await db.flush()
        return user.id, workspace.id


async def _login(client: AsyncClient, email: str, password: str = "StrongPass123!") -> str:
    resp = await client.post("/api/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200
    return resp.json()["csrf_token"]


@pytest.mark.asyncio
async def test_public_notices_and_closure_validation(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SUPPORT_CONTACT", "support@example.test")
    from app.config import get_settings

    get_settings.cache_clear()
    try:
        notices = await client.get("/api/auth/notices")
        assert notices.status_code == 200
        assert notices.json() == {
            "support_contact": "support@example.test",
            "retry_detail_retention_days": 7,
            "youtube_data_retention_days": 30,
            "closed_account_retention_days": 30,
            "public_signup_enabled": False,
        }
    finally:
        get_settings.cache_clear()

    user_id, _ = await _create_verified_user("close-check@example.test")
    csrf = await _login(client, "close-check@example.test")

    unconfirmed = await client.post(
        "/api/auth/close",
        headers={"X-CSRF-Token": csrf},
        json={"password": "StrongPass123!", "confirm": False},
    )
    assert unconfirmed.status_code == 422

    wrong_pw = await client.post(
        "/api/auth/close",
        headers={"X-CSRF-Token": csrf},
        json={"password": "WrongPassword123!", "confirm": True},
    )
    assert wrong_pw.status_code == 403

    closed = await client.post(
        "/api/auth/close",
        headers={"X-CSRF-Token": csrf},
        json={"password": "StrongPass123!", "confirm": True},
    )
    assert closed.status_code == 200
    assert closed.json()["status"] == "closed"
    assert (await client.get("/api/auth/me")).status_code == 401

    async with async_session_factory() as db:
        assert await db.get(User, user_id) is None


@pytest.mark.asyncio
async def test_account_closure_revokes_integrations_and_purges_after_retention(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = datetime.now(UTC)
    user_a_id, ws_a_id = await _create_verified_user("alice@example.test")
    user_b_id, ws_b_id = await _create_verified_user("bob@example.test")

    async with async_session_factory.begin() as db:
        shared_ch = Channel(
            youtube_channel_id="UC_SHARED_CLOSE",
            resolved_name="Shared Channel",
            display_name="Shared Channel",
            is_active=False,
        )
        only_a_ch = Channel(
            youtube_channel_id="UC_ONLY_ALICE",
            resolved_name="Alice Only",
            display_name="Alice Only",
            is_active=False,
        )
        db.add_all([shared_ch, only_a_ch])
        await db.flush()

        db.add_all([
            Subscription(
                channel_id=shared_ch.id,
                topic_url="https://www.youtube.com/xml/feeds/videos.xml?channel_id=UC_SHARED_CLOSE",
                status="subscribed",
                hub_secret="sec-shared",
                lease_expires_at=now + timedelta(days=4),
                next_renewal_at=now + timedelta(days=3),
            ),
            Subscription(
                channel_id=only_a_ch.id,
                topic_url="https://www.youtube.com/xml/feeds/videos.xml?channel_id=UC_ONLY_ALICE",
                status="subscribed",
                hub_secret="sec-only-a",
                lease_expires_at=now + timedelta(days=4),
                next_renewal_at=now + timedelta(days=3),
            ),
            WorkspaceFollow(
                workspace_id=ws_a_id,
                channel_id=shared_ch.id,
                display_name="Shared A",
                is_active=True,
                monitoring_started_at=now - timedelta(days=1),
            ),
            WorkspaceFollow(
                workspace_id=ws_a_id,
                channel_id=only_a_ch.id,
                display_name="Only A",
                is_active=True,
                monitoring_started_at=now - timedelta(days=1),
            ),
            WorkspaceFollow(
                workspace_id=ws_b_id,
                channel_id=shared_ch.id,
                display_name="Shared B",
                is_active=True,
                monitoring_started_at=now - timedelta(days=1),
            ),
            AppSettings(workspace_id=ws_a_id, custom_generation_prompt="Alice private prompt"),
            OAuthAccount(
                workspace_id=ws_a_id,
                posting_channel_id="UC_ALICE_POSTER",
                posting_channel_name="Alice Poster",
                encrypted_access_token=encrypt_token("alice-access"),
                encrypted_refresh_token=encrypt_token("alice-refresh"),
                publishing_enabled=True,
            ),
            TelegramBinding(
                workspace_id=ws_a_id,
                bot_id=777,
                bot_username="alice_bot",
                encrypted_token=encrypt_token("777:alice-telegram-token"),
                webhook_id=uuid4(),
                webhook_secret_digest="digest",
                chat_id=9001,
                chat_confirmed_at=now,
            ),
        ])
        await db.flush()

        db.add_all([
            TelegramAlert(
                workspace_id=ws_a_id,
                kind="drafts",
                target_id=1,
                webhook_id=uuid4(),
                chat_id=9001,
                chat_confirmed_at=now,
                due_at=now,
                expires_at=now + timedelta(hours=1),
            ),
            TelegramUpdate(
                workspace_id=ws_a_id,
                webhook_id=uuid4(),
                update_id=1,
                received_at=now,
            ),
        ])

        shared_vid = Video(
            channel_id=shared_ch.id,
            youtube_video_id="vid_shared_1",
            title="Shared Video",
            processing_state="shared:eligible",
            published_at=now,
            detected_at=now,
        )
        queued_vid = Video(
            channel_id=only_a_ch.id,
            youtube_video_id="vid_only_a_1",
            title="Alice Queued Video",
            processing_state="shared:eligible",
            published_at=now,
            detected_at=now,
        )
        db.add_all([shared_vid, queued_vid])
        await db.flush()

        db.add_all([
            WorkspaceVideo(
                workspace_id=ws_a_id,
                video_id=shared_vid.id,
                channel_id=shared_ch.id,
                processing_state="ready",
                detected_at=now,
            ),
            WorkspaceVideo(
                workspace_id=ws_a_id,
                video_id=queued_vid.id,
                channel_id=only_a_ch.id,
                processing_state="pending",
                detected_at=now,
            ),
            WorkspaceVideo(
                workspace_id=ws_b_id,
                video_id=shared_vid.id,
                channel_id=shared_ch.id,
                processing_state="ready",
                detected_at=now,
            ),
        ])
        await db.flush()

        posted_a = Comment(
            workspace_id=ws_a_id,
            video_id=shared_vid.id,
            tone="insightful",
            text="Alice posted secret draft",
            relevance_score=90,
            originality_score=90,
            engagement_score=90,
            naturalness_score=90,
            rank_score=90,
            state="posted",
            posting_channel_id="UC_ALICE_POSTER",
            posting_identity="Alice Poster",
            posted_at=now,
            youtube_comment_id="yt_alice_1",
        )
        scheduled_a = Comment(
            workspace_id=ws_a_id,
            video_id=queued_vid.id,
            tone="curious",
            text="Alice scheduled draft",
            relevance_score=85,
            originality_score=85,
            engagement_score=85,
            naturalness_score=85,
            rank_score=85,
            state="scheduled",
            posting_channel_id="UC_ALICE_POSTER",
            due_at=now - timedelta(seconds=5),
        )
        draft_b = Comment(
            workspace_id=ws_b_id,
            video_id=shared_vid.id,
            tone="insightful",
            text="Bob draft stays intact",
            relevance_score=88,
            originality_score=88,
            engagement_score=88,
            naturalness_score=88,
            rank_score=88,
            state="pending_review",
        )
        db.add_all([posted_a, scheduled_a, draft_b])
        await db.flush()

        db.add(
            CommentReply(
                comment_id=posted_a.id,
                youtube_reply_id="reply_alice_1",
                author_display_name="Viewer",
                text="Private reply text",
                published_at=now,
            )
        )
        shared_ch_id = shared_ch.id
        posted_a_id = posted_a.id
        draft_b_id = draft_b.id

    revoke_mock = AsyncMock(return_value=True)
    tg_mock = AsyncMock(return_value=True)
    hub_mock = AsyncMock()
    reply_poll_mock = AsyncMock(return_value=[])
    post_mock = AsyncMock()
    monkeypatch.setattr("app.services.account_closure.revoke_google_token", revoke_mock)
    monkeypatch.setattr("app.services.account_closure.telegram_api", tg_mock)
    monkeypatch.setattr("app.services.account_closure.send_hub_request", hub_mock)
    monkeypatch.setattr("app.services.replies.fetch_comment_replies", reply_poll_mock)
    monkeypatch.setattr("app.services.publishing.post_top_level_comment", post_mock)

    csrf_a = await _login(client, "alice@example.test")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as bob:
        await _login(bob, "bob@example.test")
        close_resp = await client.post(
            "/api/auth/close",
            headers={"X-CSRF-Token": csrf_a},
            json={"password": "StrongPass123!", "confirm": True},
        )
        assert close_resp.status_code == 200
        assert (await bob.get("/api/channels")).status_code == 200

    assert (await client.get("/api/auth/me")).status_code == 401
    revoke_mock.assert_awaited_once_with("alice-refresh")
    tg_mock.assert_awaited_once_with(
        "777:alice-telegram-token", "deleteWebhook", {"drop_pending_updates": True}
    )
    # Only the exclusive channel unsubscribes; the shared channel keeps its lease.
    assert len(hub_mock.await_args_list) == 1
    assert "UC_ONLY_ALICE" in hub_mock.await_args_list[0].args[0].topic
    assert hub_mock.await_args_list[0].args[0].mode == "unsubscribe"

    # Closed workspace triggers zero scheduled sends, reply polls, or queued video work.
    async with async_session_factory() as session:
        assert await dispatch_due_comments(session) == 0
    post_mock.assert_not_awaited()
    assert await sync_comment_replies() == {"checked_comments": 0, "new_replies": 0}
    reply_poll_mock.assert_not_awaited()
    assert await process_pending_videos() == 0

    async with async_session_factory() as db:
        closed_user = await db.get(User, user_a_id)
        assert closed_user is not None and not closed_user.is_active and closed_user.email is None
        assert (
            await db.scalar(select(OAuthAccount).where(OAuthAccount.workspace_id == ws_a_id))
            is None
        )
        assert (
            await db.scalar(select(TelegramBinding).where(TelegramBinding.workspace_id == ws_a_id))
            is None
        )
        assert (
            await db.scalar(select(AppSettings).where(AppSettings.workspace_id == ws_a_id))
            is None
        )
        assert await db.scalar(select(CommentReply)) is None

        # Preserved posted comment keeps capacity/identity reservation with scrubbed text.
        preserved = await db.get(Comment, posted_a_id)
        assert preserved is not None and preserved.text == ""
        assert preserved.youtube_comment_id == "yt_alice_1"
        assert await count_daily_capacity_used(db, "UC_ALICE_POSTER", now_utc=now) == 1

        # Bob's shared follow and draft are untouched.
        shared_sub = await db.scalar(
            select(Subscription).where(Subscription.channel_id == shared_ch_id)
        )
        assert shared_sub is not None and shared_sub.status == "subscribed"
        assert (await db.get(Comment, draft_b_id)).text == "Bob draft stays intact"

    # Before retention window expires, closed records remain; after 30 days they are purged.
    await cleanup_stored_youtube_data(now_utc=now + timedelta(days=10))
    async with async_session_factory() as db:
        assert await db.get(User, user_a_id) is not None
        assert await db.get(Workspace, ws_a_id) is not None

    await cleanup_stored_youtube_data(now_utc=now + timedelta(days=31))

    async with async_session_factory() as db:
        assert await db.get(User, user_a_id) is None
        assert await db.get(Workspace, ws_a_id) is None
        assert await db.get(User, user_b_id) is not None
        assert await db.get(Comment, draft_b_id) is not None
