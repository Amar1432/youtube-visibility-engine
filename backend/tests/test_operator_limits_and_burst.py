import asyncio
import re
import time
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.config import get_settings
from app.db import async_session_factory
from app.jobs import process_pending_videos
from app.main import app
from app.models import (
    Channel,
    Comment,
    OAuthAccount,
    Subscription,
    User,
    Video,
    Workspace,
    WorkspaceFollow,
    WorkspaceVideo,
)
from app.security import hash_password
from app.services.oauth import encrypt_token
from app.services.subscriptions import build_topic_url
from app.services.workspace_videos import claim_workspace_video
from app.services.youtube import YouTubeChannelInfo, YouTubeVideoMetadata
from tests.test_channels_websub_videos import _atom_payload, _sign_body

_DISTINCT_PHRASES = [
    ("benchmark latency histograms", "percentiles under steady load"),
    ("memory allocator fragmentation", "garbage collection pauses"),
    ("connection pool contention", "advisory lock serialization"),
    ("retry backoff jitter curves", "downstream queue saturation"),
    ("webhook signature parsing", "canonical feed deduplication"),
    ("checkpoint recovery markers", "restart idempotency guarantees"),
    ("storage compaction throughput", "write amplification tradeoffs"),
    ("worker batch scheduling", "fair multi-tenant rotation"),
]


def _draft_payload(topic: str, idx: int = 0) -> dict:
    a, b = _DISTINCT_PHRASES[idx % len(_DISTINCT_PHRASES)]
    return {
        "context": {
            "topic": topic,
            "content_style": "Walkthrough",
            "key_points": [a, b],
        },
        "comments": [
            {
                "type": "insightful",
                "text": (
                    f"Focusing {topic} on {a} makes it much clearer how {b} shape "
                    "real production behavior."
                ),
                "relevance": 90,
                "originality": 88,
                "engagement": 86,
                "naturalness": 90,
            },
            {
                "type": "curious",
                "text": (
                    f"Did tuning {b} change your results for {a} when testing {topic} "
                    "under sustained burst load?"
                ),
                "relevance": 89,
                "originality": 87,
                "engagement": 90,
                "naturalness": 89,
            },
        ],
    }


async def _seed_user(email: str, password: str = "StrongPass123!") -> tuple[int, int]:
    async with async_session_factory.begin() as db:
        user = User(
            email=email,
            email_verified_at=datetime.now(UTC),
            password_hash=hash_password(password),
            is_active=True,
        )
        db.add(user)
        await db.flush()
        ws = Workspace(owner_user_id=user.id)
        db.add(ws)
        await db.flush()
        return user.id, ws.id


