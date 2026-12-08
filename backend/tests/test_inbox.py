from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.db import async_session_factory
from app.main import app
from app.models import OAuthAccount, PlatformLimits, User, Workspace
from app.security import hash_password
from app.services import inbox as inbox_service
from app.services.oauth import encrypt_token
from app.services.youtube import CommentReplyInfo, InboxThreadInfo, InboxVideoInfo


async def _create_workspace_user(
    email: str,
    *,
    channel_id: str | None = None,
    channel_name: str = "Demo Poster",
    publishing_enabled: bool = True,
) -> tuple[int, int]:
    async with async_session_factory() as session:
        user = User(
            email=email,
            email_verified_at=datetime.now(UTC),
            password_hash=hash_password("CorrectHorse!123"),
            is_active=True,
        )
        session.add(user)
        await session.flush()
        ws = Workspace(owner_user_id=user.id)
        session.add(ws)
        await session.flush()
        if channel_id is not None:
            session.add(
                OAuthAccount(
                    workspace_id=ws.id,
                    posting_channel_id=channel_id,
                    posting_channel_name=channel_name,
                    encrypted_access_token=encrypt_token("fake-access-token"),
                    encrypted_refresh_token=encrypt_token("fake-refresh-token"),
                    token_expires_at=datetime.now(UTC) + timedelta(hours=1),
                    publishing_enabled=publishing_enabled,
                )
            )
        await session.commit()
        return user.id, ws.id


async def _login_email(client: AsyncClient, email: str) -> str:
    resp = await client.post(
        "/api/auth/login",
        json={"email": email, "password": "CorrectHorse!123"},
    )
    assert resp.status_code == 200
    csrf = resp.json()["csrf_token"]
    client.headers["X-CSRF-Token"] = csrf
    return csrf


