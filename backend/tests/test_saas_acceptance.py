"""End-to-end two-user SaaS acceptance suite (mocked external providers)."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.config import get_settings
from app.db import async_session_factory
from app.jobs import process_pending_videos
from app.main import app
from app.models import Comment, Subscription, TelegramAlert, WorkspaceFollow
from app.services.oauth import OAuthTokens
from app.services.publishing import dispatch_due_comments
from app.services.workspace_telegram import deliver_telegram_alerts
from app.services.youtube import YouTubeChannelInfo, YouTubeVideoMetadata
from tests.test_channels_websub_videos import _atom_payload, _sign_body
from tests.test_workspace_telegram import (
    FIRST_TOKEN,
    SECOND_TOKEN,
    FakeTelegram,
    connect_chat,
)


async def _register_and_sign_in(
    api: AsyncClient, email: str, password: str, sent_tokens: list[str]
) -> dict[str, str]:
    reg = await api.post("/api/auth/register", json={"email": email})
    assert reg.status_code == 202
    token = sent_tokens.pop()
    ver = await api.post("/api/auth/register/verify", json={"token": token, "password": password})
    assert ver.status_code == 201
    login = await api.post("/api/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200
    return {"X-CSRF-Token": login.json()["csrf_token"]}


def _drafts(topic: str, phrase: str) -> dict:
    return {
        "context": {
            "topic": topic,
            "content_style": "Tutorial",
            "key_points": [phrase, "Tradeoffs"],
        },
        "comments": [
            {
                "type": "insightful",
                "text": (
                    f"Evaluating {topic} through {phrase} highlights practical tradeoffs "
                    "that matter in real deployments."
                ),
                "relevance": 92,
                "originality": 90,
                "engagement": 88,
                "naturalness": 91,
            },
            {
                "type": "curious",
                "text": (
                    f"Did {phrase} change how you tuned {topic} when traffic patterns "
                    "shifted during testing?"
                ),
                "relevance": 89,
                "originality": 88,
                "engagement": 90,
                "naturalness": 89,
            },
        ],
    }


@pytest.mark.asyncio
async def test_two_user_end_to_end_saas_acceptance(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("REGISTRATION_ENABLED", "true")
    monkeypatch.setenv("SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("SMTP_FROM", "noreply@example.test")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://app.example.test")
    get_settings.cache_clear()

    sent_tokens: list[str] = []

    async def fake_send(_settings, _email, _purpose, token):
        sent_tokens.append(token)

    monkeypatch.setattr("app.routes.accounts.send_account_link", fake_send)
    monkeypatch.setattr(
        "app.routes.channels.fetch_channel_info",
        AsyncMock(return_value=YouTubeChannelInfo("UC_ACCEPT_SHARED11111111", "Shared Creator")),
    )
    monkeypatch.setattr("app.routes.channels.send_hub_request", AsyncMock())
    monkeypatch.setattr("app.routes.oauth.send_hub_request", AsyncMock(), raising=False)
    telegram = FakeTelegram(monkeypatch)

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as bob:
            alice_headers = await _register_and_sign_in(
                client, "alice.accept@example.test", "AliceStrongPass123!", sent_tokens
            )
            bob_headers = await _register_and_sign_in(
                bob, "bob.accept@example.test", "BobStrongPass123!", sent_tokens
            )

            # Both start empty and follow the same shared source with different preferences.
            assert (await client.get("/api/channels")).json() == []
            assert (await bob.get("/api/channels")).json() == []

            ch_a = await client.post(
                "/api/channels",
                headers=alice_headers,
                json={
                    "youtube_channel_id": "UC_ACCEPT_SHARED11111111",
                    "display_name": "Alice Creator",
                    "category": "Systems",
                },
            )
            ch_b = await bob.post(
                "/api/channels",
                headers=bob_headers,
                json={
                    "youtube_channel_id": "UC_ACCEPT_SHARED11111111",
                    "display_name": "Bob Creator",
                    "category": "Cloud",
                },
            )
            assert ch_a.status_code == 201 and ch_b.status_code == 201
            channel_id = ch_a.json()["id"]

            assert (
                await client.patch(
                    "/api/settings",
                    headers=alice_headers,
                    json={"comment_language": "english"},
                )
            ).status_code == 200
            assert (
                await bob.patch(
                    "/api/settings",
                    headers=bob_headers,
                    json={"comment_language": "hinglish"},
                )
            ).status_code == 200

            # Verify WebSub lease and connect independent Telegram bots.
            async with async_session_factory() as db:
                sub = await db.scalar(
                    select(Subscription).where(Subscription.channel_id == channel_id)
                )
                assert sub is not None and sub.hub_secret is not None
                topic = sub.topic_url
                secret = sub.hub_secret

            verify = await client.get(
                "/webhook",
                params={
                    "hub.mode": "subscribe",
                    "hub.topic": topic,
                    "hub.challenge": "accept-challenge",
                    "hub.lease_seconds": "432000",
                },
            )
            assert verify.status_code == 200 and verify.text == "accept-challenge"

            await connect_chat(client, alice_headers, telegram, FIRST_TOKEN, 9001)
            await connect_chat(bob, bob_headers, telegram, SECOND_TOKEN, 9002)

            # Deliver one upload; each workspace gets its own drafts & alerts.
            body = _atom_payload("UC_ACCEPT_SHARED11111111", "vid_accept_1", "Shared Upload")
            sig = _sign_body(body, secret)
            hook = await client.post(
                "/webhook",
                content=body,
                headers={"Content-Type": "application/atom+xml", "X-Hub-Signature": sig},
            )
            assert hook.status_code == 202

            now = datetime.now(UTC)
            monkeypatch.setattr(
                "app.jobs.fetch_video_metadata",
                AsyncMock(
                    return_value=YouTubeVideoMetadata(
                        youtube_video_id="vid_accept_1",
                        youtube_channel_id="UC_ACCEPT_SHARED11111111",
                        channel_title="Shared Creator",
                        title="Shared Upload",
                        description="Deep dive on isolation and explicit publishing.",
                        published_at=now,
                        privacy_status="public",
                        view_count=42,
                    )
                ),
            )
            seen_languages: list[str] = []

            async def fake_gen(title, _cat, _desc, comment_language="english", **_kwargs):
                seen_languages.append(comment_language)
                return _drafts(title, f"{comment_language} benchmark")

            monkeypatch.setattr("app.services.draft_generation.generate_initial_drafts", fake_gen)
            await process_pending_videos()
            await process_pending_videos()
            assert set(seen_languages) == {"english", "hinglish"}

            await deliver_telegram_alerts()
            deliveries = telegram.deliveries()
            assert len(deliveries) == 2
            assert {(tok, payload["chat_id"]) for tok, payload in deliveries} == {
                (FIRST_TOKEN, 9001),
                (SECOND_TOKEN, 9002),
            }
            async with async_session_factory() as db:
                assert await db.scalar(select(TelegramAlert)) is None

            alice_groups = (await client.get("/api/comments")).json()
            bob_groups = (await bob.get("/api/comments")).json()
            assert len(alice_groups) == 1 and len(bob_groups) == 1
            alice_comment_id = alice_groups[0]["comments"][0]["id"]
            bob_comment_id = bob_groups[0]["comments"][0]["id"]

            # Cross-workspace isolation: Bob cannot read or mutate Alice's comment.
            assert (
                await bob.post(
                    f"/api/comments/{alice_comment_id}/approve", headers=bob_headers
                )
            ).status_code == 404

            # Alice approves her draft (still zero writes without Google & Publish confirmation).
            assert (
                await client.post(
                    f"/api/comments/{alice_comment_id}/approve", headers=alice_headers
                )
            ).status_code == 200
            assert (
                await bob.post(f"/api/comments/{bob_comment_id}/approve", headers=bob_headers)
            ).status_code == 200

            # Connect distinct Google posting identities for Alice and Bob.
            for idx, (api, hdrs) in enumerate(((client, alice_headers), (bob, bob_headers)), 1):
                monkeypatch.setattr(
                    "app.routes.oauth.exchange_code_for_tokens",
                    AsyncMock(
                        return_value=OAuthTokens(
                            access_token=f"acc-{idx}",
                            refresh_token=f"ref-{idx}",
                            expires_at=now + timedelta(hours=1),
                        )
                    ),
                )
                monkeypatch.setattr(
                    "app.routes.oauth.fetch_authorized_channel",
                    AsyncMock(return_value=(f"UC_POSTER_{idx}", f"Poster {idx}")),
                )
                start = await api.post("/api/oauth/youtube/start", headers=hdrs)
                assert start.status_code == 200
                state = start.json()["authorization_url"].split("state=")[1].split("&")[0]
                cb = await api.get(
                    "/api/oauth/youtube/callback", params={"code": f"code-{idx}", "state": state}
                )
                assert cb.status_code in (200, 302, 307)
                assert (
                    await api.patch(
                        "/api/settings", headers=hdrs, json={"publishing_enabled": True}
                    )
                ).status_code == 200

            # Both explicitly confirm Publish; each dispatches once with their own identity.
            for api, hdrs, cid in (
                (client, alice_headers, alice_comment_id),
                (bob, bob_headers, bob_comment_id),
            ):
                preview = await api.get(f"/api/comments/{cid}/publish-preview")
                assert preview.status_code == 200
                pub = await api.post(
                    f"/api/comments/{cid}/publish",
                    headers=hdrs,
                    json={"delay_seconds": 30, "confirmation": preview.json()["confirmation"]},
                )
                assert pub.status_code == 200

            async with async_session_factory.begin() as db:
                for cid in (alice_comment_id, bob_comment_id):
                    c = await db.get(Comment, cid)
                    assert c is not None
                    c.due_at = datetime.now(UTC) - timedelta(seconds=5)

            post_calls: list[tuple[str, str]] = []

            async def fake_post(*, access_token: str, youtube_video_id: str, text: str) -> str:
                post_calls.append((youtube_video_id, text))
                return f"yt_comment_{len(post_calls)}"

            monkeypatch.setattr("app.services.publishing.post_top_level_comment", fake_post)
            async with async_session_factory() as db:
                assert await dispatch_due_comments(db) == 2

            assert len(post_calls) == 2
            async with async_session_factory() as db:
                a_posted = await db.get(Comment, alice_comment_id)
                b_posted = await db.get(Comment, bob_comment_id)
                assert a_posted.state == "posted" and a_posted.youtube_comment_id == "yt_comment_1"
                assert b_posted.state == "posted" and b_posted.youtube_comment_id == "yt_comment_2"

            # Alice unfollows; Bob's follow and shared subscription remain active.
            assert (
                await client.delete(f"/api/channels/{channel_id}", headers=alice_headers)
            ).status_code == 200
            async with async_session_factory() as db:
                active_follows = (
                    await db.scalars(
                        select(WorkspaceFollow).where(
                            WorkspaceFollow.channel_id == channel_id,
                            WorkspaceFollow.is_active.is_(True),
                        )
                    )
                ).all()
                assert len(active_follows) == 1
    finally:
        get_settings.cache_clear()
