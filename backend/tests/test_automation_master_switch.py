from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.db import async_session_factory
from app.jobs import process_pending_videos
from app.main import app
from app.models import (
    Channel,
    Comment,
    InboxComment,
    TelegramAlert,
    TelegramBinding,
    User,
    Video,
    Workspace,
    WorkspaceVideo,
)
from app.services.oauth import encrypt_token
from app.services.replies import poll_workspace_replies
from app.services.websub import build_topic_url
from app.services.workspace_telegram import deliver_telegram_alerts, enqueue_alert
from app.services.youtube import CommentReplyInfo, YouTubeChannelInfo, YouTubeVideoMetadata
from tests.test_channels_websub_videos import _atom_payload, _sign_body
from tests.test_shared_websub import setup_workspaces, verify
from tests.test_workspace_api import sign_in


def _draft_payload(title: str = "Workflow Architecture") -> dict:
    return {
        "context": {
            "topic": title,
            "content_style": "Technical guide",
            "key_points": ["Isolation controls"],
        },
        "comments": [
            {
                "type": "curious",
                "text": (
                    "Your Workflow Architecture breakdown on queue partitioning looks solid; "
                    "how did you tune retry backoff windows under peak burst traffic?"
                ),
                "relevance": 91,
                "originality": 82,
                "engagement": 86,
                "naturalness": 92,
            }
        ],
    }


@pytest.mark.asyncio
async def test_master_switch_settings_admin_and_pending_alert_cancellation(
    client: AsyncClient,
) -> None:
    await setup_workspaces()
    now = datetime.now(UTC)
    async with async_session_factory() as db:
        legacy_user = await db.scalar(select(User).where(User.username == "legacy"))
        assert legacy_user is not None
        legacy_user.is_superadmin = True
        ws_ids = (await db.scalars(select(Workspace.id).order_by(Workspace.id))).all()
        for idx, ws_id in enumerate(ws_ids, start=1):
            db.add(
                TelegramBinding(
                    workspace_id=ws_id,
                    bot_id=9100 + idx,
                    bot_username=f"master_bot_{idx}",
                    encrypted_token=encrypt_token(f"tok_{idx}"),
                    webhook_id=uuid4(),
                    webhook_secret_digest=f"{idx + 10:064d}",
                    chat_id=2000 + idx,
                    chat_confirmed_at=now,
                    draft_alerts=True,
                    reply_alerts=True,
                )
            )
        await db.flush()
        for ws_id in ws_ids:
            await enqueue_alert(db, ws_id, "drafts", 99)
        await db.commit()
        ws1_id, ws2_id = ws_ids

    admin_headers = await sign_in(client, username="legacy")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as other:
        other_headers = await sign_in(other, email="new@example.test")

        s2 = await other.get("/api/settings")
        assert s2.status_code == 200
        assert s2.json()["automation_enabled"] is True

        # User 2 stops everything with one switch in Settings.
        paused = await other.patch(
            "/api/settings",
            headers=other_headers,
            json={"automation_enabled": False},
        )
        assert paused.status_code == 200
        assert paused.json()["automation_enabled"] is False

    async with async_session_factory() as db:
        alerts_ws1 = (
            await db.scalars(select(TelegramAlert).where(TelegramAlert.workspace_id == ws1_id))
        ).all()
        alerts_ws2 = (
            await db.scalars(select(TelegramAlert).where(TelegramAlert.workspace_id == ws2_id))
        ).all()
        assert len(alerts_ws1) == 1
        assert len(alerts_ws2) == 0

    # Superadmin sees per-user state and can resume/pause user 2 from Admin.
    users = (await client.get("/api/admin/users")).json()
    ws2_row = next(u for u in users if u["workspace_id"] == ws2_id)
    assert ws2_row["automation_enabled"] is False

    resumed = await client.patch(
        f"/api/admin/workspaces/{ws2_id}/limits",
        headers=admin_headers,
        json={"automation_enabled": True},
    )
    assert resumed.status_code == 200
    assert resumed.json()["automation_enabled"] is True