@pytest.mark.asyncio
async def test_inbox_sync_filters_and_workspace_isolation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _create_workspace_user("owner1@example.com")
    await _create_workspace_user(
        "owner2@example.com",
        channel_id="UC_OWNER_2",
        channel_name="Owner Two",
    )

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as c1:
        await _login_email(c1, "owner1@example.com")

        # Without connected YouTube channel, sync requires Settings connection
        sync_missing = await c1.post("/api/inbox/sync")
        assert sync_missing.status_code == 400

        empty_res = await c1.get("/api/inbox")
        assert empty_res.status_code == 200
        assert empty_res.json()["channel"]["connected"] is False
        assert empty_res.json()["summary"]["total"] == 0

    # Connect owner 1's channel and mock YouTube API responses
    async with async_session_factory() as session:
        owner1 = await session.scalar(select(User).where(User.email == "owner1@example.com"))
        ws1 = await session.scalar(select(Workspace).where(Workspace.owner_user_id == owner1.id))
        session.add(
            OAuthAccount(
                workspace_id=ws1.id,
                posting_channel_id="UC_OWNER_1",
                posting_channel_name="Demo Poster",
                encrypted_access_token=encrypt_token("token-1"),
                encrypted_refresh_token=encrypt_token("refresh-1"),
                token_expires_at=datetime.now(UTC) + timedelta(hours=1),
                publishing_enabled=False,
            )
        )
        await session.commit()

    now = datetime.now(UTC)
    monkeypatch.setattr(
        inbox_service,
        "fetch_channel_comment_threads",
        AsyncMock(
            return_value=[
                InboxThreadInfo(
                    youtube_comment_id="yt_c_1",
                    youtube_video_id="vid_fastapi",
                    author_display_name="@alex_devops",
                    author_channel_id="UC_ALEX",
                    text="Does this setup work with Redis on 1 GB RAM?",
                    like_count=6,
                    total_reply_count=1,
                    published_at=now - timedelta(minutes=12),
                    replies=[
                        CommentReplyInfo(
                            youtube_reply_id="yt_r_1",
                            author_display_name="@sam_ops",
                            author_channel_id="UC_SAM",
                            text="Curious too!",
                            published_at=now - timedelta(minutes=8),
                        )
                    ],
                ),
                InboxThreadInfo(
                    youtube_comment_id="yt_c_2",
                    youtube_video_id="vid_alembic",
                    author_display_name="@priya_builds",
                    author_channel_id="UC_PRIYA",
                    text="Saved me hours today, thank you! Would love a follow-up.",
                    like_count=12,
                    total_reply_count=1,
                    published_at=now - timedelta(hours=2),
                    replies=[
                        CommentReplyInfo(
                            youtube_reply_id="yt_r_2",
                            author_display_name="Demo Poster",
                            author_channel_id="UC_OWNER_1",
                            text="Glad it helped!",
                            published_at=now - timedelta(hours=1),
                        )
                    ],
                ),
            ]
        ),
    )
    monkeypatch.setattr(
        inbox_service,
        "fetch_videos_metadata_batch",
        AsyncMock(
            return_value={
                "vid_fastapi": InboxVideoInfo(
                    youtube_video_id="vid_fastapi",
                    title="How I Run FastAPI + Postgres on $5",
                    published_at=now - timedelta(days=2),
                    view_count=3840,
                    comment_count=18,
                    duration="11:42",
                ),
                "vid_alembic": InboxVideoInfo(
                    youtube_video_id="vid_alembic",
                    title="Zero-Downtime Alembic Migrations",
                    published_at=now - timedelta(days=5),
                    view_count=1200,
                    comment_count=7,
                    duration="8:15",
                ),
            }
        ),
    )

    async with AsyncClient(transport=transport, base_url="http://testserver") as c1:
        await _login_email(c1, "owner1@example.com")
        sync_resp = await c1.post("/api/inbox/sync")
        assert sync_resp.status_code == 200
        assert sync_resp.json() == {
            "synced_comments": 2,
            "new_comments": 2,
            "updated_comments": 0,
        }

        # Idempotent re-sync updates without duplicating
        resync = await c1.post("/api/inbox/sync")
        assert resync.status_code == 200
        assert resync.json() == {
            "synced_comments": 2,
            "new_comments": 0,
            "updated_comments": 2,
        }

        inbox_all = await c1.get("/api/inbox?sort=likes")
        assert inbox_all.status_code == 200
        payload = inbox_all.json()
        assert payload["summary"]["total"] == 2
        assert payload["summary"]["unreplied_count"] == 1
        assert payload["summary"]["replied"] == 1
        assert payload["channel"]["posting_channel_name"] == "Demo Poster"
        assert len(payload["videos"]) == 2
        # Sorted by likes descending -> yt_c_2 (12 likes) first
        assert payload["items"][0]["youtube_comment_id"] == "yt_c_2"
        assert payload["items"][0]["status"] == "replied"
        assert payload["items"][1]["youtube_comment_id"] == "yt_c_1"
        assert payload["items"][1]["intent"] == "question"
        assert payload["items"][1]["video_duration"] == "11:42"

        # Status & search filters
        needs_reply = await c1.get("/api/inbox?status=needs_reply&q=Redis")
        assert needs_reply.status_code == 200
        assert len(needs_reply.json()["items"]) == 1
        assert needs_reply.json()["items"][0]["author_display_name"] == "@alex_devops"

    # Second workspace cannot see or mutate owner1's inbox comments
    async with AsyncClient(transport=transport, base_url="http://testserver") as c2:
        await _login_email(c2, "owner2@example.com")
        other_inbox = await c2.get("/api/inbox")
        assert other_inbox.status_code == 200
        assert other_inbox.json()["summary"]["total"] == 0


