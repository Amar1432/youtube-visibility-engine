import asyncio
import hashlib
import hmac
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from app.db import async_session_factory
from app.jobs import check_subscription_renewals, process_pending_videos
from app.main import app
from app.models import Channel, PlatformLimits, Subscription, User, Video, Workspace
from app.security import hash_password
from app.services.websub import build_topic_url
from app.services.youtube import (
    YouTubeChannelInfo,
    YouTubeChannelNotFoundError,
    YouTubeTransientError,
    YouTubeVideoMetadata,
    parse_channel_identifier,
)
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


def _atom_payload(channel_id: str, video_id: str, title: str = "New Video") -> bytes:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <id>yt:video:{video_id}</id>
    <yt:videoId>{video_id}</yt:videoId>
    <yt:channelId>{channel_id}</yt:channelId>
    <title>{title}</title>
  </entry>
</feed>""".encode()


def _sign_body(body: bytes, secret: str, algo: str = "sha256") -> str:
    fn = hashlib.sha256 if algo == "sha256" else hashlib.sha1
    digest = hmac.new(secret.encode("utf-8"), body, fn).hexdigest()
    return f"{algo}={digest}"


def test_parse_channel_identifier() -> None:
    assert parse_channel_identifier("UC_123456789012") == ("id", "UC_123456789012")
    assert parse_channel_identifier("@mkbhd") == ("forHandle", "mkbhd")
    assert parse_channel_identifier("https://www.youtube.com/@mkbhd") == ("forHandle", "mkbhd")
    assert parse_channel_identifier("https://www.youtube.com/channel/UC_123456789012") == (
        "id",
        "UC_123456789012",
    )


async def test_channel_crud_websub_lifecycle_and_removal(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    csrf = await _login_admin(client)

    async def fake_fetch_channel(channel_id: str) -> YouTubeChannelInfo:
        if channel_id == "UC_MISSING":
            raise YouTubeChannelNotFoundError("not found")
        return YouTubeChannelInfo(youtube_channel_id=channel_id, title=f"Name {channel_id}")

    hub_calls: list[tuple[str, str]] = []

    async def fake_hub(topic_url: str, mode: str, **kwargs: object) -> None:
        hub_calls.append((mode, topic_url))

    monkeypatch.setattr("app.routes.channels.fetch_channel_info", fake_fetch_channel)
    monkeypatch.setattr("app.services.subscriptions.request_hub_subscription", fake_hub)

    # Invalid channel ID rejected
    bad = await client.post(
        "/api/channels",
        headers={"X-CSRF-Token": csrf},
        json={"youtube_channel_id": "UC_MISSING", "category": "Tech"},
    )
    assert bad.status_code == 400

    # Create two channels
    ch1 = await client.post(
        "/api/channels",
        headers={"X-CSRF-Token": csrf},
        json={"youtube_channel_id": "UC_ONE", "category": "Tech"},
    )
    assert ch1.status_code == 201
    assert ch1.json()["resolved_name"] == "Name UC_ONE"
    assert ch1.json()["subscription"]["status"] == "pending"

    ch2 = await client.post(
        "/api/channels",
        headers={"X-CSRF-Token": csrf},
        json={"youtube_channel_id": "UC_TWO", "display_name": "Custom Two", "category": "Science"},
    )
    assert ch2.status_code == 201

    # Duplicate channel prevented
    dup = await client.post(
        "/api/channels",
        headers={"X-CSRF-Token": csrf},
        json={"youtube_channel_id": "UC_ONE"},
    )
    assert dup.status_code == 409

    # Update label and category
    upd = await client.put(
        f"/api/channels/{ch1.json()['id']}",
        headers={"X-CSRF-Token": csrf},
        json={"display_name": "Updated One", "category": "Coding"},
    )
    assert upd.status_code == 200
    assert upd.json()["display_name"] == "Updated One"
    assert upd.json()["category"] == "Coding"

    # Unsolicited GET /webhook rejected
    unmatched = await client.get(
        "/webhook",
        params={
            "hub.mode": "subscribe",
            "hub.topic": build_topic_url("UC_UNKNOWN"),
            "hub.challenge": "abc",
        },
    )
    assert unmatched.status_code == 404

    # Verify both channels via GET /webhook (ch1 with short lease)
    for cid, lease in [("UC_ONE", 120), ("UC_TWO", 432000)]:
        verify = await client.get(
            "/webhook",
            params={
                "hub.mode": "subscribe",
                "hub.topic": build_topic_url(cid),
                "hub.challenge": f"chal-{cid}",
                "hub.lease_seconds": lease,
            },
        )
        assert verify.status_code == 200
        assert verify.text == f"chal-{cid}"

    # Force ch1's next_renewal_at into the past and run renewal check
    async with async_session_factory() as session:
        sub1 = (
            await session.execute(
                select(Subscription).where(Subscription.channel_id == ch1.json()["id"])
            )
        ).scalar_one()
        assert sub1.status == "active"
        sub1.next_renewal_at = datetime.now(UTC) - timedelta(seconds=5)
        await session.commit()

    hub_calls.clear()
    await check_subscription_renewals()
    assert ("subscribe", build_topic_url("UC_ONE")) in hub_calls

    # Delete ch2 (deactivates immediately even before unsubscribe verification)
    deleted = await client.delete(
        f"/api/channels/{ch2.json()['id']}",
        headers={"X-CSRF-Token": csrf},
    )
    assert deleted.status_code == 200

    # Delivery for removed channel creates zero work (even before GET /webhook unsubscribe)
    removed_body = _atom_payload("UC_TWO", "vid_removed_1")
    post_removed = await client.post("/webhook", content=removed_body)
    assert post_removed.status_code == 202

    async with async_session_factory() as session:
        count = await session.scalar(
            select(func.count()).select_from(Video).where(Video.youtube_video_id == "vid_removed_1")
        )
        assert count == 0

    # Confirm unsubscribe via GET /webhook
    unsub_verify = await client.get(
        "/webhook",
        params={
            "hub.mode": "unsubscribe",
            "hub.topic": build_topic_url("UC_TWO"),
            "hub.challenge": "bye-two",
        },
    )
    assert unsub_verify.status_code == 200
    assert unsub_verify.text == "bye-two"


async def test_webhook_signature_xxe_and_concurrent_redelivery(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    csrf = await _login_admin(client)

    monkeypatch.setattr(
        "app.routes.channels.fetch_channel_info",
        AsyncMock(return_value=YouTubeChannelInfo("UC_SIG", "Signed Channel")),
    )
    monkeypatch.setattr("app.services.subscriptions.request_hub_subscription", AsyncMock())

    start_time = datetime.now(UTC) - timedelta(hours=1)
    ch = await client.post(
        "/api/channels",
        headers={"X-CSRF-Token": csrf},
        json={
            "youtube_channel_id": "UC_SIG",
            "monitoring_started_at": start_time.isoformat(),
        },
    )
    assert ch.status_code == 201

    async with async_session_factory() as session:
        sub = (
            await session.execute(
                select(Subscription).where(Subscription.channel_id == ch.json()["id"])
            )
        ).scalar_one()
        secret = sub.hub_secret
        assert secret

    assert (
        await client.get(
            "/webhook",
            params={
                "hub.mode": "subscribe",
                "hub.topic": build_topic_url("UC_SIG"),
                "hub.challenge": "signed-channel",
                "hub.lease_seconds": "120",
            },
        )
    ).status_code == 200
    body = _atom_payload("UC_SIG", "vid_new_1")

    # Missing or bad signature rejected before enqueueing
    assert (await client.post("/webhook", content=body)).status_code == 403
    assert (
        await client.post(
            "/webhook",
            content=body,
            headers={"X-Hub-Signature": "sha256=deadbeef"},
        )
    ).status_code == 403

    # XXE / invalid XML rejected
    xxe = b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><feed/>'
    assert (await client.post("/webhook", content=xxe)).status_code == 400

    # Concurrent redeliveries + title update leave exactly one Video row
    sig = _sign_body(body, secret)
    updated_body = _atom_payload("UC_SIG", "vid_new_1", title="Updated Title")
    sig_updated = _sign_body(updated_body, secret)

    responses = await asyncio.gather(
        client.post("/webhook", content=body, headers={"X-Hub-Signature": sig}),
        client.post("/webhook", content=body, headers={"X-Hub-Signature": sig}),
        client.post("/webhook", content=updated_body, headers={"X-Hub-Signature": sig_updated}),
    )
    assert all(r.status_code == 202 for r in responses)

    async with async_session_factory() as session:
        count = await session.scalar(
            select(func.count()).select_from(Video).where(Video.youtube_video_id == "vid_new_1")
        )
        assert count == 1


async def test_worker_eligibility_skips_retries_and_videos_api(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    csrf = await _login_admin(client)
    now = datetime.now(UTC)
    monitoring_start = now - timedelta(hours=2)

    monkeypatch.setattr(
        "app.routes.channels.fetch_channel_info",
        AsyncMock(return_value=YouTubeChannelInfo("UC_WORK", "Worker Channel")),
    )
    monkeypatch.setattr("app.services.subscriptions.request_hub_subscription", AsyncMock())

    ch = await client.post(
        "/api/channels",
        headers={"X-CSRF-Token": csrf},
        json={
            "youtube_channel_id": "UC_WORK",
            "monitoring_started_at": monitoring_start.isoformat(),
        },
    )
    channel_db_id = ch.json()["id"]

    # Seed pending/stale videos directly to exercise all worker outcomes
    async with async_session_factory() as session:
        session.add_all(
            [
                Video(
                    youtube_video_id="vid_ok",
                    channel_id=channel_db_id,
                    detected_at=now - timedelta(seconds=40),
                    processing_state="pending",
                ),
                Video(
                    youtube_video_id="vid_old",
                    channel_id=channel_db_id,
                    detected_at=now - timedelta(seconds=30),
                    processing_state="pending",
                ),
                Video(
                    youtube_video_id="vid_priv",
                    channel_id=channel_db_id,
                    detected_at=now - timedelta(seconds=20),
                    processing_state="pending",
                ),
                Video(
                    youtube_video_id="vid_gone",
                    channel_id=channel_db_id,
                    detected_at=now - timedelta(seconds=10),
                    processing_state="pending",
                ),
                Video(
                    youtube_video_id="vid_retry",
                    channel_id=channel_db_id,
                    detected_at=now - timedelta(seconds=5),
                    processing_state="processing",
                    claimed_at=now - timedelta(minutes=5),  # stale claim recovered on startup
                ),
            ]
        )
        await session.commit()

    retry_attempts = 0

    async def fake_fetch_video(video_id: str) -> YouTubeVideoMetadata | None:
        nonlocal retry_attempts
        if video_id == "vid_ok":
            return YouTubeVideoMetadata(
                youtube_video_id="vid_ok",
                youtube_channel_id="UC_WORK",
                channel_title="Worker Channel",
                title="Fresh Public Video",
                description="Details here",
                published_at=now - timedelta(minutes=30),
                view_count=42,
                privacy_status="public",
            )
        if video_id == "vid_old":
            return YouTubeVideoMetadata(
                youtube_video_id="vid_old",
                youtube_channel_id="UC_WORK",
                channel_title="Worker Channel",
                title="Old Video",
                description="",
                published_at=monitoring_start - timedelta(days=1),
                view_count=100,
                privacy_status="public",
            )
        if video_id == "vid_priv":
            return YouTubeVideoMetadata(
                youtube_video_id="vid_priv",
                youtube_channel_id="UC_WORK",
                channel_title="Worker Channel",
                title="Private Video",
                description="",
                published_at=now - timedelta(minutes=10),
                view_count=None,
                privacy_status="private",
            )
        if video_id == "vid_gone":
            return None
        if video_id == "vid_retry":
            retry_attempts += 1
            if retry_attempts == 1:
                raise YouTubeTransientError("HTTP 503")
            return YouTubeVideoMetadata(
                youtube_video_id="vid_retry",
                youtube_channel_id="UC_WORK",
                channel_title="Worker Channel",
                title="Recovered Video",
                description="Recovered after transient error",
                published_at=now - timedelta(minutes=1),
                view_count=5,
                privacy_status="public",
            )
        return None

    monkeypatch.setattr("app.jobs.fetch_video_metadata", fake_fetch_video)
    monkeypatch.setattr("app.jobs._claim_next_eligible_video_id", AsyncMock(return_value=None))

    processed = await process_pending_videos()
    assert processed == 5

    # Simulate next_retry_at becoming due for vid_retry, then run worker again
    async with async_session_factory() as session:
        vid_retry = (
            await session.execute(select(Video).where(Video.youtube_video_id == "vid_retry"))
        ).scalar_one()
        assert vid_retry.processing_state == "pending"
        assert vid_retry.retry_count == 1
        assert vid_retry.next_retry_at is not None
        vid_retry.next_retry_at = datetime.now(UTC) - timedelta(seconds=1)
        await session.commit()

    processed_retry = await process_pending_videos()
    assert processed_retry == 1

    # Verify newest-first Videos API
    videos_resp = await client.get("/api/videos")
    assert videos_resp.status_code == 200
    items = videos_resp.json()
    assert [v["youtube_video_id"] for v in items] == [
        "vid_retry",
        "vid_gone",
        "vid_priv",
        "vid_old",
        "vid_ok",
    ]
    by_id = {v["youtube_video_id"]: v for v in items}
    assert by_id["vid_ok"]["processing_state"] == "eligible"
    assert by_id["vid_ok"]["ready_at"] is not None
    assert by_id["vid_old"]["processing_state"] == "skipped"
    assert "before channel monitoring started" in (by_id["vid_old"]["status_reason"] or "")
    assert by_id["vid_priv"]["processing_state"] == "skipped"
    assert by_id["vid_gone"]["processing_state"] == "unavailable"
    assert by_id["vid_retry"]["processing_state"] == "eligible"
    assert Channel.__tablename__ == "channels"


async def test_sample_csv_download_and_bulk_channel_upload(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Unauthenticated request rejected
    unauth = await client.get("/api/channels/sample-csv")
    assert unauth.status_code == 401

    csrf = await _login_admin(client)

    sample = await client.get("/api/channels/sample-csv")
    assert sample.status_code == 200
    assert "text/csv" in sample.headers["content-type"]
    assert "channels-sample.csv" in sample.headers["content-disposition"]
    assert "youtube_channel_id,display_name,category" in sample.text

    async def fake_fetch_channel(identifier: str) -> YouTubeChannelInfo:
        if "MISSING" in identifier:
            raise YouTubeChannelNotFoundError(f"YouTube channel '{identifier}' not found")
        if identifier == "@Fireship":
            return YouTubeChannelInfo(youtube_channel_id="UC_FIRESHIP_01", title="Fireship")
        if identifier == "UC_ONE_12345678":
            return YouTubeChannelInfo(youtube_channel_id="UC_ONE_12345678", title="Channel One")
        if identifier == "https://www.youtube.com/@mkbhd":
            return YouTubeChannelInfo(
                youtube_channel_id="UC_MKBHD_12345", title="Marques Brownlee"
            )
        return YouTubeChannelInfo(youtube_channel_id=identifier, title=f"Resolved {identifier}")

    monkeypatch.setattr("app.routes.channels.fetch_channel_info", fake_fetch_channel)
    monkeypatch.setattr(
        "app.services.subscriptions.request_hub_subscription", AsyncMock(return_value=None)
    )

    # Bad header fails validation cleanly
    bad_header = await client.post(
        "/api/channels/bulk",
        headers={"X-CSRF-Token": csrf},
        json={"csv_text": "foo,bar\na,b\n"},
    )
    assert bad_header.status_code == 422

    # Partial failure, duplicate row, and valid rows in JSON upload
    csv_body = (
        "youtube_channel_id,display_name,category\n"
        "@Fireship,Fireship Dev,Engineering\n"
        "UC_MISSING_999,Bad Row,Tech\n"
        "@Fireship,Duplicate Fireship,Engineering\n"
        "UC_ONE_12345678,,Tech\n"
    )
    res = await client.post(
        "/api/channels/bulk",
        headers={"X-CSRF-Token": csrf},
        json={"csv_text": csv_body},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["total_rows"] == 4
    assert data["added_count"] == 2
    assert data["skipped_count"] == 1
    assert data["failed_count"] == 1
    assert [r["status"] for r in data["results"]] == ["added", "failed", "skipped", "added"]
    assert data["results"][0]["channel"]["display_name"] == "Fireship Dev"
    assert data["results"][3]["channel"]["display_name"] == "Channel One"

    # Re-uploading an already monitored channel via raw text/csv skips cleanly
    raw_upload = await client.post(
        "/api/channels/bulk",
        headers={"X-CSRF-Token": csrf, "Content-Type": "text/csv"},
        content="https://www.youtube.com/@mkbhd,MKBHD,Reviews\n@Fireship,Fireship,Eng\n",
    )
    assert raw_upload.status_code == 200
    raw_data = raw_upload.json()
    assert raw_data["added_count"] == 1
    assert raw_data["skipped_count"] == 1
    assert raw_data["failed_count"] == 0


async def test_bulk_channel_upload_enforces_workspace_follow_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with async_session_factory() as session:
        session.add(PlatformLimits(id=1, workspace_follow_limit=1))
        user = User(
            email="bulk_ws@example.com",
            email_verified_at=datetime.now(UTC),
            password_hash=hash_password("CorrectHorse!123"),
            is_active=True,
        )
        session.add(user)
        await session.flush()
        session.add(Workspace(owner_user_id=user.id))
        await session.commit()

    monkeypatch.setattr(
        "app.routes.channels.fetch_channel_info",
        AsyncMock(
            side_effect=[
                YouTubeChannelInfo(youtube_channel_id="UC_WS_1_12345", title="Channel 1"),
                YouTubeChannelInfo(youtube_channel_id="UC_WS_2_12345", title="Channel 2"),
            ]
        ),
    )
    monkeypatch.setattr(
        "app.services.subscriptions.request_hub_subscription", AsyncMock(return_value=None)
    )

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ws_client:
        login = await ws_client.post(
            "/api/auth/login",
            json={"email": "bulk_ws@example.com", "password": "CorrectHorse!123"},
        )
        assert login.status_code == 200
        csrf = login.json()["csrf_token"]

        bulk = await ws_client.post(
            "/api/channels/bulk",
            headers={"X-CSRF-Token": csrf},
            json={
                "csv_text": (
                    "youtube_channel_id,display_name,category\n"
                    "@chan1,First,Tech\n"
                    "@chan2,Second,Tech\n"
                )
            },
        )
        assert bulk.status_code == 200
        payload = bulk.json()
        assert payload["added_count"] == 1
        assert payload["failed_count"] == 1
        assert "up to 1 channels" in (payload["results"][1]["reason"] or "")