@pytest.mark.asyncio
async def test_master_switch_stops_generation_alerts_polling_and_inbox_user_wise(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await setup_workspaces()
    monkeypatch.setattr(
        "app.routes.channels.fetch_channel_info",
        AsyncMock(return_value=YouTubeChannelInfo("UC_MASTER_SRC", "Master Source")),
    )
    hub = AsyncMock()
    monkeypatch.setattr("app.services.subscriptions.request_hub_subscription", hub)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as other:
        h_paused = await sign_in(client, username="legacy")
        h_active = await sign_in(other, email="new@example.test")

        for api, headers in ((client, h_paused), (other, h_active)):
            resp = await api.post(
                "/api/channels",
                headers=headers,
                json={"youtube_channel_id": "UC_MASTER_SRC", "category": "Tech"},
            )
            assert resp.status_code == 201
        assert (
            await verify(client, "subscribe", "120", topic=build_topic_url("UC_MASTER_SRC"))
        ).status_code == 200

        now = datetime.now(UTC)
        async with async_session_factory() as db:
            ws1, ws2 = (await db.scalars(select(Workspace).order_by(Workspace.id))).all()
            ch = (
                await db.scalars(
                    select(Channel).where(Channel.youtube_channel_id == "UC_MASTER_SRC")
                )
            ).first()
            assert ch is not None

            for idx, ws in enumerate((ws1, ws2), start=1):
                db.add(
                    TelegramBinding(
                        workspace_id=ws.id,
                        bot_id=9200 + idx,
                        bot_username=f"pipe_bot_{idx}",
                        encrypted_token=encrypt_token(f"tok_pipe_{idx}"),
                        webhook_id=uuid4(),
                        webhook_secret_digest=f"{idx + 20:064d}",
                        chat_id=3000 + idx,
                        chat_confirmed_at=now,
                        draft_alerts=True,
                        reply_alerts=True,
                    )
                )

            existing_vid = Video(
                youtube_video_id="vid_existing_master",
                channel_id=ch.id,
                title="Existing Video",
                description="Detailed production architecture guide.",
                published_at=now,
                detected_at=now,
                processing_state="shared:eligible",
            )
            db.add(existing_vid)
            await db.flush()
            for ws in (ws1, ws2):
                db.add(
                    WorkspaceVideo(
                        workspace_id=ws.id,
                        video_id=existing_vid.id,
                        channel_id=ch.id,
                        detected_at=now,
                        processing_state="ready",
                    )
                )
            await db.flush()
            c_paused = Comment(
                workspace_id=ws1.id,
                video_id=existing_vid.id,
                tone="curious",
                text="Paused user existing draft comment.",
                relevance_score=90,
                originality_score=85,
                engagement_score=85,
                naturalness_score=90,
                rank_score=88,
                state="pending_review",
                is_initial=True,
            )
            c_posted_paused = Comment(
                workspace_id=ws1.id,
                video_id=existing_vid.id,
                tone="insightful",
                text="Posted comment for paused user reply polling test.",
                relevance_score=90,
                originality_score=85,
                engagement_score=85,
                naturalness_score=90,
                rank_score=88,
                state="posted",
                posted_at=now - timedelta(hours=1),
                youtube_comment_id="yt_posted_paused_1",
                posting_channel_id="UC_POST_1",
                is_initial=False,
            )
            c_posted_active = Comment(
                workspace_id=ws2.id,
                video_id=existing_vid.id,
                tone="insightful",
                text="Posted comment for active user reply polling test.",
                relevance_score=90,
                originality_score=85,
                engagement_score=85,
                naturalness_score=90,
                rank_score=88,
                state="posted",
                posted_at=now - timedelta(hours=1),
                youtube_comment_id="yt_posted_active_2",
                posting_channel_id="UC_POST_2",
                is_initial=False,
            )
            inbox_paused = InboxComment(
                workspace_id=ws1.id,
                posting_channel_id="UC_POST_1",
                youtube_comment_id="yt_inbox_paused_1",
                youtube_video_id="vid_existing_master",
                video_title="Existing Video",
                author_display_name="Viewer One",
                text="Great tips!",
                published_at=now,
                status="needs_reply",
            )
            db.add_all([c_paused, c_posted_paused, c_posted_active, inbox_paused])
            await db.commit()
            ws1_id, ws2_id = ws1.id, ws2.id
            c_paused_id = c_paused.id
            inbox_paused_id = inbox_paused.id

        # Workspace 1 toggles master switch OFF; Workspace 2 stays ON.
        assert (
            await client.patch(
                "/api/settings",
                headers=h_paused,
                json={"automation_enabled": False},
            )
        ).status_code == 200

        # Manual regeneration & Inbox AI draft generation are blocked without burning quota.
        repl_mock = AsyncMock()
        inbox_llm_mock = AsyncMock()
        monkeypatch.setattr("app.routes.comments.request_replacement_drafts", repl_mock)
        monkeypatch.setattr("app.services.inbox.generate_inbox_reply_candidates", inbox_llm_mock)

        regen = await client.post(f"/api/comments/{c_paused_id}/regenerate", headers=h_paused)
        assert regen.status_code == 409
        assert repl_mock.await_count == 0

        inbox_gen = await client.post(
            f"/api/inbox/comments/{inbox_paused_id}/generate-drafts",
            headers=h_paused,
            json={"tone": "helpful"},
        )
        assert inbox_gen.status_code == 409
        assert inbox_llm_mock.await_count == 0

        # Deliver new video upload for the shared channel.
        secret = hub.await_args.kwargs["hub_secret"]
        payload = _atom_payload("UC_MASTER_SRC", "vid_new_master")
        assert (
            await client.post(
                "/webhook",
                content=payload,
                headers={"X-Hub-Signature": _sign_body(payload, secret)},
            )
        ).status_code == 202

        async def fake_fetch(vid: str) -> YouTubeVideoMetadata:
            return YouTubeVideoMetadata(
                youtube_video_id=vid,
                youtube_channel_id="UC_MASTER_SRC",
                channel_title="Master Source",
                title="Workflow Architecture",
                description="Detailed breakdown of queue partitioning and retries.",
                published_at=now,
                view_count=100,
                privacy_status="public",
                duration_seconds=300,
                is_short=False,
            )

        gen_mock = AsyncMock(return_value=_draft_payload())
        monkeypatch.setattr("app.jobs.fetch_video_metadata", fake_fetch)
        monkeypatch.setattr("app.services.draft_generation.generate_initial_drafts", gen_mock)
        monkeypatch.setattr(
            "app.services.draft_generation.request_replacement_drafts",
            AsyncMock(return_value={"comments": []}),
        )

        while await process_pending_videos() > 0:
            pass

        # Only Workspace 2 ran draft generation.
        assert gen_mock.await_count == 1
        vids_1 = {v["youtube_video_id"]: v for v in (await client.get("/api/videos")).json()}
        vids_2 = {v["youtube_video_id"]: v for v in (await other.get("/api/videos")).json()}
        assert vids_1["vid_new_master"]["processing_state"] == "skipped"
        assert "paused" in (vids_1["vid_new_master"]["status_reason"] or "").lower()
        assert vids_2["vid_new_master"]["processing_state"] == "ready"

        # Reply polling runs ONLY for Workspace 2, never Workspace 1.
        reply_fetch = AsyncMock(
            return_value={
                "yt_posted_active_2": [
                    CommentReplyInfo(
                        youtube_reply_id="reply_active_1",
                        author_display_name="Viewer Two",
                        author_channel_id="UC_VIEWER_2",
                        text="Thanks for the explanation!",
                        published_at=now,
                    )
                ]
            }
        )
        monkeypatch.setattr("app.services.replies.fetch_comment_replies", reply_fetch)
        await poll_workspace_replies()
        assert reply_fetch.await_count == 1
        assert reply_fetch.await_args.args[0] == ["yt_posted_active_2"]

        # Workspace 1 has 0 Telegram alerts queued, Workspace 2 has 2 (drafts + reply).
        tg_api = AsyncMock(return_value={"message_id": 1})
        monkeypatch.setattr("app.services.workspace_telegram.telegram_api", tg_api)
        async with async_session_factory() as db:
            ws1_obj = await db.get(Workspace, ws1_id)
            assert ws1_obj is not None and ws1_obj.generation_attempts == 0
            alerts_1 = (
                await db.scalars(select(TelegramAlert).where(TelegramAlert.workspace_id == ws1_id))
            ).all()
            alerts_2 = (
                await db.scalars(select(TelegramAlert).where(TelegramAlert.workspace_id == ws2_id))
            ).all()
            assert len(alerts_1) == 0
            assert len(alerts_2) == 2

        # Verify deliver_telegram_alerts silently drops any stale alert for Workspace 1.
        async with async_session_factory.begin() as db:
            db.add(
                TelegramAlert(
                    workspace_id=ws1_id,
                    kind="drafts",
                    target_id=123,
                    webhook_id=uuid4(),
                    chat_id=3001,
                    chat_confirmed_at=now,
                    due_at=now - timedelta(seconds=1),
                    expires_at=now + timedelta(hours=1),
                )
            )
        await deliver_telegram_alerts()
        # Only Workspace 2's 2 alerts were sent; Workspace 1's stale alert was dropped silently.
        assert tg_api.await_count == 2
        for call in tg_api.await_args_list:
            assert call.args[2]["chat_id"] == 3002