@pytest.mark.asyncio
async def test_inbox_ai_draft_lifecycle_and_ignore_actions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _create_workspace_user(
        "creator@example.com",
        channel_id="UC_CREATOR_1",
        channel_name="Creator Studio",
        publishing_enabled=True,
    )

    now = datetime.now(UTC)
    monkeypatch.setattr(
        inbox_service,
        "fetch_channel_comment_threads",
        AsyncMock(
            return_value=[
                InboxThreadInfo(
                    youtube_comment_id="yt_c_draft_1",
                    youtube_video_id="vid_1",
                    author_display_name="@alex_devops",
                    author_channel_id="UC_ALEX",
                    text="How do you cap Redis memory cleanly?",
                    like_count=4,
                    total_reply_count=0,
                    published_at=now,
                    replies=[],
                )
            ]
        ),
    )
    monkeypatch.setattr(
        inbox_service,
        "fetch_videos_metadata_batch",
        AsyncMock(
            return_value={
                "vid_1": InboxVideoInfo(
                    youtube_video_id="vid_1",
                    title="FastAPI on $5 VM",
                    published_at=now - timedelta(days=1),
                    view_count=900,
                    comment_count=3,
                    duration="10:05",
                )
            }
        ),
    )
    monkeypatch.setattr(
        inbox_service,
        "generate_inbox_reply_candidates",
        AsyncMock(
            side_effect=[
                {
                    "intent": "question",
                    "replies": [
                        {
                            "type": "helpful",
                            "text": (
                                "Set maxmemory 64mb with allkeys-lru and keep 512MB swap enabled."
                            ),
                            "quality_score": 92,
                        },
                        {
                            "type": "concise",
                            "text": (
                                "Use maxmemory 64mb and allkeys-lru so Redis keeps RAM bounded."
                            ),
                            "quality_score": 85,
                        },
                    ],
                },
                {
                    "intent": "question",
                    "replies": [
                        {
                            "type": "concise",
                            "text": (
                                "Cap Redis at maxmemory 64mb and set allkeys-lru in redis.conf."
                            ),
                            "quality_score": 88,
                        }
                    ],
                },
            ]
        ),
    )

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        await _login_email(client, "creator@example.com")
        await client.post("/api/inbox/sync")
        listing = (await client.get("/api/inbox")).json()
        comment_id = listing["items"][0]["id"]

        gen_resp = await client.post(
            f"/api/inbox/comments/{comment_id}/generate-drafts",
            json={"tone": "helpful"},
        )
        assert gen_resp.status_code == 200
        comment_data = gen_resp.json()
        assert comment_data["status"] == "draft_ready"
        assert len(comment_data["drafts"]) == 2
        first_draft_id = comment_data["drafts"][0]["id"]
        second_draft_id = comment_data["drafts"][1]["id"]

        # Approve first draft
        approved_resp = await client.post(f"/api/inbox/drafts/{first_draft_id}/approve")
        assert approved_resp.status_code == 200
        assert approved_resp.json()["status"] == "approved"
        assert approved_resp.json()["drafts"][0]["state"] == "approved"

        # Editing resets draft back to pending_review and updates comment status
        edit_resp = await client.patch(
            f"/api/inbox/drafts/{first_draft_id}",
            json={"text": "Updated reply with maxmemory 64mb guidance."},
        )
        assert edit_resp.status_code == 200
        assert edit_resp.json()["status"] == "draft_ready"
        assert edit_resp.json()["drafts"][0]["state"] == "pending_review"
        assert "Updated reply" in edit_resp.json()["drafts"][0]["text"]

        # Regenerate second draft and reject first draft
        regen_resp = await client.post(f"/api/inbox/drafts/{second_draft_id}/regenerate")
        assert regen_resp.status_code == 200
        reject_resp = await client.post(f"/api/inbox/drafts/{first_draft_id}/reject")
        assert reject_resp.status_code == 200
        assert len(reject_resp.json()["drafts"]) == 1

        # Ignore then restore, then mark-all-ignored
        ignored = await client.post(
            f"/api/inbox/comments/{comment_id}/ignore",
            json={"ignored": True},
        )
        assert ignored.status_code == 200
        assert ignored.json()["status"] == "ignored"

        restored = await client.post(
            f"/api/inbox/comments/{comment_id}/ignore",
            json={"ignored": False},
        )
        assert restored.status_code == 200
        assert restored.json()["status"] == "draft_ready"

        mark_all = await client.post("/api/inbox/mark-all-ignored", json={})
        assert mark_all.status_code == 200
        assert mark_all.json()["ignored_count"] == 1


