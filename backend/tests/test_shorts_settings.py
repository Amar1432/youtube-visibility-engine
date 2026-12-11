from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.config import get_settings
from app.db import async_session_factory
from app.jobs import process_pending_videos
from app.main import app
from app.models import (
    AppSettings,
    Channel,
    Comment,
    TelegramAlert,
    TelegramBinding,
    Video,
    Workspace,
    WorkspaceVideo,
)
from app.services.oauth import encrypt_token
from app.services.websub import build_topic_url
from app.services.youtube import (
    YouTubeChannelInfo,
    YouTubeVideoMetadata,
    fetch_video_metadata,
    parse_iso8601_duration_seconds,
)
from app.setup_admin import ensure_admin_user
from tests.test_channels_websub_videos import _atom_payload, _sign_body
from tests.test_shared_websub import setup_workspaces, verify
from tests.test_workspace_api import sign_in


def _draft_payload(title: str = "Short video tips") -> dict:
    text_by_title = {
        "Fast Tip": (
            "Quick question about that Fast Tip command: does resetting the working tree flags "
            "affect stashed patches created on an older branch?"
        ),
        "Complete Architecture Guide": (
            "Your Complete Architecture Guide breakdown on queue partitioning makes tons of sense; "
            "how did you tune retry backoff windows under peak burst traffic?"
        ),
    }
    text = text_by_title.get(
        title,
        (
            f"Regarding {title}, how well does that practical workflow "
            "hold up when scaling to larger production traffic spikes every day?"
        ),
    )
    return {
        "context": {
            "topic": title,
            "content_style": "Quick walkthrough",
            "key_points": ["Practical implementation steps"],
        },
        "comments": [
            {
                "type": "curious",
                "text": text,
                "relevance": 91,
                "originality": 80,
                "engagement": 86,
                "naturalness": 92,
            }
        ],
    }


@pytest.mark.asyncio
async def test_shorts_comments_setting_defaults_and_toggle(client: AsyncClient) -> None:
    async with async_session_factory() as session:
        await ensure_admin_user(session, "admin", "StrongPass123!")

    login = await client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "StrongPass123!"},
    )
    assert login.status_code == 200
    csrf = login.json()["csrf_token"]

    initial = await client.get("/api/settings")
    assert initial.status_code == 200
    assert initial.json()["shorts_comments_enabled"] is True

    disabled = await client.patch(
        "/api/settings",
        headers={"X-CSRF-Token": csrf},
        json={"shorts_comments_enabled": False},
    )
    assert disabled.status_code == 200
    assert disabled.json()["shorts_comments_enabled"] is False
    assert (await client.get("/api/settings")).json()["shorts_comments_enabled"] is False

    enabled = await client.patch(
        "/api/settings",
        headers={"X-CSRF-Token": csrf},
        json={"shorts_comments_enabled": True},
    )
    assert enabled.status_code == 200
    assert enabled.json()["shorts_comments_enabled"] is True


