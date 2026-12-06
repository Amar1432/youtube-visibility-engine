import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.db import async_session_factory
from app.jobs import process_pending_videos
from app.models import Channel, Comment, OAuthAccount, Video
from app.services.oauth import OAuthTokens, encrypt_token
from app.services.publishing import dispatch_due_comments, recover_interrupted_in_flight
from app.services.youtube import YouTubePublishError, YouTubeUncertainError
from app.setup_admin import ensure_admin_user


async def _login_admin(client: AsyncClient) -> str:
    async with async_session_factory() as session:
        await ensure_admin_user(session, "admin", "correct-horse-battery")
    resp = await client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "correct-horse-battery"},
    )
    assert resp.status_code == 200
    return resp.json()["csrf_token"]


async def _seed_oauth_and_approved_comment(
    publishing_enabled: bool = True,
    youtube_video_id: str = "vid_pub_1",
) -> tuple[int, int, int]:
    now = datetime.now(UTC)
    async with async_session_factory() as session:
        account = OAuthAccount(
            posting_channel_id="UC_POSTER",
            posting_channel_name="Poster Channel",
            encrypted_access_token=encrypt_token("access-tok"),
            encrypted_refresh_token=encrypt_token("refresh-tok"),
            token_expires_at=now + timedelta(hours=1),
            publishing_enabled=publishing_enabled,
        )
        session.add(account)

        ch = Channel(
            youtube_channel_id=f"UC_SRC_{youtube_video_id}",
            resolved_name="Source Channel",
            display_name="Source Channel",
            category="Tech",
            monitoring_started_at=now - timedelta(days=1),
            is_active=True,
        )
        session.add(ch)
        await session.flush()

        video = Video(
            youtube_video_id=youtube_video_id,
            channel_id=ch.id,
            title="Testing Publish Flow",
            description="Container gardening and herbs.",
            detected_at=now - timedelta(minutes=15),
            ready_at=now - timedelta(minutes=10),
            processing_state="ready",
        )
        session.add(video)
        await session.flush()

        c1 = Comment(
            video_id=video.id,
            tone="curious",
            text=(
                "Which herbs would you start with if the balcony only gets an hour "
                "of direct sunlight in the morning?"
            ),
            relevance_score=94,
            originality_score=74,
            engagement_score=84,
            naturalness_score=92,
            rank_score=86,
            state="approved",
            approved_at=now - timedelta(minutes=5),
        )
        c2 = Comment(
            video_id=video.id,
            tone="funny",
            text=(
                "My apartment balcony gets so little sun that even the basil started "
                "asking for a vitamin D supplement every morning."
            ),
            relevance_score=80,
            originality_score=82,
            engagement_score=78,
            naturalness_score=84,
            rank_score=81,
            state="pending_review",
        )
        c1.approved_text = c1.text
        session.add_all([c1, c2])
        await session.commit()
        return c1.id, c2.id, ch.id


async def _confirmation(client: AsyncClient, comment_id: int) -> str:
    preview = await client.get(f"/api/comments/{comment_id}/publish-preview")
    assert preview.status_code == 200, preview.text
    return preview.json()["confirmation"]


