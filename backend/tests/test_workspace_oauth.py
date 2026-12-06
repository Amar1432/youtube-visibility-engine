import asyncio
from base64 import urlsafe_b64encode
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import pytest
from httpx import ASGITransport, AsyncClient, MockTransport, Response
from sqlalchemy import select, update

from app.db import async_session_factory
from app.main import app
from app.models import (
    Channel,
    Comment,
    OAuthAccount,
    User,
    Video,
    WorkspaceFollow,
    WorkspaceVideo,
    YouTubeOAuthAttempt,
)
from app.services.oauth import (
    OAuthError,
    OAuthTokens,
    decrypt_token,
    get_valid_access_token,
    revoke_google_token,
)
from tests.test_shared_websub import setup_workspaces
from tests.test_workspace_api import sign_in
from tests.test_workspace_schema import draft

OAUTH = "/api/oauth/youtube"


async def start(api, headers):
    response = await api.post(f"{OAUTH}/start", headers=headers)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return parse_qs(urlsplit(response.json()["authorization_url"]).query)


async def complete(api, state, code="synthetic-code", **extra):
    return await api.get(f"{OAUTH}/callback", params={"code": code, "state": state, **extra})


def mock_google(monkeypatch, *, refresh=True):
    exchange = AsyncMock(
        side_effect=lambda code, **_: OAuthTokens(
            access_token=f"access-{code}",
            refresh_token=f"refresh-{code}" if refresh else None,
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
    )
    lookup = AsyncMock(
        side_effect=lambda token: (
            f"UC_{token.removeprefix('access-')}",
            f"Channel {token.removeprefix('access-')}",
        )
    )
    revoke = AsyncMock(return_value=True)
    monkeypatch.setattr("app.routes.oauth.exchange_code_for_tokens", exchange)
    monkeypatch.setattr("app.routes.oauth.fetch_authorized_channel", lookup)
    monkeypatch.setattr("app.routes.oauth.revoke_google_token", revoke)
    return exchange, revoke


async def test_workspace_state_binds_account_session_and_pkce_and_consumes_once(
    client, monkeypatch
):
    await setup_workspaces()
    exchange, _ = mock_google(monkeypatch)
    headers = await sign_in(client, username="legacy")
    assert (await client.post(f"{OAUTH}/start")).status_code == 403
    assert (await client.get(f"{OAUTH}/start")).status_code == 405
    query = await start(client, headers)
    [state] = query["state"]
    assert query["code_challenge_method"] == ["S256"]

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as other:
        for identity in ({"email": "new@example.test"}, {"username": "legacy"}):
            await sign_in(other, **identity)
            assert (await complete(other, state)).headers["location"] == "/settings?oauth=invalid"
        exchange.assert_not_awaited()

    async with async_session_factory() as db:
        intent = (await db.scalars(select(YouTubeOAuthAttempt))).one()
        assert state not in (intent.state_digest, intent.session_digest)
        assert intent.encrypted_verifier is not None

    response = await complete(client, state)
    assert response.headers["location"] == "/settings?oauth=connected"
    assert response.headers["referrer-policy"] == "no-referrer"
    verifier = exchange.await_args.kwargs["verifier"]
    assert query["code_challenge"] == [
        urlsafe_b64encode(sha256(verifier.encode()).digest()).decode().rstrip("=")
    ]
    assert (await complete(client, state)).headers["location"] == "/settings?oauth=invalid"
    exchange.assert_awaited_once()
    settings = (await client.get("/api/settings")).json()
    assert settings["posting_channel_id"] == "UC_synthetic-code"
    assert not settings["publishing_enabled"]
    assert "access-synthetic-code" not in str(settings)
    toggle = await client.patch("/api/settings", headers=headers, json={"publishing_enabled": True})
    assert toggle.status_code == 200
    assert toggle.json()["publishing_enabled"]


async def test_expired_denied_and_failed_attempts_cannot_be_replayed(client, monkeypatch):
    await setup_workspaces()
    exchange, _ = mock_google(monkeypatch)
    headers = await sign_in(client, username="legacy")
    [expired] = (await start(client, headers))["state"]
    async with async_session_factory.begin() as db:
        await db.execute(
            update(YouTubeOAuthAttempt).values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
    assert (await complete(client, expired)).headers["location"] == "/settings?oauth=invalid"
    [cancelled] = (await start(client, headers))["state"]
    assert (await complete(client, cancelled, error="access_denied")).headers[
        "location"
    ] == "/settings?oauth=cancelled"
    assert (await complete(client, cancelled)).headers["location"] == "/settings?oauth=invalid"
    exchange.assert_not_awaited()

    [failed] = (await start(client, headers))["state"]
    exchange.side_effect = OAuthError("private provider message")
    result = await complete(client, failed)
    assert result.headers["location"] == "/settings?oauth=failed"
    assert "private provider message" not in result.text
    assert (await complete(client, failed)).headers["location"] == "/settings?oauth=invalid"
    exchange.assert_awaited_once()


async def test_competing_channel_claims_and_scoped_refresh_and_disconnect(client, monkeypatch):
    await setup_workspaces()
    _, revoke = mock_google(monkeypatch)
    headers = await sign_in(client, username="legacy")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as other:
        other_headers = await sign_in(other, email="new@example.test")
        [one] = (await start(client, headers))["state"]
        [two] = (await start(other, other_headers))["state"]
        responses = await asyncio.gather(complete(client, one), complete(other, two))
        assert sorted(response.headers["location"] for response in responses) == [
            "/settings?oauth=already_linked",
            "/settings?oauth=connected",
        ]
        revoke.assert_not_awaited()
        first_won = responses[0].headers["location"] == "/settings?oauth=connected"
        winner, winner_headers = (client, headers) if first_won else (other, other_headers)
        loser, loser_headers = (other, other_headers) if first_won else (client, headers)
        [state] = (await start(loser, loser_headers))["state"]
        assert (await complete(loser, state, code="second-channel")).headers[
            "location"
        ] == "/settings?oauth=connected"
        winner_id = (await winner.get("/api/auth/me")).json()["workspace_id"]
        loser_id = (await loser.get("/api/auth/me")).json()["workspace_id"]

        refresh = AsyncMock(
            return_value=OAuthTokens(
                access_token="new-access",
                refresh_token="rotated-refresh",
                expires_at=datetime.now(UTC) + timedelta(hours=1),
            )
        )
        monkeypatch.setattr("app.services.oauth.refresh_access_token", refresh)
        async with async_session_factory.begin() as db:
            await db.execute(
                update(OAuthAccount)
                .where(OAuthAccount.workspace_id == winner_id)
                .values(token_expires_at=datetime.now(UTC) - timedelta(seconds=1))
            )
        async with async_session_factory() as db:
            account = await db.scalar(
                select(OAuthAccount).where(OAuthAccount.workspace_id == winner_id)
            )
            with pytest.raises(OAuthError):
                await get_valid_access_token(db, account, workspace_id=loser_id)
            refresh.assert_not_awaited()
            assert await get_valid_access_token(db, account, workspace_id=winner_id) == "new-access"
            refresh.assert_awaited_once_with("refresh-synthetic-code")

        revoke.return_value = False
        disconnect = await winner.delete(OAUTH, headers=winner_headers)
        assert disconnect.json()["status"] == "disconnected_revoke_failed"
        revoke.assert_awaited_once_with("rotated-refresh")
        assert not (await winner.get("/api/settings")).json()["connected"]
        assert (await loser.get("/api/settings")).json()[
            "posting_channel_id"
        ] == "UC_second-channel"


async def test_replacement_clears_pending_confirmation_and_requires_new_channel_refresh(
    client, monkeypatch
):
    await setup_workspaces()
    exchange, revoke = mock_google(monkeypatch)
    headers = await sign_in(client, username="legacy")
    [state] = (await start(client, headers))["state"]
    assert (await complete(client, state, code="original")).status_code == 302
    now = datetime.now(UTC)
    async with async_session_factory.begin() as db:
        account = (await db.scalars(select(OAuthAccount))).one()
        source = Channel(youtube_channel_id="source", resolved_name="Source", display_name="Source")
        db.add(source)
        await db.flush()
        db.add(
            WorkspaceFollow(
                workspace_id=account.workspace_id, channel_id=source.id, display_name="Source"
            )
        )
        await db.flush()
        for suffix, comment_state in (("pending", "scheduled"), ("unknown", "uncertain")):
            video = Video(youtube_video_id=suffix, channel_id=source.id)
            db.add(video)
            await db.flush()
            db.add(
                WorkspaceVideo(
                    workspace_id=account.workspace_id, video_id=video.id, channel_id=source.id
                )
            )
            await db.flush()
            item = draft(
                account.workspace_id,
                video.id,
                state=comment_state,
                identity=account.posting_channel_id,
            )
            item.confirmed_text = item.text
            item.approved_at = now
            item.due_at = now
            if suffix == "unknown":
                item.in_flight_at = now
            db.add(item)
        account.publishing_enabled = True

    [state] = (await start(client, headers))["state"]
    exchange.side_effect = None
    exchange.return_value = OAuthTokens("access-replacement", None, None)
    assert (await complete(client, state, code="replacement")).headers[
        "location"
    ] == "/settings?oauth=offline_required"
    assert (await client.get("/api/settings")).json()["posting_channel_id"] == "UC_original"

    [state] = (await start(client, headers))["state"]
    exchange.return_value = OAuthTokens("access-replacement", "refresh-replacement", None)
    assert (await complete(client, state, code="replacement")).headers[
        "location"
    ] == "/settings?oauth=connected"
    async with async_session_factory() as db:
        account = (await db.scalars(select(OAuthAccount))).one()
        assert account.posting_channel_id == "UC_replacement"
        assert decrypt_token(account.encrypted_refresh_token) == "refresh-replacement"
        assert not account.publishing_enabled
        pending, uncertain = (await db.scalars(select(Comment).order_by(Comment.id))).all()
        assert pending.state == "approved" and pending.confirmed_text is None
        assert uncertain.state == "uncertain" and uncertain.posting_channel_id == "UC_original"
        assert uncertain.confirmed_text == uncertain.text
    revoke.assert_not_awaited()


async def test_disconnect_prevents_an_in_flight_callback_from_restoring_credentials(
    client, monkeypatch
):
    await setup_workspaces()
    exchange, revoke = mock_google(monkeypatch)
    headers = await sign_in(client, username="legacy")
    [state] = (await start(client, headers))["state"]
    exchanging = asyncio.Event()
    resume = asyncio.Event()

    async def delayed_exchange(code, **kwargs):
        exchanging.set()
        await resume.wait()
        return OAuthTokens(f"access-{code}", f"refresh-{code}", None)

    exchange.side_effect = delayed_exchange
    callback = asyncio.create_task(complete(client, state))
    try:
        await asyncio.wait_for(exchanging.wait(), timeout=5)
        assert (await client.delete(OAUTH, headers=headers)).status_code == 200
    finally:
        resume.set()
        result = await callback
    assert result.headers["location"] == "/settings?oauth=invalid"
    revoke.assert_not_awaited()
    async with async_session_factory() as db:
        assert await db.scalar(select(OAuthAccount.id)) is None
        assert await db.scalar(select(User.id).where(User.username == "legacy")) is not None


async def test_logout_discards_the_connection_attempt(client, monkeypatch):
    await setup_workspaces()
    exchange, _ = mock_google(monkeypatch)
    headers = await sign_in(client, username="legacy")
    [state] = (await start(client, headers))["state"]
    assert (await client.post("/api/auth/logout", headers=headers)).status_code == 200
    assert (await complete(client, state)).headers["location"] == "/settings?oauth=sign_in"
    async with async_session_factory() as db:
        assert await db.scalar(select(YouTubeOAuthAttempt.user_id)) is None
    exchange.assert_not_awaited()


async def test_revocation_sends_the_credential_in_the_post_body():
    def google(request):
        assert request.method == "POST"
        assert not request.url.query
        assert parse_qs(request.content.decode()) == {"token": ["synthetic-token"]}
        return Response(200)

    async with AsyncClient(transport=MockTransport(google)) as api:
        assert await revoke_google_token("synthetic-token", client=api)