@pytest.mark.asyncio
async def test_inbox_publish_preview_explicit_confirm_and_daily_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _create_workspace_user(
        "publisher@example.com",
        channel_id="UC_PUB_CH",
        channel_name="Demo Poster",
        publishing_enabled=False,
    )
    async with async_session_factory() as session:
        session.add(PlatformLimits(id=1, daily_publish_limit=1, global_daily_publish_limit=5))
        await session.commit()

    now = datetime.now(UTC)
    monkeypatch.setattr(
        inbox_service,
        "fetch_channel_comment_threads",
        AsyncMock(
            return_value=[
                InboxThreadInfo(
                    youtube_comment_id="yt_pub_1",
                    youtube_video_id="vid_pub",
                    author_display_name="@viewer1",
                    author_channel_id="UC_V1",
                    text="Great guide!",
                    like_count=2,
                    total_reply_count=0,
                    published_at=now,
                    replies=[],
                ),
                InboxThreadInfo(
                    youtube_comment_id="yt_pub_2",
                    youtube_video_id="vid_pub",
                    author_display_name="@viewer2",
                    author_channel_id="UC_V2",
                    text="Can you share your Docker config too?",
                    like_count=1,
                    total_reply_count=0,
                    published_at=now - timedelta(minutes=5),
                    replies=[],
                ),
            ]
        ),
    )
    monkeypatch.setattr(
        inbox_service,
        "fetch_videos_metadata_batch",
        AsyncMock(
            return_value={
                "vid_pub": InboxVideoInfo(
                    youtube_video_id="vid_pub",
                    title="Production FastAPI",
                    published_at=now - timedelta(days=1),
                    view_count=500,
                    comment_count=2,
                    duration="09:10",
                )
            }
        ),
    )
    mock_post_reply = AsyncMock(
        return_value=CommentReplyInfo(
            youtube_reply_id="yt_posted_reply_1",
            author_display_name="Demo Poster",
            author_channel_id="UC_PUB_CH",
            text="Thanks! Appreciate you watching.",
            published_at=now,
        )
    )
    monkeypatch.setattr(inbox_service, "post_comment_reply", mock_post_reply)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        await _login_email(client, "publisher@example.com")
        await client.post("/api/inbox/sync")
        items = (await client.get("/api/inbox")).json()["items"]
        c1_id = items[0]["id"]
        c2_id = items[1]["id"]

        # Save custom draft on c1
        saved = await client.post(
            f"/api/inbox/comments/{c1_id}/custom-draft",
            json={"text": "Thanks! Appreciate you watching."},
        )
        assert saved.status_code == 201
        draft_id = saved.json()["drafts"][0]["id"]

        # Cannot publish while publishing switch is OFF
        preview_off = await client.get(
            f"/api/inbox/comments/{c1_id}/publish-preview",
            params={"draft_id": draft_id},
        )
        assert preview_off.status_code == 400

        # Enable publishing in Settings
        enable = await client.patch("/api/settings", json={"publishing_enabled": True})
        assert enable.status_code == 200

        # Request explicit Publish confirmation preview
        preview = await client.get(
            f"/api/inbox/comments/{c1_id}/publish-preview",
            params={"draft_id": draft_id},
        )
        assert preview.status_code == 200
        confirmation = preview.json()["confirmation"]

        # Tampered confirmation is rejected without calling YouTube
        bad_confirm = await client.post(
            f"/api/inbox/comments/{c1_id}/publish-reply",
            json={"draft_id": draft_id, "confirmation": "wrong-token"},
        )
        assert bad_confirm.status_code == 409
        assert mock_post_reply.await_count == 0

        # Explicit confirmed publish succeeds
        published = await client.post(
            f"/api/inbox/comments/{c1_id}/publish-reply",
            json={"draft_id": draft_id, "confirmation": confirmation},
        )
        assert published.status_code == 200
        pub_data = published.json()
        assert pub_data["status"] == "replied"
        assert pub_data["drafts"][0]["state"] == "posted"
        assert pub_data["drafts"][0]["youtube_reply_id"] == "yt_posted_reply_1"
        assert len(pub_data["thread_replies"]) == 1
        assert mock_post_reply.await_count == 1

        # Daily limit (1/1) is now reflected and blocks a second publish today
        after = (await client.get("/api/inbox")).json()
        assert after["channel"]["daily_used_count"] == 1
        assert after["channel"]["daily_publish_limit"] == 1

        preview2 = await client.get(
            f"/api/inbox/comments/{c2_id}/publish-preview",
            params={"text": "Direct custom reply"},
        )
        assert preview2.status_code == 200
        blocked = await client.post(
            f"/api/inbox/comments/{c2_id}/publish-reply",
            json={
                "text": "Direct custom reply",
                "confirmation": preview2.json()["confirmation"],
            },
        )
        assert blocked.status_code == 429
        assert mock_post_reply.await_count == 1