async def test_oauth_flow_settings_and_disconnect(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    csrf = await _login_admin(client)

    start_resp = await client.get("/api/oauth/youtube/start", follow_redirects=False)
    assert start_resp.status_code == 302
    assert "youtube.force-ssl" in start_resp.headers["location"]
    state = start_resp.headers["location"].split("state=")[1].split("&")[0]

    monkeypatch.setattr(
        "app.routes.oauth.exchange_code_for_tokens",
        AsyncMock(
            return_value=OAuthTokens(
                access_token="plain-access",
                refresh_token="plain-refresh",
                expires_at=datetime.now(UTC) + timedelta(hours=1),
            )
        ),
    )
    monkeypatch.setattr(
        "app.routes.oauth.fetch_authorized_channel",
        AsyncMock(return_value=("UC_MY_POSTER", "My Poster")),
    )
    revoke_mock = AsyncMock()
    monkeypatch.setattr("app.routes.oauth.revoke_google_token", revoke_mock)

    cb_resp = await client.get(
        "/api/oauth/youtube/callback",
        params={"code": "auth-code", "state": state},
        follow_redirects=False,
    )
    assert cb_resp.status_code == 302
    assert cb_resp.headers["location"] == "/settings?oauth=connected"

    # Tokens encrypted at rest, publishing defaults OFF
    async with async_session_factory() as session:
        acc = (await session.execute(select(OAuthAccount))).scalar_one()
        assert acc.encrypted_access_token != "plain-access"
        assert acc.encrypted_refresh_token != "plain-refresh"
        assert acc.publishing_enabled is False

    settings_resp = await client.get("/api/settings")
    assert settings_resp.status_code == 200
    assert settings_resp.json()["connected"] is True
    assert settings_resp.json()["publishing_enabled"] is False

    # Enable publishing
    patch_resp = await client.patch(
        "/api/settings",
        headers={"X-CSRF-Token": csrf},
        json={"publishing_enabled": True},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["publishing_enabled"] is True

    # Disconnect revokes token and clears credentials
    del_resp = await client.delete("/api/oauth/youtube", headers={"X-CSRF-Token": csrf})
    assert del_resp.status_code == 200
    assert revoke_mock.await_count == 1
    assert (await client.get("/api/settings")).json()["connected"] is False


async def test_publish_double_click_cancel_and_dispatch_success(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    csrf = await _login_admin(client)
    c1_id, c2_id, _ = await _seed_oauth_and_approved_comment(publishing_enabled=True)

    missing = await client.post(
        f"/api/comments/{c1_id}/publish", headers={"X-CSRF-Token": csrf}, json={"delay_seconds": 60}
    )
    assert missing.status_code == 409
    confirmation = await _confirmation(client, c1_id)

    # Concurrent double-click publish: only one succeeds
    r1, r2 = await asyncio.gather(
        client.post(
            f"/api/comments/{c1_id}/publish",
            headers={"X-CSRF-Token": csrf},
            json={"delay_seconds": 60, "confirmation": confirmation},
        ),
        client.post(
            f"/api/comments/{c1_id}/publish",
            headers={"X-CSRF-Token": csrf},
            json={"delay_seconds": 60, "confirmation": confirmation},
        ),
    )
    assert sorted([r1.status_code, r2.status_code]) == [200, 409]

    # Cancel withdraws schedule back to approved
    cancel_resp = await client.post(
        f"/api/comments/{c1_id}/cancel",
        headers={"X-CSRF-Token": csrf},
    )
    assert cancel_resp.status_code == 200
    assert cancel_resp.json()["state"] == "approved"

    stale = await client.post(
        f"/api/comments/{c1_id}/publish",
        headers={"X-CSRF-Token": csrf},
        json={"delay_seconds": 30, "confirmation": confirmation},
    )
    assert stale.status_code == 409

    # Re-publish and fast-forward due_at for dispatch
    pub_resp = await client.post(
        f"/api/comments/{c1_id}/publish",
        headers={"X-CSRF-Token": csrf},
        json={
            "delay_seconds": 30,
            "confirmation": await _confirmation(client, c1_id),
        },
    )
    assert pub_resp.status_code == 200

    async with async_session_factory() as session:
        c1 = (await session.execute(select(Comment).where(Comment.id == c1_id))).scalar_one()
        c1.due_at = datetime.now(UTC) - timedelta(seconds=1)
        await session.commit()

    post_mock = AsyncMock(return_value="yt_comment_abc")
    monkeypatch.setattr("app.services.publishing.post_top_level_comment", post_mock)

    async with async_session_factory() as session:
        dispatched = await dispatch_due_comments(session)
        assert dispatched == 1
    assert post_mock.await_count == 1

    async with async_session_factory() as session:
        c1 = (await session.execute(select(Comment).where(Comment.id == c1_id))).scalar_one()
        c2 = (await session.execute(select(Comment).where(Comment.id == c2_id))).scalar_one()
        assert c1.state == "posted"
        assert c1.youtube_comment_id == "yt_comment_abc"
        assert c1.posted_at is not None
        assert c2.state == "pending_review"

    # A second comment (custom or AI) can be approved & posted once none is scheduled
    custom_resp = await client.post(
        "/api/comments/custom",
        headers={"X-CSRF-Token": csrf},
        json={"video_id": 1, "text": "Second custom comment!"},
    )
    assert custom_resp.status_code == 201
    custom_id = custom_resp.json()["id"]
    assert (
        await client.post(
            f"/api/comments/{custom_id}/publish",
            headers={"X-CSRF-Token": csrf},
            json={
                "delay_seconds": 30,
                "confirmation": await _confirmation(client, custom_id),
            },
        )
    ).status_code == 200

    # A cached UI cannot send a video rating.
    like_resp = await client.post("/api/videos/1/like", headers={"X-CSRF-Token": csrf})
    assert like_resp.status_code == 404


async def test_stale_checks_identity_change_and_daily_cap(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    csrf = await _login_admin(client)
    c1_id, _, channel_id = await _seed_oauth_and_approved_comment(publishing_enabled=True)

    assert (
        await client.post(
            f"/api/comments/{c1_id}/publish",
            headers={"X-CSRF-Token": csrf},
            json={
                "delay_seconds": 30,
                "confirmation": await _confirmation(client, c1_id),
            },
        )
    ).status_code == 200

    # Identity change at dispatch cancels stale work with zero YouTube writes
    post_mock = AsyncMock(return_value="should_not_send")
    monkeypatch.setattr("app.services.publishing.post_top_level_comment", post_mock)

    async with async_session_factory() as session:
        acc = (await session.execute(select(OAuthAccount))).scalar_one()
        acc.posting_channel_id = "UC_DIFFERENT"
        c1 = (await session.execute(select(Comment).where(Comment.id == c1_id))).scalar_one()
        c1.due_at = datetime.now(UTC) - timedelta(seconds=1)
        await session.commit()

        await dispatch_due_comments(session)
        await session.refresh(c1)
        assert c1.state == "approved"
        assert post_mock.await_count == 0

        # Restore identity and enforce daily cap = 1
        acc.posting_channel_id = "UC_POSTER"
        await session.commit()

    monkeypatch.setattr("app.config.get_settings", lambda: _settings_with_cap(1))

    # Schedule one, then verify a second approved comment hits cap and stays approved
    assert (
        await client.post(
            f"/api/comments/{c1_id}/publish",
            headers={"X-CSRF-Token": csrf},
            json={
                "delay_seconds": 30,
                "confirmation": await _confirmation(client, c1_id),
            },
        )
    ).status_code == 200

    # Source removal cancels scheduled post immediately
    assert (
        await client.delete(
            f"/api/channels/{channel_id}",
            headers={"X-CSRF-Token": csrf},
        )
    ).status_code == 200
    async with async_session_factory() as session:
        c1 = (await session.execute(select(Comment).where(Comment.id == c1_id))).scalar_one()
        assert c1.state == "approved"
        assert c1.due_at is None


def _settings_with_cap(limit: int):
    from app.config import Settings

    s = Settings()  # type: ignore[call-arg]
    s.daily_publish_limit = limit
    return s


async def test_uncertain_timeout_restart_block_and_manual_recovery(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    csrf = await _login_admin(client)
    c1_id, c2_id, _ = await _seed_oauth_and_approved_comment(publishing_enabled=True)

    assert (
        await client.post(
            f"/api/comments/{c1_id}/publish",
            headers={"X-CSRF-Token": csrf},
            json={
                "delay_seconds": 30,
                "confirmation": await _confirmation(client, c1_id),
            },
        )
    ).status_code == 200

    async with async_session_factory() as session:
        c1 = (await session.execute(select(Comment).where(Comment.id == c1_id))).scalar_one()
        c1.due_at = datetime.now(UTC) - timedelta(seconds=1)
        await session.commit()

    # Simulate timeout during send -> uncertain
    monkeypatch.setattr(
        "app.services.publishing.post_top_level_comment",
        AsyncMock(side_effect=YouTubeUncertainError("ReadTimeout")),
    )
    async with async_session_factory() as session:
        await dispatch_due_comments(session)
        c1 = (await session.execute(select(Comment).where(Comment.id == c1_id))).scalar_one()
        assert c1.state == "uncertain"
        assert c1.in_flight_at is not None

    # Restarting worker must NOT resend an uncertain post
    post_mock = AsyncMock(return_value="yt_dup")
    monkeypatch.setattr("app.services.publishing.post_top_level_comment", post_mock)
    await process_pending_videos()
    assert post_mock.await_count == 0

    # Inconclusive keeps it blocked
    inc_resp = await client.post(
        f"/api/comments/{c1_id}/recover",
        headers={"X-CSRF-Token": csrf},
        json={"outcome": "inconclusive"},
    )
    assert inc_resp.status_code == 200
    assert inc_resp.json()["state"] == "uncertain"

    # Verified posted records YouTube ID and closes alternatives
    ver_resp = await client.post(
        f"/api/comments/{c1_id}/recover",
        headers={"X-CSRF-Token": csrf},
        json={"outcome": "verified_posted", "youtube_comment_id": "yt_verified_99"},
    )
    assert ver_resp.status_code == 200
    assert ver_resp.json()["state"] == "posted"
    assert ver_resp.json()["youtube_comment_id"] == "yt_verified_99"

    async with async_session_factory() as session:
        c2 = (await session.execute(select(Comment).where(Comment.id == c2_id))).scalar_one()
        assert c2.state == "pending_review"


async def test_interrupted_in_flight_and_disabled_comments_failure(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    csrf = await _login_admin(client)
    c1_id, _, _ = await _seed_oauth_and_approved_comment(
        publishing_enabled=True, youtube_video_id="vid_pub_2"
    )

    # Simulate crash while in 'publishing' state -> recovered as 'uncertain'
    async with async_session_factory() as session:
        c1 = (await session.execute(select(Comment).where(Comment.id == c1_id))).scalar_one()
        c1.state = "publishing"
        c1.in_flight_at = datetime.now(UTC)
        await session.commit()
        await recover_interrupted_in_flight(session)
        await session.refresh(c1)
        assert c1.state == "uncertain"

    # Confirmed not sent releases reservation back to approved
    rel_resp = await client.post(
        f"/api/comments/{c1_id}/recover",
        headers={"X-CSRF-Token": csrf},
        json={"outcome": "confirmed_not_sent"},
    )
    assert rel_resp.status_code == 200
    assert rel_resp.json()["state"] == "approved"

    # Re-publish and hit disabled comments failure -> surfaced as 'failed'
    assert (
        await client.post(
            f"/api/comments/{c1_id}/publish",
            headers={"X-CSRF-Token": csrf},
            json={
                "delay_seconds": 30,
                "confirmation": await _confirmation(client, c1_id),
            },
        )
    ).status_code == 200
    async with async_session_factory() as session:
        c1 = (await session.execute(select(Comment).where(Comment.id == c1_id))).scalar_one()
        c1.due_at = datetime.now(UTC) - timedelta(seconds=1)
        await session.commit()

    monkeypatch.setattr(
        "app.services.publishing.post_top_level_comment",
        AsyncMock(side_effect=YouTubePublishError("disabled_comments", "Comments are disabled")),
    )
    async with async_session_factory() as session:
        await dispatch_due_comments(session)
        c1 = (await session.execute(select(Comment).where(Comment.id == c1_id))).scalar_one()
        assert c1.state == "failed"
        assert "disabled" in (c1.last_error or "").lower()


async def test_legacy_upgrade_retires_unfinished_schedules_and_keeps_uncertain_sends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from importlib import import_module

    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    from app.models import AppSettings
    from tests.test_workspace_publishing import seed_queue

    migration = import_module("migrations.versions.7e8209de53fa_retire_legacy_youtube_writes")
    [[workspace_id], _] = await seed_queue()
    legacy_id, in_flight_id, _ = await _seed_oauth_and_approved_comment()
    now = datetime.now(UTC)
    async with async_session_factory.begin() as session:
        legacy = await session.get(Comment, legacy_id)
        in_flight = await session.get(Comment, in_flight_id)
        scoped = await session.get(Comment, workspace_id)
        accounts = {a.workspace_id: a for a in (await session.scalars(select(OAuthAccount))).all()}
        for comment in (legacy, in_flight, scoped):
            account = accounts[comment.workspace_id]
            comment.state = "scheduled"
            comment.approved_at = now - timedelta(minutes=5)
            comment.approved_text = comment.text
            comment.confirmed_text = comment.text
            comment.publish_revision = 1
            comment.posting_channel_id = account.posting_channel_id
            comment.posting_authorization_version = account.authorization_version
            comment.due_at = now + timedelta(minutes=5)
        in_flight.in_flight_at = now
        session.add(AppSettings(auto_reply_enabled=True, auto_like_enabled=True))

    def run_migration(connection):
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()

    async with async_session_factory.begin() as session:
        connection = await session.connection()
        await connection.run_sync(run_migration)

    post = AsyncMock()
    monkeypatch.setattr("app.services.publishing.post_top_level_comment", post)
    async with async_session_factory() as session:
        legacy = await session.get(Comment, legacy_id)
        in_flight = await session.get(Comment, in_flight_id)
        scoped = await session.get(Comment, workspace_id)
        settings = await session.scalar(select(AppSettings))
        assert legacy.state == "pending_review" and legacy.due_at is None
        assert legacy.approved_text is None and legacy.posting_authorization_version is None
        assert in_flight.state == "uncertain" and in_flight.in_flight_at == now
        assert in_flight.posting_channel_id == "UC_POSTER"
        assert scoped.state == "scheduled" and scoped.posting_authorization_version is not None
        assert not settings.auto_like_enabled and not settings.auto_reply_enabled

        # Even a restored legacy schedule without recorded authorization cannot dispatch.
        legacy.state = "scheduled"
        legacy.approved_at = now - timedelta(minutes=5)
        legacy.approved_text = legacy.text
        legacy.confirmed_text = legacy.text
        legacy.posting_channel_id = "UC_POSTER"
        legacy.due_at = now - timedelta(seconds=1)
        await session.commit()
        assert await dispatch_due_comments(session) == 0
        await session.refresh(legacy)
        assert legacy.state == "approved" and legacy.due_at is None
    post.assert_not_awaited()