@pytest.mark.asyncio
async def test_youtube_shorts_detection_uses_duration_and_shorts_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert parse_iso8601_duration_seconds("PT45S") == 45
    assert parse_iso8601_duration_seconds("PT2M10S") == 130
    assert parse_iso8601_duration_seconds("PT1H2M5S") == 3725
    assert parse_iso8601_duration_seconds(None) is None

    monkeypatch.setattr(get_settings(), "youtube_api_key", "test-yt-key")
    monkeypatch.setattr(
        get_settings(), "youtube_api_base_url", "https://www.googleapis.com/youtube/v3"
    )

    head_calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "www.googleapis.com":
            vid = request.url.params["id"]
            if vid == "short_vid_1":
                return httpx.Response(
                    200,
                    json={
                        "items": [
                            {
                                "id": vid,
                                "snippet": {
                                    "channelId": "UC_CH1",
                                    "channelTitle": "Test Channel",
                                    "title": "Quick Tip",
                                    "description": "Fast tip.",
                                    "publishedAt": "2026-12-01T10:00:00Z",
                                },
                                "statistics": {"viewCount": "100"},
                                "status": {"privacyStatus": "public"},
                                "contentDetails": {"duration": "PT45S"},
                            }
                        ]
                    },
                )
            if vid == "regular_short_len":
                return httpx.Response(
                    200,
                    json={
                        "items": [
                            {
                                "id": vid,
                                "snippet": {
                                    "channelId": "UC_CH1",
                                    "channelTitle": "Test Channel",
                                    "title": "Quick Trailer",
                                    "description": "45s horizontal clip.",
                                    "publishedAt": "2026-12-01T10:00:00Z",
                                },
                                "statistics": {"viewCount": "100"},
                                "status": {"privacyStatus": "public"},
                                "contentDetails": {"duration": "PT45S"},
                            }
                        ]
                    },
                )
            if vid == "long_vid":
                return httpx.Response(
                    200,
                    json={
                        "items": [
                            {
                                "id": vid,
                                "snippet": {
                                    "channelId": "UC_CH1",
                                    "channelTitle": "Test Channel",
                                    "title": "Deep Dive",
                                    "description": "Full walkthrough.",
                                    "publishedAt": "2026-12-01T10:00:00Z",
                                },
                                "statistics": {"viewCount": "100"},
                                "status": {"privacyStatus": "public"},
                                "contentDetails": {"duration": "PT15M"},
                            }
                        ]
                    },
                )
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": vid,
                            "snippet": {
                                "channelId": "UC_CH1",
                                "channelTitle": "Test Channel",
                                "title": "Live Stream",
                                "description": "Live now.",
                                "publishedAt": "2026-12-01T10:00:00Z",
                                "liveBroadcastContent": "live",
                            },
                            "statistics": {"viewCount": "100"},
                            "status": {"privacyStatus": "public"},
                            "contentDetails": {"duration": "PT0S"},
                        }
                    ]
                },
            )

        if request.url.host == "www.youtube.com" and request.method == "HEAD":
            head_calls.append(request.url.path)
            if request.url.path == "/shorts/short_vid_1":
                return httpx.Response(200)
            return httpx.Response(
                303, headers={"location": "https://www.youtube.com/watch?v=regular_short_len"}
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as mock_client:
        short_meta = await fetch_video_metadata("short_vid_1", client=mock_client)
        assert short_meta is not None
        assert short_meta.duration_seconds == 45
        assert short_meta.is_short is True

        regular_meta = await fetch_video_metadata("regular_short_len", client=mock_client)
        assert regular_meta is not None
        assert regular_meta.duration_seconds == 45
        assert regular_meta.is_short is False

        long_meta = await fetch_video_metadata("long_vid", client=mock_client)
        assert long_meta is not None
        assert long_meta.duration_seconds == 900
        assert long_meta.is_short is False

        live_meta = await fetch_video_metadata("live_vid", client=mock_client)
        assert live_meta is not None
        assert live_meta.is_short is False

    assert head_calls == ["/shorts/short_vid_1", "/shorts/regular_short_len"]


@pytest.mark.asyncio
async def test_workspace_shorts_skip_respects_per_workspace_setting(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await setup_workspaces()
    monkeypatch.setattr(
        "app.routes.channels.fetch_channel_info",
        AsyncMock(return_value=YouTubeChannelInfo("UC_SHORTS_SRC", "Shorts Source")),
    )
    hub = AsyncMock()
    monkeypatch.setattr("app.services.subscriptions.request_hub_subscription", hub)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as other:
        h_disabled = await sign_in(client, username="legacy")
        h_enabled = await sign_in(other, email="new@example.test")

        # Disable Shorts comments/alerts in workspace 1; keep enabled (default) in workspace 2.
        upd = await client.patch(
            "/api/settings",
            headers=h_disabled,
            json={"shorts_comments_enabled": False},
        )
        assert upd.status_code == 200
        assert upd.json()["shorts_comments_enabled"] is False

        # Enable Telegram draft alert bindings on both workspaces to verify alert suppression.
        async with async_session_factory() as db:
            ws_ids = (await db.scalars(select(Workspace.id).order_by(Workspace.id))).all()
            for idx, ws_id in enumerate(ws_ids, start=1):
                db.add(
                    TelegramBinding(
                        workspace_id=ws_id,
                        bot_id=9000 + idx,
                        bot_username=f"bot_{idx}",
                        encrypted_token=encrypt_token(f"tok_{idx}"),
                        webhook_id=uuid4(),
                        webhook_secret_digest=f"{idx:064d}",
                        chat_id=1000 + idx,
                        chat_confirmed_at=datetime.now(UTC),
                        draft_alerts=True,
                        reply_alerts=True,
                    )
                )
            await db.commit()

        for api, headers in ((client, h_disabled), (other, h_enabled)):
            resp = await api.post(
                "/api/channels",
                headers=headers,
                json={"youtube_channel_id": "UC_SHORTS_SRC", "category": "Tech"},
            )
            assert resp.status_code == 201
        assert (
            await verify(client, "subscribe", "120", topic=build_topic_url("UC_SHORTS_SRC"))
        ).status_code == 200

        # Deliver one Short video and one regular video from the same channel.
        upload_time = datetime.now(UTC)
        secret = hub.await_args.kwargs["hub_secret"]
        for yt_vid in ("vid_short_01", "vid_long_02"):
            payload = _atom_payload("UC_SHORTS_SRC", yt_vid)
            wh = await client.post(
                "/webhook",
                content=payload,
                headers={"X-Hub-Signature": _sign_body(payload, secret)},
            )
            assert wh.status_code == 202

        async def fake_fetch(vid: str) -> YouTubeVideoMetadata:
            is_short = vid == "vid_short_01"
            return YouTubeVideoMetadata(
                youtube_video_id=vid,
                youtube_channel_id="UC_SHORTS_SRC",
                channel_title="Shorts Source",
                title="Fast Tip" if is_short else "Complete Architecture Guide",
                description=(
                    "Quick command tip #shorts"
                    if is_short
                    else "Detailed production architecture guide."
                ),
                published_at=upload_time,
                view_count=500,
                privacy_status="public",
                duration_seconds=35 if is_short else 620,
                is_short=is_short,
            )

        gen_mock = AsyncMock(side_effect=lambda title, *_a, **_kw: _draft_payload(title))
        monkeypatch.setattr("app.jobs.fetch_video_metadata", fake_fetch)
        monkeypatch.setattr("app.services.draft_generation.generate_initial_drafts", gen_mock)
        monkeypatch.setattr(
            "app.services.draft_generation.request_replacement_drafts",
            AsyncMock(return_value={"comments": []}),
        )

        processed = 0
        while True:
            step = await process_pending_videos()
            processed += step
            if step == 0:
                break
        assert processed >= 2
        # Workspace 1 skipped the Short (1 long video); Workspace 2 generated both = 3 LLM calls.
        assert gen_mock.await_count == 3

        vids_ws1 = (await client.get("/api/videos")).json()
        vids_ws2 = (await other.get("/api/videos")).json()
        by_yt_1 = {item["youtube_video_id"]: item for item in vids_ws1}
        by_yt_2 = {item["youtube_video_id"]: item for item in vids_ws2}

        assert by_yt_1["vid_short_01"]["is_short"] is True
        assert by_yt_1["vid_short_01"]["processing_state"] == "skipped"
        assert "Short video" in (by_yt_1["vid_short_01"]["status_reason"] or "")
        assert by_yt_1["vid_long_02"]["is_short"] is False
        assert by_yt_1["vid_long_02"]["processing_state"] == "ready"

        assert by_yt_2["vid_short_01"]["is_short"] is True
        assert by_yt_2["vid_short_01"]["processing_state"] == "ready"
        assert by_yt_2["vid_long_02"]["processing_state"] == "ready"

        # Workspace 1 queue only contains the long video; Workspace 2 has both.
        q1 = (await client.get("/api/comments")).json()
        q2 = (await other.get("/api/comments")).json()
        assert [g["youtube_video_id"] for g in q1] == ["vid_long_02"]
        assert {g["youtube_video_id"] for g in q2} == {"vid_short_01", "vid_long_02"}

        # Workspace 1 received only 1 Telegram alert and consumed 1 generation attempt.
        async with async_session_factory() as db:
            ws1, ws2 = (await db.scalars(select(Workspace).order_by(Workspace.id))).all()
            alerts_ws1 = (
                await db.scalars(
                    select(TelegramAlert).where(TelegramAlert.workspace_id == ws1.id)
                )
            ).all()
            alerts_ws2 = (
                await db.scalars(
                    select(TelegramAlert).where(TelegramAlert.workspace_id == ws2.id)
                )
            ).all()
            assert ws1.generation_attempts == 1
            assert ws2.generation_attempts == 2
            assert len(alerts_ws1) == 1
            assert len(alerts_ws2) == 2


@pytest.mark.asyncio
async def test_queued_short_skipped_and_regeneration_blocked_after_disabling(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await setup_workspaces()
    monkeypatch.setattr(
        "app.routes.channels.fetch_channel_info",
        AsyncMock(return_value=YouTubeChannelInfo("UC_REGEN_SH", "Regen Source")),
    )
    monkeypatch.setattr("app.services.subscriptions.request_hub_subscription", AsyncMock())
    headers = await sign_in(client, username="legacy")
    await client.post(
        "/api/channels",
        headers=headers,
        json={"youtube_channel_id": "UC_REGEN_SH", "category": "Dev"},
    )

    now = datetime.now(UTC)
    async with async_session_factory() as db:
        ws = (await db.scalars(select(Workspace).order_by(Workspace.id))).first()
        ch = (
            await db.scalars(select(Channel).where(Channel.youtube_channel_id == "UC_REGEN_SH"))
        ).first()
        assert ws is not None and ch is not None

        existing_short = Video(
            youtube_video_id="short_existing",
            channel_id=ch.id,
            title="Existing Short",
            description="Existing short description.",
            published_at=now,
            detected_at=now,
            duration_seconds=30,
            is_short=True,
            processing_state="shared:eligible",
        )
        queued_short = Video(
            youtube_video_id="short_queued",
            channel_id=ch.id,
            title="Queued Short",
            description="Queued short description.",
            published_at=now + timedelta(seconds=1),
            detected_at=now + timedelta(seconds=1),
            duration_seconds=40,
            is_short=True,
            processing_state="shared:eligible",
        )
        db.add_all([existing_short, queued_short])
        await db.flush()

        db.add_all(
            [
                WorkspaceVideo(
                    workspace_id=ws.id,
                    video_id=existing_short.id,
                    channel_id=ch.id,
                    detected_at=now,
                    processing_state="ready",
                ),
                WorkspaceVideo(
                    workspace_id=ws.id,
                    video_id=queued_short.id,
                    channel_id=ch.id,
                    detected_at=now + timedelta(seconds=1),
                    processing_state="eligible",
                ),
            ]
        )
        await db.flush()
        comment = Comment(
            workspace_id=ws.id,
            video_id=existing_short.id,
            tone="curious",
            text="Existing draft on short video",
            relevance_score=90,
            originality_score=85,
            engagement_score=85,
            naturalness_score=90,
            rank_score=88,
            state="pending_review",
            is_initial=True,
        )
        db.add(comment)
        await db.commit()
        comment_id = comment.id
        queued_short_id = queued_short.id
        ws_id = ws.id

    # User toggles the switch OFF for Shorts.
    upd = await client.patch(
        "/api/settings",
        headers=headers,
        json={"shorts_comments_enabled": False},
    )
    assert upd.status_code == 200

    # Manual regeneration on existing Short draft is blocked without consuming generation quota.
    repl_mock = AsyncMock()
    monkeypatch.setattr("app.routes.comments.request_replacement_drafts", repl_mock)
    regen = await client.post(f"/api/comments/{comment_id}/regenerate", headers=headers)
    assert regen.status_code == 409
    assert repl_mock.await_count == 0

    # Previously eligible Short is skipped before generation without consuming quota or calling LLM.
    init_mock = AsyncMock()
    monkeypatch.setattr("app.services.draft_generation.generate_initial_drafts", init_mock)
    processed = await process_pending_videos()
    assert processed == 0
    assert init_mock.await_count == 0

    async with async_session_factory() as db:
        wv = await db.get(WorkspaceVideo, (ws_id, queued_short_id))
        ws = await db.get(Workspace, ws_id)
        assert wv is not None and wv.processing_state == "skipped"
        assert ws is not None and ws.generation_attempts == 0


@pytest.mark.asyncio
async def test_legacy_install_skips_short_when_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime.now(UTC)
    async with async_session_factory() as db:
        await ensure_admin_user(db, "admin", "StrongPass123!")
        db.add(AppSettings(shorts_comments_enabled=False))
        ch = Channel(
            youtube_channel_id="UC_LEGACY_SH",
            resolved_name="Legacy Source",
            display_name="Legacy Source",
            monitoring_started_at=now - timedelta(hours=1),
        )
        db.add(ch)
        await db.flush()
        vid = Video(
            youtube_video_id="legacy_short_1",
            channel_id=ch.id,
            detected_at=now,
            processing_state="pending",
        )
        db.add(vid)
        await db.commit()
        vid_id = vid.id

    monkeypatch.setattr(
        "app.jobs.fetch_video_metadata",
        AsyncMock(
            return_value=YouTubeVideoMetadata(
                youtube_video_id="legacy_short_1",
                youtube_channel_id="UC_LEGACY_SH",
                channel_title="Legacy Source",
                title="Short Video",
                description="Fast #shorts tip",
                published_at=now,
                view_count=50,
                privacy_status="public",
                duration_seconds=25,
                is_short=True,
            )
        ),
    )
    gen_mock = AsyncMock()
    alert_mock = AsyncMock()
    monkeypatch.setattr("app.services.draft_generation.generate_initial_drafts", gen_mock)
    monkeypatch.setattr("app.services.draft_generation.send_drafts_alert", alert_mock)

    await process_pending_videos()
    assert gen_mock.await_count == 0
    assert alert_mock.await_count == 0

    async with async_session_factory() as db:
        video = await db.get(Video, vid_id)
        assert video is not None
        assert video.is_short is True
        assert video.processing_state == "skipped"
        assert "Short video" in (video.status_reason or "")
