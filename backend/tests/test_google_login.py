from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlparse

from sqlalchemy import select

from app.config import get_settings
from app.db import async_session_factory
from app.models import GoogleLoginIdentity, User, Workspace
from tests.test_auth import _seed_admin


def state_from(response):
    return parse_qs(urlparse(response.headers["location"]).query)["state"][0]


async def test_google_signup_is_gated_and_creates_workspace(client, monkeypatch):
    settings = get_settings()
    identity = AsyncMock(return_value=("google-subject", "new@example.test"))
    monkeypatch.setattr("app.routes.google_login._google_identity", identity)
    monkeypatch.setattr(settings, "registration_enabled", False)
    start = await client.get("/api/auth/google/start")
    state = state_from(start)
    response = await client.get(
        "/api/auth/google/callback", params={"state": state, "code": "code"}
    )
    assert response.headers["location"] == "/?google_signin=unavailable"
    monkeypatch.setattr(settings, "registration_enabled", True)
    start = await client.get("/api/auth/google/start")
    state = state_from(start)
    response = await client.get(
        "/api/auth/google/callback", params={"state": state, "code": "code"}
    )
    assert response.headers["location"] == "/?google_signin=success"
    assert (await client.get("/api/auth/me")).status_code == 200
    async with async_session_factory() as db:
        user = await db.scalar(select(User).where(User.email == "new@example.test"))
        assert user and user.email_verified_at
        assert await db.scalar(select(Workspace.id).where(Workspace.owner_user_id == user.id))
    replay = await client.get("/api/auth/google/callback", params={"state": state, "code": "code"})
    assert replay.headers["location"] == "/?google_signin=invalid"


async def test_existing_account_requires_explicit_link(client, monkeypatch):
    admin = await _seed_admin()
    async with async_session_factory.begin() as db:
        user = await db.get(User, admin.id)
        user.email = "admin@example.test"
    monkeypatch.setattr(
        "app.routes.google_login._google_identity",
        AsyncMock(return_value=("subject", "admin@example.test")),
    )
    start = await client.get("/api/auth/google/start")
    result = await client.get(
        "/api/auth/google/callback", params={"state": state_from(start), "code": "code"}
    )
    assert result.headers["location"] == "/?google_signin=link_required"
    login = await client.post(
        "/api/auth/login", json={"username": "admin", "password": "correct-horse-battery"}
    )
    csrf = {"X-CSRF-Token": login.json()["csrf_token"]}
    assert (await client.post("/api/auth/google/link")).status_code == 403
    start = await client.post("/api/auth/google/link", headers=csrf)
    state = parse_qs(urlparse(start.json()["authorization_url"]).query)["state"][0]
    result = await client.get("/api/auth/google/callback", params={"state": state, "code": "code"})
    assert result.headers["location"] == "/settings?google_signin=linked"
    async with async_session_factory() as db:
        assert (await db.get(GoogleLoginIdentity, "subject")).user_id == admin.id
    await client.post("/api/auth/logout", headers=csrf)
    start = await client.get("/api/auth/google/start")
    result = await client.get(
        "/api/auth/google/callback", params={"state": state_from(start), "code": "code"}
    )
    assert result.headers["location"] == "/?google_signin=success"


async def test_link_is_cancelled_on_logout_and_callback_is_browser_bound(client, monkeypatch):
    await _seed_admin()
    identity = AsyncMock(return_value=("subject", "admin@example.test"))
    monkeypatch.setattr("app.routes.google_login._google_identity", identity)
    login = await client.post(
        "/api/auth/login", json={"username": "admin", "password": "correct-horse-battery"}
    )
    csrf = {"X-CSRF-Token": login.json()["csrf_token"]}
    start = await client.post("/api/auth/google/link", headers=csrf)
    state = parse_qs(urlparse(start.json()["authorization_url"]).query)["state"][0]
    await client.post("/api/auth/logout", headers=csrf)
    result = await client.get("/api/auth/google/callback", params={"state": state, "code": "code"})
    assert result.headers["location"] == "/?google_signin=invalid"
    identity.assert_not_awaited()
    start = await client.get("/api/auth/google/start")
    state = state_from(start)
    client.cookies.delete("yve_google_login", path="/api/auth/google")
    result = await client.get("/api/auth/google/callback", params={"state": state, "code": "code"})
    assert result.headers["location"] == "/?google_signin=invalid"
    identity.assert_not_awaited()


async def test_google_id_token_signature_audience_and_nonce(monkeypatch):
    import json
    from datetime import UTC, datetime, timedelta

    import httpx
    import jwt
    import pytest
    from cryptography.hazmat.primitives.asymmetric import rsa

    from app.routes.google_login import _google_identity

    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key()))
    jwk["kid"] = "test-key"
    claims = {
        "sub": "subject",
        "email": "owner@example.test",
        "email_verified": True,
        "iss": "https://accounts.google.com",
        "aud": get_settings().google_client_id,
        "iat": datetime.now(UTC),
        "exp": datetime.now(UTC) + timedelta(minutes=5),
        "nonce": "nonce",
    }
    original_client = httpx.AsyncClient

    def fake_client(*args, **kwargs):
        def respond(request):
            if request.url.path == "/token":
                token = jwt.encode(claims, private, algorithm="RS256", headers={"kid": "test-key"})
                return httpx.Response(200, json={"id_token": token})
            return httpx.Response(200, json={"keys": [jwk]})

        return original_client(transport=httpx.MockTransport(respond))

    monkeypatch.setattr("app.routes.google_login.httpx.AsyncClient", fake_client)
    assert await _google_identity("code", "verifier", "nonce") == ("subject", "owner@example.test")
    with pytest.raises(ValueError):
        await _google_identity("code", "verifier", "wrong-nonce")
    claims["aud"] = "wrong-client"
    with pytest.raises(jwt.InvalidAudienceError):
        await _google_identity("code", "verifier", "nonce")