async def _login(api: AsyncClient, email: str, password: str = "StrongPass123!") -> dict[str, str]:
    resp = await api.post("/api/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200
    return {"X-CSRF-Token": resp.json()["csrf_token"]}


@pytest.mark.asyncio
async def test_operator_registration_and_channel_limits(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("REGISTRATION_ENABLED", "true")
    monkeypatch.setenv("SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("SMTP_FROM", "noreply@example.test")
    monkeypatch.setenv("MAX_ACTIVE_ACCOUNTS", "2")
    monkeypatch.setenv("MAX_MONITORED_CHANNELS", "2")
    get_settings.cache_clear()

    sent_tokens: list[str] = []

    async def fake_send(_settings, _email, _purpose, token):
        sent_tokens.append(token)

    monkeypatch.setattr("app.routes.accounts.send_account_link", fake_send)
    monkeypatch.setattr("app.routes.channels.send_hub_request", AsyncMock())
    monkeypatch.setattr(
        "app.routes.channels.fetch_channel_info",
        AsyncMock(side_effect=lambda cid: YouTubeChannelInfo(cid, f"Channel {cid}")),
    )

    try:
        # Register and verify 2 accounts (at capacity = 2).
        for idx in (1, 2):
            reg = await client.post("/api/auth/register", json={"email": f"u{idx}@example.test"})
            assert reg.status_code == 202
        assert len(sent_tokens) == 2

        # Pre-issue won't bypass verify cap; and a 3rd registration is rejected with 503.
        for idx, tok in enumerate(sent_tokens, 1):
            ver = await client.post(
                "/api/auth/register/verify",
                json={"token": tok, "password": f"StrongPass{idx}23!"},
            )
            assert ver.status_code == 201

        third = await client.post("/api/auth/register", json={"email": "u3@example.test"})
        assert third.status_code == 503

        # User 1 adds 2 distinct monitored channels (at global channel cap = 2).
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as u2:
            h1 = await _login(client, "u1@example.test", "StrongPass123!")
            h2 = await _login(u2, "u2@example.test", "StrongPass223!")

            for ch in ("UC_LIMIT_111111111111111", "UC_LIMIT_222222222222222"):
                res = await client.post(
                    "/api/channels", headers=h1, json={"youtube_channel_id": ch}
                )
                assert res.status_code == 201

            # User 2 cannot introduce a 3rd unique monitored channel.
            over = await u2.post(
                "/api/channels",
                headers=h2,
                json={"youtube_channel_id": "UC_LIMIT_333333333333333"},
            )
            assert over.status_code == 503

            # User 2 CAN still follow an already-monitored shared channel.
            shared = await u2.post(
                "/api/channels",
                headers=h2,
                json={"youtube_channel_id": "UC_LIMIT_111111111111111"},
            )
            assert shared.status_code == 201
    finally:
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_global_generation_and_publish_provider_limits(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GLOBAL_DAILY_GENERATION_LIMIT", "2")
    monkeypatch.setenv("GLOBAL_DAILY_PUBLISH_LIMIT", "2")
    monkeypatch.setenv("DAILY_PUBLISH_LIMIT", "20")
    get_settings.cache_clear()

    try:
        now = datetime.now(UTC)
        _, ws1 = await _seed_user("gen1@example.test")
        _, ws2 = await _seed_user("gen2@example.test")

        async with async_session_factory.begin() as db:
            ch = Channel(
                youtube_channel_id="UC_PROV_LIMIT",
                resolved_name="Provider Channel",
                display_name="Provider Channel",
                is_active=False,
            )
            db.add(ch)
            await db.flush()
            db.add_all([
                WorkspaceFollow(
                    workspace_id=ws1,
                    channel_id=ch.id,
                    display_name="P1",
                    is_active=True,
                    monitoring_started_at=now - timedelta(days=1),
                ),
                WorkspaceFollow(
                    workspace_id=ws2,
                    channel_id=ch.id,
                    display_name="P2",
                    is_active=True,
                    monitoring_started_at=now - timedelta(days=1),
                ),
                OAuthAccount(
                    workspace_id=ws1,
                    posting_channel_id="UC_POST_1",
                    posting_channel_name="Poster 1",
                    encrypted_access_token=encrypt_token("tok1"),
                    encrypted_refresh_token=encrypt_token("ref1"),
                    publishing_enabled=True,
                ),
                OAuthAccount(
                    workspace_id=ws2,
                    posting_channel_id="UC_POST_2",
                    posting_channel_name="Poster 2",
                    encrypted_access_token=encrypt_token("tok2"),
                    encrypted_refresh_token=encrypt_token("ref2"),
                    publishing_enabled=True,
                ),
            ])
            v1 = Video(
                channel_id=ch.id,
                youtube_video_id="vid_prov_1",
                title="Video 1",
                description="Desc 1",
                processing_state="shared:eligible",
                published_at=now,
                detected_at=now,
            )
            v2 = Video(
                channel_id=ch.id,
                youtube_video_id="vid_prov_2",
                title="Video 2",
                description="Desc 2",
                processing_state="shared:eligible",
                published_at=now,
                detected_at=now,
            )
            db.add_all([v1, v2])
            await db.flush()

            db.add_all([
                WorkspaceVideo(
                    workspace_id=ws1,
                    video_id=v1.id,
                    channel_id=ch.id,
                    processing_state="eligible",
                    detected_at=now,
                ),
                WorkspaceVideo(
                    workspace_id=ws2,
                    video_id=v1.id,
                    channel_id=ch.id,
                    processing_state="eligible",
                    detected_at=now,
                ),
                WorkspaceVideo(
                    workspace_id=ws1,
                    video_id=v2.id,
                    channel_id=ch.id,
                    processing_state="eligible",
                    detected_at=now,
                ),
                WorkspaceVideo(
                    workspace_id=ws2,
                    video_id=v2.id,
                    channel_id=ch.id,
                    processing_state="ready",
                    detected_at=now,
                ),
            ])
            await db.flush()

            c1 = Comment(
                workspace_id=ws1,
                video_id=v2.id,
                tone="insightful",
                text="Approved comment for ws1 video 2.",
                relevance_score=90,
                originality_score=90,
                engagement_score=90,
                naturalness_score=90,
                rank_score=90,
                state="approved",
                approved_at=now,
                approved_text="Approved comment for ws1 video 2.",
            )
            c2 = Comment(
                workspace_id=ws2,
                video_id=v2.id,
                tone="insightful",
                text="Approved comment for ws2 video 2.",
                relevance_score=90,
                originality_score=90,
                engagement_score=90,
                naturalness_score=90,
                rank_score=90,
                state="approved",
                approved_at=now,
                approved_text="Approved comment for ws2 video 2.",
            )
            c3 = Comment(
                workspace_id=ws2,
                video_id=v1.id,
                tone="curious",
                text="Approved comment for ws2 video 1.",
                relevance_score=88,
                originality_score=88,
                engagement_score=88,
                naturalness_score=88,
                rank_score=88,
                state="approved",
                approved_at=now,
                approved_text="Approved comment for ws2 video 1.",
            )
            db.add_all([c1, c2, c3])
            await db.flush()
            c1_id, c2_id, c3_id = c1.id, c2.id, c3.id

        # 2 global generation claims succeed (1 per workspace), 3rd returns None.
        async with async_session_factory.begin() as db:
            assert (await claim_workspace_video(db)) is not None
        async with async_session_factory.begin() as db:
            assert (await claim_workspace_video(db)) is not None
        async with async_session_factory.begin() as db:
            assert (await claim_workspace_video(db)) is None

        # Manual regeneration also respects global daily generation cap.
        h1 = await _login(client, "gen1@example.test")
        regen = await client.post(f"/api/comments/{c1_id}/regenerate", headers=h1)
        assert regen.status_code == 429
        assert int(regen.headers["Retry-After"]) > 0

        # Global daily publish cap = 2 across distinct channels.
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as u2:
            h2 = await _login(u2, "gen2@example.test")
            p1 = await client.get(f"/api/comments/{c1_id}/publish-preview")
            assert p1.status_code == 200
            r1 = await client.post(
                f"/api/comments/{c1_id}/publish",
                headers=h1,
                json={"delay_seconds": 60, "confirmation": p1.json()["confirmation"]},
            )
            assert r1.status_code == 200

            p2 = await u2.get(f"/api/comments/{c2_id}/publish-preview")
            assert p2.status_code == 200
            r2 = await u2.post(
                f"/api/comments/{c2_id}/publish",
                headers=h2,
                json={"delay_seconds": 60, "confirmation": p2.json()["confirmation"]},
            )
            assert r2.status_code == 200

            p3 = await u2.get(f"/api/comments/{c3_id}/publish-preview")
            assert p3.status_code == 200
            r3 = await u2.post(
                f"/api/comments/{c3_id}/publish",
                headers=h2,
                json={"delay_seconds": 60, "confirmation": p3.json()["confirmation"]},
            )
            assert r3.status_code == 429
    finally:
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_burst_across_accounts_idle_pickup_responsiveness_and_restart_recovery(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VIDEO_METADATA_BATCH_SIZE", "4")
    monkeypatch.setenv("VIDEO_GENERATION_BATCH_SIZE", "2")
    monkeypatch.setenv("VIDEO_WORKER_INTERVAL_SECONDS", "10")
    get_settings.cache_clear()

    try:
        now = datetime.now(UTC)
        assert get_settings().video_worker_interval_seconds <= 30

        workspaces: list[int] = []
        for idx in range(4):
            _, ws = await _seed_user(f"burst{idx}@example.test")
            workspaces.append(ws)

        channels: list[Channel] = []
        async with async_session_factory.begin() as db:
            for idx in range(4):
                ch = Channel(
                    youtube_channel_id=f"UC_BURST_{idx:015d}",
                    resolved_name=f"Burst Source {idx}",
                    display_name=f"Burst Source {idx}",
                    is_active=False,
                )
                db.add(ch)
                channels.append(ch)
            await db.flush()

            for idx, ch in enumerate(channels):
                db.add(
                    Subscription(
                        channel_id=ch.id,
                        topic_url=build_topic_url(ch.youtube_channel_id),
                        status="active",
                        hub_secret=f"burst-secret-{idx}",
                        last_verified_at=now,
                        lease_expires_at=now + timedelta(days=4),
                        next_renewal_at=now + timedelta(days=3),
                    )
                )
                # Two workspaces follow each channel so uploads fan out across accounts.
                for ws in (workspaces[idx], workspaces[(idx + 1) % 4]):
                    db.add(
                        WorkspaceFollow(
                            workspace_id=ws,
                            channel_id=ch.id,
                            display_name=f"Follow {idx}",
                            is_active=True,
                            monitoring_started_at=now - timedelta(days=1),
                        )
                    )

        # Deliver a burst of 8 WebSub uploads concurrently across the 4 channels.
        async def post_atom(idx: int) -> None:
            ch_id = f"UC_BURST_{idx % 4:015d}"
            vid_id = f"vid_burst_{idx:02d}"
            body = _atom_payload(ch_id, vid_id, f"Burst Video {idx}")
            sig = _sign_body(body, f"burst-secret-{idx % 4}")
            resp = await client.post(
                "/webhook",
                content=body,
                headers={"Content-Type": "application/atom+xml", "X-Hub-Signature": sig},
            )
            assert resp.status_code == 202

        await asyncio.gather(*(post_atom(i) for i in range(8)))

        async def fake_fetch(yt_video_id: str) -> YouTubeVideoMetadata:
            idx = int(yt_video_id.rsplit("_", 1)[1])
            return YouTubeVideoMetadata(
                youtube_video_id=yt_video_id,
                youtube_channel_id=f"UC_BURST_{idx % 4:015d}",
                channel_title=f"Burst Source {idx % 4}",
                title=f"Burst Video {idx}",
                description="Structured walkthrough of queue burst handling.",
                published_at=now,
                privacy_status="public",
                view_count=100,
            )

        async def fake_generate(title: str, *_args, **_kwargs):
            idx = int(title.rsplit(" ", 1)[-1]) if title.rsplit(" ", 1)[-1].isdigit() else 0
            return _draft_payload(re.sub(r"[^A-Za-z0-9 ]", "", title), idx)

        monkeypatch.setattr("app.jobs.fetch_video_metadata", fake_fetch)
        monkeypatch.setattr("app.services.draft_generation.generate_initial_drafts", fake_generate)
        monkeypatch.setattr(
            "app.services.draft_generation.request_replacement_drafts",
            AsyncMock(return_value={"comments": []}),
        )

        # Measure queue API responsiveness concurrently with burst worker execution.
        await _login(client, "burst0@example.test")

        async def check_queue_latency() -> float:
            start = time.perf_counter()
            videos_resp = await client.get("/api/videos")
            comments_resp = await client.get("/api/comments")
            elapsed = time.perf_counter() - start
            assert videos_resp.status_code == 200
            assert comments_resp.status_code == 200
            return elapsed

        _, latency = await asyncio.gather(process_pending_videos(), check_queue_latency())
        assert latency < 1.0

        # Drain remaining bounded batches and confirm all 16 workspace items become ready.
        for _ in range(10):
            if await process_pending_videos() == 0:
                break

        async with async_session_factory() as db:
            items = (await db.scalars(select(WorkspaceVideo))).all()
            assert len(items) == 16
            assert all(item.processing_state == "ready" for item in items)
            for item in items:
                assert (item.ready_at - item.detected_at).total_seconds() < 30

        # Simulate mid-burst restart: 1 stale generating claim + 1 interrupted publishing send.
        post_mock = AsyncMock()
        monkeypatch.setattr("app.services.publishing.post_top_level_comment", post_mock)
        async with async_session_factory.begin() as db:
            first_wv = (
                await db.scalars(select(WorkspaceVideo).order_by(WorkspaceVideo.workspace_id))
            ).first()
            assert first_wv is not None
            first_wv.processing_state = "generating"
            first_wv.claimed_at = now - timedelta(minutes=5)

            in_flight_comment = (
                await db.scalars(select(Comment).order_by(Comment.id))
            ).first()
            assert in_flight_comment is not None
            in_flight_comment.state = "publishing"
            in_flight_comment.posting_channel_id = "UC_RECOVERY"
            in_flight_comment.posting_identity = "Recovery Channel"
            in_flight_comment.in_flight_at = now - timedelta(seconds=10)
            in_flight_id = in_flight_comment.id
            stale_key = (first_wv.workspace_id, first_wv.video_id)

        await process_pending_videos()
        post_mock.assert_not_awaited()
        async with async_session_factory() as db:
            recovered_wv = await db.get(WorkspaceVideo, stale_key)
            assert recovered_wv is not None and recovered_wv.processing_state == "ready"
            uncertain = await db.get(Comment, in_flight_id)
            assert uncertain is not None and uncertain.state == "uncertain"
    finally:
        get_settings.cache_clear()
