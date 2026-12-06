import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.db import async_session_factory
from app.jobs import check_subscription_renewals
from app.main import app
from app.models import Channel, Subscription, User, Video, Workspace
from app.security import hash_password
from app.services.websub import WebSubError, build_topic_url
from app.services.youtube import YouTubeChannelInfo
from tests.test_channels_websub_videos import _atom_payload, _sign_body
from tests.test_workspace_api import PASSWORD, sign_in

TOPIC = build_topic_url("UC_SHARED")


async def verify(client, mode, lease=None, *, topic=TOPIC):
    params = {"hub.mode": mode, "hub.topic": topic, "hub.challenge": "test-challenge"}
    if lease is not None:
        params["hub.lease_seconds"] = lease
    return await client.get("/webhook", params=params)


async def setup_workspaces():
    now = datetime.now(UTC)
    hashed = hash_password(PASSWORD)
    async with async_session_factory.begin() as db:
        first = User(username="legacy", password_hash=hashed)
        second = User(email="new@example.test", email_verified_at=now, password_hash=hashed)
        db.add_all([first, second])
        await db.flush()
        db.add_all([Workspace(owner_user_id=first.id), Workspace(owner_user_id=second.id)])


async def test_shared_lease_first_last_and_refollow_during_unsubscribe(client, monkeypatch):
    await setup_workspaces()
    monkeypatch.setattr(
        "app.routes.channels.fetch_channel_info",
        AsyncMock(return_value=YouTubeChannelInfo("UC_SHARED", "Shared")),
    )
    # A slow outgoing request lets the second follow commit while verification is pending.
    requested = asyncio.Event()
    release = asyncio.Event()

    async def request_hub(topic, mode, **kwargs):
        if not requested.is_set():
            requested.set()
            await release.wait()

    hub = AsyncMock(side_effect=request_hub)
    monkeypatch.setattr("app.services.subscriptions.request_hub_subscription", hub)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as other:
        first_headers = await sign_in(client, username="legacy")
        second_headers = await sign_in(other, email="new@example.test")
        payload = {"youtube_channel_id": "UC_SHARED"}
        first = asyncio.create_task(
            client.post("/api/channels", headers=first_headers, json=payload)
        )
        try:
            await asyncio.wait_for(requested.wait(), timeout=5)
            second = await other.post("/api/channels", headers=second_headers, json=payload)
            assert second.status_code == 201
        finally:
            release.set()

        response = await first
        assert response.status_code == 201
        assert response.json()["id"] == second.json()["id"]
        assert hub.await_count == 1
        path = f"/api/channels/{response.json()['id']}"
        first_secret = hub.await_args.kwargs["hub_secret"]
        body = _atom_payload("UC_SHARED", "shared-video")
        signed = {"X-Hub-Signature": _sign_body(body, first_secret)}
        assert (await client.post("/webhook", content=body, headers=signed)).status_code == 202
        async with async_session_factory() as db:
            assert await db.scalar(select(Video.id)) is None

        for bad_lease in (None, "0", "-1", "2147483648"):
            assert (await verify(client, "subscribe", bad_lease)).status_code == 400
        assert (await verify(client, "subscribe", "120", topic=TOPIC + "-bad")).status_code == 404
        confirmation = await verify(client, "subscribe", "120")
        assert confirmation.text == "test-challenge"
        assert confirmation.headers["x-content-type-options"] == "nosniff"
        assert (await verify(client, "subscribe", "120")).status_code == 404

        # The legacy flag remains on migrated sources, but only follows count after migration.
        async with async_session_factory.begin() as db:
            channel = await db.get(Channel, response.json()["id"])
            channel.is_active = True
        assert (await client.delete(path, headers=first_headers)).status_code == 200
        assert hub.await_count == 1
        assert (await client.post("/webhook", content=body)).status_code == 403
        assert (await client.post("/webhook", content=body, headers=signed)).status_code == 202
        async with async_session_factory() as db:
            video = (await db.scalars(select(Video))).one()
            assert video.processing_state == "received"
        assert (await other.delete(path, headers=second_headers)).status_code == 200
        assert hub.await_args.args == (TOPIC, "unsubscribe")

        assert (
            await client.post("/api/channels", headers=first_headers, json=payload)
        ).status_code == 201
        assert hub.await_count == 2
        assert (await verify(client, "subscribe", "120")).status_code == 404
        assert (await verify(client, "unsubscribe", "ignored")).status_code == 200
        assert hub.await_count == 3
        second_secret = hub.await_args.kwargs["hub_secret"]
        assert first_secret != second_secret
        assert (await verify(client, "subscribe", "120")).status_code == 200
        assert (await client.post("/webhook", content=body, headers=signed)).status_code == 403

        wrong_topic = body.replace(
            b"<entry>", b'<link rel="self" href="https://example.test"/><entry>'
        )
        mismatched = {"X-Hub-Signature": _sign_body(wrong_topic, second_secret)}
        assert (
            await client.post("/webhook", content=wrong_topic, headers=mismatched)
        ).status_code == 400


async def test_due_requests_retry_once_and_expired_lease_cannot_enqueue(client, monkeypatch):
    await setup_workspaces()
    headers = await sign_in(client, username="legacy")
    monkeypatch.setattr(
        "app.routes.channels.fetch_channel_info",
        AsyncMock(return_value=YouTubeChannelInfo("UC_SHARED", "Shared")),
    )
    hub = AsyncMock(side_effect=[WebSubError("hub unavailable"), None])
    monkeypatch.setattr("app.services.subscriptions.request_hub_subscription", hub)
    response = await client.post(
        "/api/channels", headers=headers, json={"youtube_channel_id": "UC_SHARED"}
    )
    assert response.status_code == 201
    assert response.json()["subscription"]["last_error"] == "hub unavailable"
    await check_subscription_renewals()
    assert hub.await_count == 1
    async with async_session_factory.begin() as db:
        sub = (await db.scalars(select(Subscription))).one()
        sub.next_renewal_at = datetime.now(UTC) - timedelta(seconds=1)
    await asyncio.gather(check_subscription_renewals(), check_subscription_renewals())
    assert hub.await_count == 2
    assert (await verify(client, "subscribe", "120")).status_code == 200

    async with async_session_factory.begin() as db:
        sub = (await db.scalars(select(Subscription))).one()
        sub.lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)
        secret = sub.hub_secret
    listed = await client.get("/api/channels")
    assert listed.json()[0]["subscription"]["status"] == "expired"
    analytics = await client.get("/api/analytics")
    assert analytics.json()["active_subscriptions"] == 0
    body = _atom_payload("UC_SHARED", "expired-video")
    signed = {"X-Hub-Signature": _sign_body(body, secret)}
    assert (await client.post("/webhook", content=body, headers=signed)).status_code == 202
    async with async_session_factory() as db:
        assert await db.scalar(select(Video.id)) is None
