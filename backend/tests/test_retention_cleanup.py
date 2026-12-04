from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update

from app.db import async_session_factory
from app.jobs import cleanup_stored_youtube_data
from app.models import Channel, Comment, OAuthAccount, Video
from app.services.oauth import encrypt_token
from app.services.youtube import YouTubeVideoMetadata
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


async def test_retention_cleanup_and_disconnect_preserve_review_history(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    csrf = await _login_admin(client)
    now = datetime.now(UTC)

    async with async_session_factory() as session:
        account = OAuthAccount(
            posting_channel_id="UC_POSTER",
            posting_channel_name="Poster",
            encrypted_access_token=encrypt_token("access-1"),
            encrypted_refresh_token=encrypt_token("refresh-1"),
            publishing_enabled=True,
        )
        session.add(account)

        ch_active = Channel(
            youtube_channel_id="UC_RET_ACTIVE",
            resolved_name="Active Channel",
            display_name="Active Channel",
            category="Tech",
            is_active=True,
        )
        ch_removed = Channel(
            youtube_channel_id="UC_RET_REMOVED",
            resolved_name="Removed Channel",
            display_name="Removed Channel",
            category="Tech",
            is_active=False,
        )
        session.add_all([ch_active, ch_removed])
        await session.flush()

        v_active_old = Video(
            youtube_video_id="vid_ret_active",
            channel_id=ch_active.id,
            title="Old Title",
            description="Old Desc",
            channel_title="Active Channel",
            view_count=10,
            processing_state="ready",
            last_error="old transient error",
        )
        v_removed_old = Video(
            youtube_video_id="vid_ret_removed",
            channel_id=ch_removed.id,
            title="Removed Video Title",
            description="Removed Video Desc",
            channel_title="Removed Channel",
            view_count=50,
            processing_state="skipped",
            status_reason="Source channel removed",
            last_error="stale retry detail",
        )
        session.add_all([v_active_old, v_removed_old])
        await session.flush()

        c_posted = Comment(
            video_id=v_removed_old.id,
            tone="curious",
            text="Which herbs would you start with on a shaded apartment balcony?",
            relevance_score=90,
            originality_score=80,
            engagement_score=85,
            naturalness_score=88,
            rank_score=86,
            state="posted",
            approved_at=now - timedelta(days=35),
            posted_at=now - timedelta(days=35),
            youtube_comment_id="yt_hist_1",
        )
        session.add(c_posted)
        await session.commit()

        # Backdate detected_at and updated_at past 30 days
        old_ts = now - timedelta(days=35)
        await session.execute(
            update(Video)
            .where(Video.id.in_([v_active_old.id, v_removed_old.id]))
            .values(detected_at=old_ts, updated_at=old_ts)
        )
        await session.commit()

    monkeypatch.setattr(
        "app.jobs.fetch_video_metadata",
        AsyncMock(
            return_value=YouTubeVideoMetadata(
                youtube_video_id="vid_ret_active",
                youtube_channel_id="UC_RET_ACTIVE",
                channel_title="Active Channel",
                title="Refreshed Title",
                description="Refreshed Desc",
                published_at=now - timedelta(days=35),
                view_count=99,
                privacy_status="public",
            )
        ),
    )

    stats = await cleanup_stored_youtube_data(now_utc=now)
    assert stats["cleared_retries"] == 2
    assert stats["refreshed"] == 1
    assert stats["scrubbed"] == 1

    # Disconnect OAuth and verify local review history remains intact
    monkeypatch.setattr("app.routes.oauth.revoke_google_token", AsyncMock())
    del_resp = await client.delete("/api/oauth/youtube", headers={"X-CSRF-Token": csrf})
    assert del_resp.status_code == 200

    async with async_session_factory() as session:
        v_act = (
            await session.execute(select(Video).where(Video.youtube_video_id == "vid_ret_active"))
        ).scalar_one()
        assert v_act.title == "Refreshed Title"
        assert v_act.view_count == 99
        assert v_act.last_error is None

        v_rem = (
            await session.execute(select(Video).where(Video.youtube_video_id == "vid_ret_removed"))
        ).scalar_one()
        assert v_rem.title is None
        assert v_rem.description is None
        assert v_rem.view_count is None
        assert v_rem.last_error is None

        c_hist = (
            await session.execute(select(Comment).where(Comment.youtube_comment_id == "yt_hist_1"))
        ).scalar_one()
        assert c_hist.state == "posted"
        assert c_hist.approved_at is not None
        assert c_hist.posted_at is not None
