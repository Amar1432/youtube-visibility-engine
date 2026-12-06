import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import func, select, update

from app.config import get_settings
from app.db import async_session_factory
from app.models import AccountLink, User, Workspace
from tests.test_auth import _seed_admin

AUTH = "/api/auth"
EMAIL = "owner@example.test"
PASSWORD = "a-long-test-password"


@pytest.fixture
def email_delivery(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "registration_enabled", True)
    monkeypatch.setattr(settings, "smtp_host", "smtp.example.test")
    monkeypatch.setattr(settings, "smtp_from", "mail@example.test")
    send = AsyncMock()
    monkeypatch.setattr("app.routes.accounts.send_account_link", send)
    return send


async def test_closed_registration(client):
    response = await client.post(f"{AUTH}/register", json={"email": EMAIL})
    assert response.status_code == 404


async def test_registration_verification_is_single_use_and_workspace_is_empty(
    client, email_delivery
):
    responses = await asyncio.gather(
        client.post(f"{AUTH}/register", json={"email": EMAIL.upper()}),
        client.post(f"{AUTH}/register", json={"email": EMAIL}),
    )
    assert [response.status_code for response in responses] == [202, 202]
    email_delivery.assert_awaited_once()
    token = email_delivery.await_args.args[-1]
    async with async_session_factory() as session:
        assert await session.scalar(select(func.count()).select_from(User)) == 0
    assert (
        await client.post(f"{AUTH}/login", json={"email": EMAIL, "password": PASSWORD})
    ).status_code == 401

    payload = {"token": token, "password": PASSWORD}
    verifications = await asyncio.gather(
        client.post(f"{AUTH}/register/verify", json=payload),
        client.post(f"{AUTH}/register/verify", json=payload),
    )
    assert sorted(response.status_code for response in verifications) == [201, 400]
    async with async_session_factory() as session:
        owner = (await session.scalars(select(User))).one()
        workspace = (await session.scalars(select(Workspace))).one()
        assert owner.email == EMAIL and owner.email_verified_at is not None
        assert workspace.owner_user_id == owner.id
    assert (await client.post(f"{AUTH}/register", json={"email": EMAIL})).status_code == 202
    email_delivery.assert_awaited_once()
    assert (
        await client.post(f"{AUTH}/login", json={"email": EMAIL, "password": PASSWORD})
    ).status_code == 200
    assert (await client.get(f"{AUTH}/me")).status_code == 200
    channels = await client.get("/api/channels")
    assert channels.status_code == 200 and channels.json() == []


async def test_delivery_failure_can_retry_and_expired_link_is_rejected(client, email_delivery):
    email_delivery.side_effect = OSError("mail unavailable")
    assert (await client.post(f"{AUTH}/register", json={"email": EMAIL})).status_code == 202
    email_delivery.side_effect = None
    assert (await client.post(f"{AUTH}/register", json={"email": EMAIL})).status_code == 202
    assert email_delivery.await_count == 2
    token = email_delivery.await_args.args[-1]
    async with async_session_factory.begin() as session:
        await session.execute(
            update(AccountLink).values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
    response = await client.post(
        f"{AUTH}/register/verify",
        json={"token": token, "password": PASSWORD},
    )
    assert response.status_code == 400
    invalid = await client.post(
        f"{AUTH}/password/reset",
        json={"token": "invalid-secret", "password": "shh"},
    )
    assert invalid.status_code == 422
    assert "invalid-secret" not in invalid.text and "shh" not in invalid.text


async def test_enrollment_preserves_legacy_login_and_reset_invalidates_sessions(
    client, email_delivery
):
    admin = await _seed_admin()
    async with async_session_factory.begin() as session:
        session.add(Workspace(owner_user_id=admin.id))
    login = await client.post(
        f"{AUTH}/login",
        json={
            "username": "admin",
            "password": "correct-horse-battery",
        },
    )
    assert login.status_code == 200
    headers = {"X-CSRF-Token": login.json()["csrf_token"]}
    assert (await client.post(f"{AUTH}/email/enroll", json={"email": EMAIL})).status_code == 403
    result = await client.post(f"{AUTH}/email/enroll", headers=headers, json={"email": EMAIL})
    assert result.status_code == 202
    token = email_delivery.await_args.args[-1]
    payload = {"token": token}
    assert (
        await client.post(f"{AUTH}/email/verify", headers=headers, json=payload)
    ).status_code == 200
    assert (
        await client.post(f"{AUTH}/email/verify", headers=headers, json=payload)
    ).status_code == 400
    known = await client.post(f"{AUTH}/password/forgot", json={"email": EMAIL})
    unknown = await client.post(f"{AUTH}/password/forgot", json={"email": "unknown@example.test"})
    assert known.status_code == unknown.status_code == 202
    assert known.json() == unknown.json()
    reset = {"token": email_delivery.await_args.args[-1], "password": PASSWORD}
    assert (await client.post(f"{AUTH}/password/reset", json=reset)).status_code == 200
    assert (await client.post(f"{AUTH}/password/reset", json=reset)).status_code == 400
    assert (await client.get(f"{AUTH}/me")).status_code == 401

    email_login = await client.post(f"{AUTH}/login", json={"email": EMAIL, "password": PASSWORD})
    assert email_login.status_code == 200
    assert email_login.json()["id"] == admin.id
    assert (await client.get("/api/channels")).status_code == 200
