import json
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.config import get_settings
from app.db import async_session_factory
from app.main import app
from app.models import (
    AppSettings,
    Channel,
    Comment,
    OAuthAccount,
    TelegramBinding,
    User,
    Video,
    Workspace,
    WorkspaceFollow,
    WorkspaceVideo,
)
from app.routes.auth import login_rate_limiter
from app.security import hash_password
from app.services.oauth import encrypt_token
from app.services.publishing import dispatch_due_comments
from app.services.workspace_videos import claim_workspace_video
from app.services.youtube import YouTubeChannelInfo

PASSWORD = "superadmin-test-password-123"


async def _seed_superadmin_and_user() -> tuple[int, int, int]:
    now = datetime.now(UTC)
    pw_hash = hash_password(PASSWORD)
    async with async_session_factory.begin() as db:
        superadmin = User(
            username="admin",
            password_hash=pw_hash,
            is_active=True,
            is_superadmin=True,
        )
        regular = User(
            email="user1@example.com",
            email_verified_at=now,
            password_hash=pw_hash,
            is_active=True,
            is_superadmin=False,
        )
        db.add_all((superadmin, regular))
        await db.flush()
        sa_ws = Workspace(owner_user_id=superadmin.id)
        reg_ws = Workspace(owner_user_id=regular.id)
        db.add_all((sa_ws, reg_ws))
        await db.flush()
        return superadmin.id, regular.id, reg_ws.id


async def _login(client: AsyncClient, **identity) -> dict[str, str]:
    resp = await client.post("/api/auth/login", json={**identity, "password": PASSWORD})
    assert resp.status_code == 200, resp.text
    return {"X-CSRF-Token": resp.json()["csrf_token"]}


async def test_single_superadmin_constraint_and_rbac(client: AsyncClient) -> None:
    sa_id, user_id, ws_id = await _seed_superadmin_and_user()

    # Partial unique index rejects a second superadmin at the database layer.
    async with async_session_factory() as db:
        db.add(
            User(
                email="second-super@example.com",
                email_verified_at=datetime.now(UTC),
                password_hash=hash_password(PASSWORD),
                is_active=True,
                is_superadmin=True,
            )
        )
        with pytest.raises(IntegrityError):
            await db.commit()
        await db.rollback()

    # Non-superadmin user receives 403 across all /api/admin/* endpoints.
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as reg:
        reg_csrf = await _login(reg, email="user1@example.com")
        assert (await reg.get("/api/auth/me")).json()["is_superadmin"] is False
        assert (await reg.get("/api/admin/limits")).status_code == 403
        assert (await reg.get("/api/admin/users")).status_code == 403
        assert (
            await reg.patch(
                "/api/admin/limits", headers=reg_csrf, json={"registration_enabled": True}
            )
        ).status_code == 403
        assert (
            await reg.post(
                "/api/admin/users",
                headers=reg_csrf,
                json={"email": "x@example.com", "generate_password": True},
            )
        ).status_code == 403
        assert (
            await reg.patch(
                f"/api/admin/workspaces/{ws_id}/limits",
                headers=reg_csrf,
                json={"follow_limit": 50},
            )
        ).status_code == 403
        assert (
            await reg.post(
                f"/api/admin/workspaces/{ws_id}/reset-generation-limit",
                headers=reg_csrf,
            )
        ).status_code == 403

    # Superadmin writes require CSRF and cannot suspend or close themselves.
    sa_csrf = await _login(client, username="admin")
    assert (await client.get("/api/auth/me")).json()["is_superadmin"] is True
    assert (
        await client.patch(f"/api/admin/users/{sa_id}", json={"is_active": False})
    ).status_code == 403
    assert (
        await client.patch(
            f"/api/admin/users/{sa_id}", headers=sa_csrf, json={"is_active": False}
        )
    ).status_code == 409
    assert (
        await client.delete(f"/api/admin/users/{sa_id}", headers=sa_csrf)
    ).status_code == 409
    assert user_id != sa_id


async def test_superadmin_user_lifecycle_and_session_revocation(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _seed_superadmin_and_user()
    sa_csrf = await _login(client, username="admin")

    # Public signup is closed, yet superadmin can create a pre-verified user.
    assert (await client.get("/api/auth/notices")).json()["public_signup_enabled"] is False
    create_resp = await client.post(
        "/api/admin/users",
        headers=sa_csrf,
        json={"email": "NewUser@example.com", "generate_password": True},
    )
    assert create_resp.status_code == 201, create_resp.text
    assert create_resp.headers.get("cache-control") == "no-store"
    created = create_resp.json()
    gen_pw = created["generated_password"]
    assert gen_pw and len(gen_pw) >= 12
    created_id = created["user"]["id"]
    created_ws_id = created["user"]["workspace_id"]
    assert created["user"]["email"] == "newuser@example.com"
    assert created_ws_id is not None

    # Created user signs in with the generated password.
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as u_client:
        login_r = await u_client.post(
            "/api/auth/login", json={"email": "newuser@example.com", "password": gen_pw}
        )
        assert login_r.status_code == 200
        assert (await u_client.get("/api/auth/me")).status_code == 200

        # Update email & suspend user -> active session is immediately invalidated.
        upd_resp = await client.patch(
            f"/api/admin/users/{created_id}",
            headers=sa_csrf,
            json={"email": "renamed@example.com", "is_active": False},
        )
        assert upd_resp.status_code == 200
        assert upd_resp.json()["email"] == "renamed@example.com"
        assert upd_resp.json()["is_active"] is False
        assert (await u_client.get("/api/auth/me")).status_code == 401
        assert (
            await u_client.post(
                "/api/auth/login", json={"email": "renamed@example.com", "password": gen_pw}
            )
        ).status_code == 401

        # Seed eligible video + scheduled comment while suspended -> worker skips both.
        now = datetime.now(UTC)
        async with async_session_factory.begin() as db:
            ch = Channel(
                youtube_channel_id="UC_susp",
                resolved_name="Susp",
                display_name="Susp",
                is_active=True,
            )
            db.add(ch)
            await db.flush()
            vid = Video(
                youtube_video_id="vid_susp",
                channel_id=ch.id,
                title="Title",
                published_at=now,
                detected_at=now,
            )
            db.add(vid)
            await db.flush()
            db.add(
                WorkspaceFollow(
                    workspace_id=created_ws_id,
                    channel_id=ch.id,
                    display_name="Susp",
                    monitoring_started_at=now - timedelta(minutes=1),
                    is_active=True,
                )
            )
            db.add(
                WorkspaceVideo(
                    workspace_id=created_ws_id,
                    video_id=vid.id,
                    channel_id=ch.id,
                    detected_at=now,
                    processing_state="eligible",
                )
            )
            oauth = OAuthAccount(
                workspace_id=created_ws_id,
                posting_channel_id="UC_post_susp",
                posting_channel_name="Poster",
                encrypted_access_token=encrypt_token("tok"),
                encrypted_refresh_token=encrypt_token("ref"),
                token_expires_at=now + timedelta(hours=1),
                publishing_enabled=True,
            )
            db.add(oauth)
            await db.flush()
            db.add(
                Comment(
                    workspace_id=created_ws_id,
                    video_id=vid.id,
                    tone="analytical",
                    text="Great breakdown of the architecture.",
                    relevance_score=85,
                    originality_score=85,
                    engagement_score=85,
                    naturalness_score=85,
                    rank_score=85,
                    state="scheduled",
                    approved_at=now,
                    approved_text="Great breakdown of the architecture.",
                    confirmed_text="Great breakdown of the architecture.",
                    posting_channel_id="UC_post_susp",
                    posting_identity="Poster",
                    posting_authorization_version=oauth.authorization_version,
                    due_at=now - timedelta(seconds=5),
                )
            )

        async with async_session_factory.begin() as db:
            assert await claim_workspace_video(db) is None
        async with async_session_factory() as db:
            assert await dispatch_due_comments(db, include_legacy=False) == 0

        # Reactivate and reset/generate password -> old password fails, new password works.
        login_rate_limiter.reset()
        assert (
            await client.patch(
                f"/api/admin/users/{created_id}", headers=sa_csrf, json={"is_active": True}
            )
        ).status_code == 200
        assert (
            await u_client.post(
                "/api/auth/login", json={"email": "renamed@example.com", "password": gen_pw}
            )
        ).status_code == 200
        pw_reset_resp = await client.post(
            f"/api/admin/users/{created_id}/password",
            headers=sa_csrf,
            json={"generate_password": True},
        )
        assert pw_reset_resp.status_code == 200
        assert pw_reset_resp.headers.get("cache-control") == "no-store"
        new_pw = pw_reset_resp.json()["generated_password"]
        assert new_pw and new_pw != gen_pw
        assert (await u_client.get("/api/auth/me")).status_code == 401
        assert (
            await u_client.post(
                "/api/auth/login", json={"email": "renamed@example.com", "password": gen_pw}
            )
        ).status_code == 401
        assert (
            await u_client.post(
                "/api/auth/login", json={"email": "renamed@example.com", "password": new_pw}
            )
        ).status_code == 200

    # Delete / close user -> revokes integrations and removes unpreserved account.
    monkeypatch.setattr("app.services.account_closure.revoke_google_token", AsyncMock())
    monkeypatch.setattr("app.services.account_closure.send_hub_request", AsyncMock())
    del_resp = await client.delete(f"/api/admin/users/{created_id}", headers=sa_csrf)
    assert del_resp.status_code == 200
    assert del_resp.json() == {"status": "closed"}
    async with async_session_factory() as db:
        assert await db.scalar(select(User.id).where(User.id == created_id)) is None


async def test_limits_precedence_reset_counter_and_privacy_isolation(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, user_id, ws_id = await _seed_superadmin_and_user()
    sa_csrf = await _login(client, username="admin")

    # Seed private user secrets/drafts to assert superadmin endpoints never leak them.
    now = datetime.now(UTC)
    async with async_session_factory.begin() as db:
        db.add(
            OAuthAccount(
                workspace_id=ws_id,
                posting_channel_id="UC_SECRET_OAUTH_CHANNEL",
                posting_channel_name="Secret Channel Name",
                encrypted_access_token=encrypt_token("super-secret-oauth-access-token"),
                encrypted_refresh_token=encrypt_token("super-secret-oauth-refresh-token"),
                token_expires_at=now + timedelta(hours=1),
                publishing_enabled=False,
            )
        )
        db.add(
            TelegramBinding(
                workspace_id=ws_id,
                bot_id=987654321,
                bot_username="secret_private_bot",
                encrypted_token=encrypt_token("12345:SECRET_TELEGRAM_TOKEN"),
                webhook_id="00000000-0000-0000-0000-000000000111",
                webhook_secret_digest="digest",
                chat_id=555666777,
                chat_label="Private Owner Chat",
                chat_confirmed_at=now,
            )
        )
        db.add(
            AppSettings(
                workspace_id=ws_id,
                custom_generation_prompt="DO_NOT_LEAK_CUSTOM_PROMPT",
            )
        )
        ch = Channel(
            youtube_channel_id="UC_lim_1",
            resolved_name="Limit One",
            display_name="Limit One",
            is_active=True,
        )
        db.add(ch)
        await db.flush()
        vid = Video(
            youtube_video_id="vid_lim_1",
            channel_id=ch.id,
            title="Limit Video",
            published_at=now,
            detected_at=now,
        )
        db.add(vid)
        await db.flush()
        db.add(
            WorkspaceFollow(
                workspace_id=ws_id,
                channel_id=ch.id,
                display_name="Limit One",
                monitoring_started_at=now - timedelta(minutes=1),
                is_active=True,
            )
        )
        db.add(
            WorkspaceVideo(
                workspace_id=ws_id,
                video_id=vid.id,
                channel_id=ch.id,
                detected_at=now,
                processing_state="eligible",
            )
        )
        await db.flush()
        db.add(
            Comment(
                workspace_id=ws_id,
                video_id=vid.id,
                tone="question",
                text="DO_NOT_LEAK_PRIVATE_DRAFT_TEXT",
                relevance_score=80,
                originality_score=80,
                engagement_score=80,
                naturalness_score=80,
                rank_score=80,
                state="approved",
                approved_at=now,
                approved_text="DO_NOT_LEAK_PRIVATE_DRAFT_TEXT",
            )
        )

    # Privacy isolation check on /api/admin/users.
    users_resp = await client.get("/api/admin/users", headers=sa_csrf)
    assert users_resp.status_code == 200
    serialized = json.dumps(users_resp.json())
    for forbidden in (
        "UC_SECRET_OAUTH_CHANNEL",
        "Secret Channel Name",
        "super-secret-oauth-access-token",
        "secret_private_bot",
        "12345:SECRET_TELEGRAM_TOKEN",
        "Private Owner Chat",
        "DO_NOT_LEAK_CUSTOM_PROMPT",
        "DO_NOT_LEAK_PRIVATE_DRAFT_TEXT",
    ):
        assert forbidden not in serialized

    target_user = next(u for u in users_resp.json() if u["id"] == user_id)
    assert target_user["oauth_connected"] is True
    assert target_user["telegram_connected"] is True

    # Global limit update & env fallback check.
    patch_global = await client.patch(
        "/api/admin/limits",
        headers=sa_csrf,
        json={
            "registration_enabled": True,
            "workspace_follow_limit": 2,
            "workspace_daily_generation_limit": 4,
            "daily_publish_limit": 7,
        },
    )
    assert patch_global.status_code == 200
    assert patch_global.json()["registration_enabled"] is True
    assert (await client.get("/api/auth/notices")).json()["public_signup_enabled"] is True

    # Per-workspace limit overrides take precedence over global defaults.
    ws_override = await client.patch(
        f"/api/admin/workspaces/{ws_id}/limits",
        headers=sa_csrf,
        json={"follow_limit": 1, "daily_generation_limit": 2, "daily_publish_limit": 1},
    )
    assert ws_override.status_code == 200
    assert ws_override.json()["effective_follow_limit"] == 1
    assert ws_override.json()["effective_daily_generation_limit"] == 2
    assert ws_override.json()["effective_daily_publish_limit"] == 1

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as reg:
        reg_csrf = await _login(reg, email="user1@example.com")

        # Follow limit override (1) blocks adding a second channel.
        monkeypatch.setattr(
            "app.routes.channels.fetch_channel_info",
            AsyncMock(return_value=YouTubeChannelInfo("UC_lim_2", "Limit Two")),
        )
        follow_err = await reg.post(
            "/api/channels", headers=reg_csrf, json={"youtube_channel_id": "UC_lim_2"}
        )
        assert follow_err.status_code == 409

        # Settings reflects workspace publish limit override (1).
        assert (await reg.get("/api/settings")).json()["daily_publish_limit"] == 1

        # Exhaust workspace daily generation override (2) -> /videos shows generation_limited.
        async with async_session_factory.begin() as db:
            ws_row = await db.get(Workspace, ws_id)
            assert ws_row is not None
            from zoneinfo import ZoneInfo

            ws_row.generation_day = datetime.now(UTC).astimezone(ZoneInfo("Asia/Kolkata")).date()
            ws_row.generation_attempts = 2

        vids = (await reg.get("/api/videos")).json()
        assert vids[0]["processing_state"] == "generation_limited"
        assert vids[0]["status_reason"] == "Daily draft generation limit reached"
        async with async_session_factory.begin() as db:
            assert await claim_workspace_video(db) is None

        # Superadmin resets today's generation limit -> eligible and claimable again.
        reset_resp = await client.post(
            f"/api/admin/workspaces/{ws_id}/reset-generation-limit",
            headers=sa_csrf,
        )
        assert reset_resp.status_code == 200
        assert reset_resp.json()["generation_used_today"] == 0
        assert (await reg.get("/api/videos")).json()[0]["processing_state"] == "eligible"

        # Clearing workspace overrides returns to global defaults (follow_limit=2, gen=4, pub=7).
        cleared = await client.patch(
            f"/api/admin/workspaces/{ws_id}/limits",
            headers=sa_csrf,
            json={
                "follow_limit": None,
                "daily_generation_limit": None,
                "daily_publish_limit": None,
            },
        )
        assert cleared.status_code == 200
        assert cleared.json()["effective_follow_limit"] == 2
        assert cleared.json()["effective_daily_generation_limit"] == 4
        assert cleared.json()["effective_daily_publish_limit"] == 7

        # Clearing global override reverts registration_enabled back to env default (False).
        reverted = await client.patch(
            "/api/admin/limits",
            headers=sa_csrf,
            json={"registration_enabled": None},
        )
        assert reverted.status_code == 200
        assert reverted.json()["registration_enabled"] == get_settings().registration_enabled

async def test_transcript_settings_are_superadmin_only_and_persist(client: AsyncClient) -> None:
    superadmin_id, _, workspace_id = await _seed_superadmin_and_user()
    async with async_session_factory() as session:
        superadmin_workspace = await session.scalar(
            select(Workspace.id).where(Workspace.owner_user_id == superadmin_id)
        )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as reg:
        csrf = await _login(reg, email="user1@example.com")
        assert (
            await reg.patch("/api/admin/limits", headers=csrf, json={"transcript_enabled": True})
        ).status_code == 403
        assert (
            await reg.patch(
                f"/api/admin/workspaces/{workspace_id}/limits",
                headers=csrf,
                json={"transcript_enabled": False},
            )
        ).status_code == 403
    csrf = await _login(client, username="admin")
    initial = (await client.get("/api/admin/users")).json()
    selected = next(u for u in initial if u["workspace_id"] == workspace_id)
    assert selected["effective_transcript_enabled"] is False
    global_result = await client.patch(
        "/api/admin/limits", headers=csrf, json={"transcript_enabled": True}
    )
    assert global_result.status_code == 200 and global_result.json()["transcript_enabled"] is True
    result = await client.patch(
        f"/api/admin/workspaces/{workspace_id}/limits",
        headers=csrf,
        json={"transcript_enabled": False},
    )
    assert result.status_code == 200 and result.json()["transcript_enabled_override"] is False
    assert result.json()["effective_transcript_enabled"] is True
    global_off = await client.patch(
        "/api/admin/limits", headers=csrf, json={"transcript_enabled": False}
    )
    assert global_off.status_code == 200
    enabled = await client.patch(
        f"/api/admin/workspaces/{workspace_id}/limits", headers=csrf,
        json={"transcript_enabled": True},
    )
    assert enabled.json()["effective_transcript_enabled"] is True
    other_users = (await client.get("/api/admin/users")).json()
    other = next(u for u in other_users if u["workspace_id"] == superadmin_workspace)
    assert other["effective_transcript_enabled"] is False
    result = await client.patch(
        f"/api/admin/workspaces/{workspace_id}/limits", headers=csrf,
        json={"transcript_enabled": False},
    )
    assert result.json()["effective_transcript_enabled"] is False
    users = (await client.get("/api/admin/users")).json()
    assert (
        next(u for u in users if u["workspace_id"] == workspace_id)["transcript_enabled_override"]
        is False
    )
