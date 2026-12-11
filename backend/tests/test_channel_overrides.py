from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from app.db import async_session_factory
from app.jobs import process_pending_videos
from app.main import app
from app.models import (
    Comment,
    OAuthAccount,
    Subscription,
    TelegramAlert,
    TelegramBinding,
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


def _draft_payload(title: str = "Channel Override Video") -> dict:
    return {
        "context": {
            "topic": title,
            "content_style": "Technical breakdown",
            "key_points": ["Isolation controls"],
        },
        "comments": [
            {
                "type": "curious",
                "text": (
                    f"Interesting take in {title}; what tradeoffs did you notice with "
                    "worker partitioning and retry scheduling under burst load?"
                ),
                "relevance": 91,
                "originality": 83,
                "engagement": 87,
                "naturalness": 92,
            }
        ],
    }


@pytest.mark.asyncio
async def test_channel_override_crud_reset_and_workspace_isolation(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await setup_workspaces()
    monkeypatch.setattr(
        "app.routes.channels.fetch_channel_info",
        AsyncMock(return_value=YouTubeChannelInfo("UC_CH_CRUD", "Shared Channel")),
    )
    monkeypatch.setattr("app.services.subscriptions.request_hub_subscription", AsyncMock())

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as other:
        h1 = await sign_in(client, username="legacy")
        h2 = await sign_in(other, email="new@example.test")

        c1 = await client.post(
            "/api/channels",
            headers=h1,
            json={"youtube_channel_id": "UC_CH_CRUD", "category": "AI"},
        )
        c2 = await other.post(
            "/api/channels",
            headers=h2,
            json={"youtube_channel_id": "UC_CH_CRUD", "category": "AI"},
        )
        assert c1.status_code == 201 and c2.status_code == 201
        ch_id = c1.json()["id"]
        assert c1.json()["custom_generation_prompt"] is None
        assert c1.json()["auto_reply_enabled"] is None
        assert c1.json()["shorts_comments_enabled"] is None
        assert c1.json()["automation_enabled"] is None

        updated = await client.put(
            f"/api/channels/{ch_id}",
            headers=h1,
            json={
                "display_name": "Shared Channel Renamed",
                "category": "Systems",
                "custom_generation_prompt": "Keep tone dry and concise.",
                "auto_reply_enabled": True,
                "shorts_comments_enabled": False,
                "automation_enabled": False,
            },
        )
        assert updated.status_code == 200
        body = updated.json()
        assert body["custom_generation_prompt"] == "Keep tone dry and concise."
        assert body["auto_reply_enabled"] is True
        assert body["shorts_comments_enabled"] is False
        assert body["automation_enabled"] is False

        # Other workspace following the same channel keeps default (null) overrides.
        ws2_channels = (await other.get("/api/channels")).json()
        ws2_ch = next(row for row in ws2_channels if row["id"] == ch_id)
        assert ws2_ch["custom_generation_prompt"] is None
        assert ws2_ch["auto_reply_enabled"] is None
        assert ws2_ch["shorts_comments_enabled"] is None
        assert ws2_ch["automation_enabled"] is None

        # Sending null/whitespace resets channel overrides back to global inheritance.
        reset = await client.put(
            f"/api/channels/{ch_id}",
            headers=h1,
            json={
                "custom_generation_prompt": "   ",
                "auto_reply_enabled": None,
                "shorts_comments_enabled": None,
                "automation_enabled": None,
            },
        )
        assert reset.status_code == 200
        reset_body = reset.json()
        assert reset_body["custom_generation_prompt"] is None
        assert reset_body["auto_reply_enabled"] is None
        assert reset_body["shorts_comments_enabled"] is None
        assert reset_body["automation_enabled"] is None


@pytest.mark.asyncio
async def test_channel_prompt_shorts_and_autocomment_overrides(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await setup_workspaces()
    infos = {
        "UC_OV_ALPHA": YouTubeChannelInfo("UC_OV_ALPHA", "Alpha Channel"),
        "UC_OV_BETA": YouTubeChannelInfo("UC_OV_BETA", "Beta Channel"),
    }
    monkeypatch.setattr(
        "app.routes.channels.fetch_channel_info",
        AsyncMock(side_effect=lambda raw: infos[raw]),
    )
    monkeypatch.setattr("app.services.subscriptions.request_hub_subscription", AsyncMock())

    headers = await sign_in(client, username="legacy")
    r_alpha = await client.post(
        "/api/channels",
        headers=headers,
        json={"youtube_channel_id": "UC_OV_ALPHA", "category": "Backend"},
    )
    r_beta = await client.post(
        "/api/channels",
        headers=headers,
        json={"youtube_channel_id": "UC_OV_BETA", "category": "Frontend"},
    )
    alpha_id = r_alpha.json()["id"]
    assert r_beta.status_code == 201

    assert (
        await verify(client, "subscribe", "120", topic=build_topic_url("UC_OV_ALPHA"))
    ).status_code == 200
    assert (
        await verify(client, "subscribe", "120", topic=build_topic_url("UC_OV_BETA"))
    ).status_code == 200

    # Global settings: custom prompt set, auto-comment OFF, shorts ON.
    # Alpha overrides: custom prompt + auto-comment ON + shorts OFF.
    # Beta inherits global settings.
    async with async_session_factory() as db:
        ws = (await db.scalars(select(Workspace))).first()
        assert ws is not None
        db.add(
            OAuthAccount(
                workspace_id=ws.id,
                posting_channel_id="UC_POST_OVERRIDE",
                posting_channel_name="Poster Channel",
                encrypted_access_token=encrypt_token("access-override-tok"),
                encrypted_refresh_token=encrypt_token("refresh-override-tok"),
                token_expires_at=datetime.now(UTC) + timedelta(hours=1),
                publishing_enabled=True,
            )
        )
        await db.commit()

    assert (
        await client.patch(
            "/api/settings",
            headers=headers,
            json={
                "custom_generation_prompt": "GLOBAL_PROMPT",
                "auto_reply_enabled": False,
                "shorts_comments_enabled": True,
                "publish_delay_seconds": 60,
            },
        )
    ).status_code == 200

    assert (
        await client.put(
            f"/api/channels/{alpha_id}",
            headers=headers,
            json={
                "custom_generation_prompt": "ALPHA_CUSTOM_PROMPT",
                "auto_reply_enabled": True,
                "shorts_comments_enabled": False,
            },
        )
    ).status_code == 200

    # Deliver: (1) regular video on Alpha, (2) Short on Alpha, (3) Short on Beta.
    now = datetime.now(UTC)
    meta_map = {
        "vid_alpha_reg": YouTubeVideoMetadata(
            youtube_video_id="vid_alpha_reg",
            youtube_channel_id="UC_OV_ALPHA",
            title="Alpha Regular Video",
            description=(
                "Deep dive on PostgreSQL partitioning, worker concurrency, and "
                "retry scheduling under load."
            ),
            channel_title="Alpha Channel",
            published_at=now + timedelta(seconds=1),
            view_count=100,
            privacy_status="public",
            is_short=False,
        ),
        "vid_alpha_short": YouTubeVideoMetadata(
            youtube_video_id="vid_alpha_short",
            youtube_channel_id="UC_OV_ALPHA",
            title="Alpha Short Clip on Database Indexing",
            description="Quick 30s PostgreSQL database indexing tip under high load.",
            channel_title="Alpha Channel",
            published_at=now + timedelta(seconds=2),
            view_count=100,
            privacy_status="public",
            is_short=True,
        ),
        "vid_beta_short": YouTubeVideoMetadata(
            youtube_video_id="vid_beta_short",
            youtube_channel_id="UC_OV_BETA",
            title="React Hydration Bundles",
            description=(
                "Short demo covering client bundle splitting, selective hydration, "
                "and browser paint timings."
            ),
            channel_title="Beta Channel",
            published_at=now + timedelta(seconds=3),
            view_count=100,
            privacy_status="public",
            is_short=True,
        ),
    }

    async def fake_fetch(vid: str):
        return meta_map[vid]

    prompts_seen: list[tuple[str, str | None]] = []

    async def fake_generate(title, category, description, **kwargs):
        prompts_seen.append((title, kwargs.get("custom_prompt")))
        if "Bundles" in title:
            return {
                "context": {
                    "topic": title,
                    "content_style": "Frontend demo",
                    "key_points": ["Selective hydration"],
                },
                "comments": [
                    {
                        "type": "curious",
                        "text": (
                            "Clean React demo on selective hydration; did client bundle "
                            "splitting change your first paint timings noticeably?"
                        ),
                        "relevance": 90,
                        "originality": 85,
                        "engagement": 84,
                        "naturalness": 91,
                    }
                ],
            }
        return _draft_payload(title)

    repl_prompts_seen: list[str | None] = []

    async def fake_replace(*, title, **kwargs):
        repl_prompts_seen.append(kwargs.get("custom_prompt"))
        text = (
            "Fresh angle on database indexing: how much write overhead did that "
            "PostgreSQL index add under high load?"
            if "Indexing" in title
            else (
                f"Fresh angle on {title}: how did you handle PostgreSQL partitioning "
                "connection spikes under load?"
            )
        )
        return {
            "comments": [
                {
                    "type": "curious",
                    "text": text,
                    "relevance": 90,
                    "originality": 88,
                    "engagement": 87,
                    "naturalness": 91,
                }
            ]
        }

    monkeypatch.setattr("app.jobs.fetch_video_metadata", fake_fetch)
    monkeypatch.setattr("app.services.draft_generation.generate_initial_drafts", fake_generate)
    monkeypatch.setattr("app.routes.comments.request_replacement_drafts", fake_replace)

    async with async_session_factory() as db:
        subs = {
            s.channel_id: s.hub_secret
            for s in (await db.scalars(select(Subscription))).all()
        }

    for ch_id, ch_yt, vid_yt in (
        (alpha_id, "UC_OV_ALPHA", "vid_alpha_reg"),
        (alpha_id, "UC_OV_ALPHA", "vid_alpha_short"),
        (r_beta.json()["id"], "UC_OV_BETA", "vid_beta_short"),
    ):
        payload = _atom_payload(ch_yt, vid_yt)
        res = await client.post(
            "/webhook",
            content=payload,
            headers={"X-Hub-Signature": _sign_body(payload, subs[ch_id])},
        )
        assert res.status_code == 202

    await process_pending_videos()

    # Alpha Short should be skipped, leaving only 2 LLM calls (Alpha regular + Beta Short).
    assert dict(prompts_seen) == {
        "Alpha Regular Video": "ALPHA_CUSTOM_PROMPT",
        "React Hydration Bundles": "GLOBAL_PROMPT",
    }

    async with async_session_factory() as db:
        wv_alpha_short = await db.scalar(
            select(WorkspaceVideo)
            .join(Video, Video.id == WorkspaceVideo.video_id)
            .where(Video.youtube_video_id == "vid_alpha_short")
        )
        assert wv_alpha_short is not None
        assert wv_alpha_short.processing_state == "skipped"
        assert wv_alpha_short.status_reason == "Short video comments disabled for this channel"

        alpha_comment = await db.scalar(
            select(Comment)
            .join(Video, Video.id == Comment.video_id)
            .where(Video.youtube_video_id == "vid_alpha_reg")
        )
        beta_comment = await db.scalar(
            select(Comment)
            .join(Video, Video.id == Comment.video_id)
            .where(Video.youtube_video_id == "vid_beta_short")
        )
        assert alpha_comment is not None and beta_comment is not None
        # Alpha auto-comment override ON -> scheduled; Beta inherits global OFF -> pending_review.
        assert alpha_comment.state == "scheduled"
        assert beta_comment.state == "pending_review"

        # Seed a pending draft on Alpha Short to verify regeneration uses channel Shorts override.
        alpha_short_vid = await db.scalar(
            select(Video).where(Video.youtube_video_id == "vid_alpha_short")
        )
        ws_id = wv_alpha_short.workspace_id
        assert alpha_short_vid is not None
        blocked_short_draft = Comment(
            workspace_id=ws_id,
            video_id=alpha_short_vid.id,
            tone="curious",
            text="Seeded draft on Alpha short.",
            relevance_score=80,
            originality_score=80,
            engagement_score=80,
            naturalness_score=80,
            rank_score=80,
            state="pending_review",
            is_initial=True,
        )
        # Seed a pending draft on Alpha regular to test custom_prompt on regenerate.
        regen_alpha_draft = Comment(
            workspace_id=ws_id,
            video_id=alpha_comment.video_id,
            tone="curious",
            text="Draft eligible for regeneration on Alpha.",
            relevance_score=85,
            originality_score=82,
            engagement_score=80,
            naturalness_score=88,
            rank_score=84,
            state="pending_review",
            is_initial=False,
        )
        db.add_all([blocked_short_draft, regen_alpha_draft])
        await db.commit()
        blocked_id = blocked_short_draft.id
        regen_id = regen_alpha_draft.id

    # Regenerating on Alpha Short fails because channel disabled Shorts.
    r_short_block = await client.post(f"/api/comments/{blocked_id}/regenerate", headers=headers)
    assert r_short_block.status_code == 409
    assert "this channel" in r_short_block.json()["detail"]

    # Now flip global shorts OFF and Alpha shorts ON -> regenerate succeeds on Alpha Short!
    assert (
        await client.patch(
            "/api/settings",
            headers=headers,
            json={"shorts_comments_enabled": False},
        )
    ).status_code == 200
    assert (
        await client.put(
            f"/api/channels/{alpha_id}",
            headers=headers,
            json={"shorts_comments_enabled": True},
        )
    ).status_code == 200

    r_regen_ok = await client.post(f"/api/comments/{regen_id}/regenerate", headers=headers)
    assert r_regen_ok.status_code == 200
    assert repl_prompts_seen == ["ALPHA_CUSTOM_PROMPT"]

    r_short_override_ok = await client.post(
        f"/api/comments/{blocked_id}/regenerate", headers=headers
    )
    assert r_short_override_ok.status_code == 200
    assert repl_prompts_seen == ["ALPHA_CUSTOM_PROMPT", "ALPHA_CUSTOM_PROMPT"]

    # Beta Shorts was inheriting global, which is now False -> Beta regeneration blocked (409).
    r_beta_block = await client.post(
        f"/api/comments/{beta_comment.id}/regenerate", headers=headers
    )
    assert r_beta_block.status_code == 409


@pytest.mark.asyncio
async def test_channel_all_events_override_both_directions(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await setup_workspaces()
    infos = {
        "UC_EVT_ON": YouTubeChannelInfo("UC_EVT_ON", "Always On Channel"),
        "UC_EVT_OFF": YouTubeChannelInfo("UC_EVT_OFF", "Paused Channel"),
    }
    monkeypatch.setattr(
        "app.routes.channels.fetch_channel_info",
        AsyncMock(side_effect=lambda raw: infos[raw]),
    )
    monkeypatch.setattr("app.services.subscriptions.request_hub_subscription", AsyncMock())

    headers = await sign_in(client, username="legacy")
    ch_on_id = (
        await client.post(
            "/api/channels",
            headers=headers,
            json={"youtube_channel_id": "UC_EVT_ON", "category": "Tech"},
        )
    ).json()["id"]
    ch_off_id = (
        await client.post(
            "/api/channels",
            headers=headers,
            json={"youtube_channel_id": "UC_EVT_OFF", "category": "Tech"},
        )
    ).json()["id"]

    assert (
        await verify(client, "subscribe", "120", topic=build_topic_url("UC_EVT_ON"))
    ).status_code == 200
    assert (
        await verify(client, "subscribe", "120", topic=build_topic_url("UC_EVT_OFF"))
    ).status_code == 200

    now = datetime.now(UTC)
    async with async_session_factory() as db:
        ws = (await db.scalars(select(Workspace))).first()
        assert ws is not None
        ws_id = ws.id
        db.add(
            TelegramBinding(
                workspace_id=ws_id,
                bot_id=9301,
                bot_username="ch_override_bot",
                encrypted_token=encrypt_token("tok_ch_ov"),
                webhook_id=uuid4(),
                webhook_secret_digest="9" * 64,
                chat_id=4001,
                chat_confirmed_at=now,
                draft_alerts=True,
                reply_alerts=True,
            )
        )
        v_on_existing = Video(
            youtube_video_id="vid_evt_on_posted",
            channel_id=ch_on_id,
            title="Always On Existing",
            description="Existing posted video on channel ON.",
            published_at=now,
            detected_at=now,
            processing_state="shared:ready",
        )
        v_off_existing = Video(
            youtube_video_id="vid_evt_off_posted",
            channel_id=ch_off_id,
            title="Paused Existing",
            description="Existing posted video on channel OFF.",
            published_at=now,
            detected_at=now,
            processing_state="shared:ready",
        )
        db.add_all([v_on_existing, v_off_existing])
        await db.flush()
        db.add_all(
            [
                WorkspaceVideo(
                    workspace_id=ws_id,
                    video_id=v_on_existing.id,
                    channel_id=ch_on_id,
                    detected_at=now,
                    processing_state="ready",
                ),
                WorkspaceVideo(
                    workspace_id=ws_id,
                    video_id=v_off_existing.id,
                    channel_id=ch_off_id,
                    detected_at=now,
                    processing_state="ready",
                ),
            ]
        )
        await db.flush()
        db.add_all(
            [
                Comment(
                    workspace_id=ws_id,
                    video_id=v_on_existing.id,
                    tone="curious",
                    text="Posted on ON channel.",
                    relevance_score=90,
                    originality_score=85,
                    engagement_score=85,
                    naturalness_score=90,
                    rank_score=88,
                    state="posted",
                    posted_at=now - timedelta(minutes=30),
                    youtube_comment_id="yt_on_posted",
                    posting_channel_id="UC_POST_EVT",
                ),
                Comment(
                    workspace_id=ws_id,
                    video_id=v_off_existing.id,
                    tone="curious",
                    text="Posted on OFF channel.",
                    relevance_score=90,
                    originality_score=85,
                    engagement_score=85,
                    naturalness_score=90,
                    rank_score=88,
                    state="posted",
                    posted_at=now - timedelta(minutes=30),
                    youtube_comment_id="yt_off_posted",
                    posting_channel_id="UC_POST_EVT",
                ),
            ]
        )
        await db.flush()
        await enqueue_alert(db, ws_id, "drafts", v_on_existing.id)
        await enqueue_alert(db, ws_id, "drafts", v_off_existing.id)
        await db.commit()

    # Configure UC_EVT_ON => automation_enabled=True, UC_EVT_OFF => automation_enabled=False.
    assert (
        await client.put(
            f"/api/channels/{ch_on_id}",
            headers=headers,
            json={"automation_enabled": True},
        )
    ).status_code == 200
    assert (
        await client.put(
            f"/api/channels/{ch_off_id}",
            headers=headers,
            json={"automation_enabled": False},
        )
    ).status_code == 200

    # Disabling UC_EVT_OFF cancelled its pending alert while keeping UC_EVT_ON's alert.
    async with async_session_factory() as db:
        remaining_targets = (
            await db.scalars(
                select(TelegramAlert.target_id).where(TelegramAlert.workspace_id == ws_id)
            )
        ).all()
        assert remaining_targets == [v_on_existing.id]

    # Now pause global automation_enabled in Settings!
    # UC_EVT_ON must keep its pending alert because its channel override is explicitly True.
    assert (
        await client.patch(
            "/api/settings",
            headers=headers,
            json={"automation_enabled": False},
        )
    ).status_code == 200

    async with async_session_factory() as db:
        remaining_targets = (
            await db.scalars(
                select(TelegramAlert.target_id).where(TelegramAlert.workspace_id == ws_id)
            )
        ).all()
        assert remaining_targets == [v_on_existing.id]
        # Clear before testing new upload alert delivery.
        await db.execute(delete(TelegramAlert))
        await db.commit()

    # Deliver new videos on both channels while Global automation is FALSE.
    # UC_EVT_ON overrides Global FALSE -> processes, generates drafts, and delivers Telegram alert!
    # UC_EVT_OFF is FALSE -> skipped without LLM call or generation_attempts increment!
    meta_map = {
        "vid_evt_on_new": YouTubeVideoMetadata(
            youtube_video_id="vid_evt_on_new",
            youtube_channel_id="UC_EVT_ON",
            title="New On Channel Video",
            description="Production scaling writeup.",
            channel_title="Always On Channel",
            published_at=now + timedelta(seconds=5),
            view_count=100,
            privacy_status="public",
        ),
        "vid_evt_off_new": YouTubeVideoMetadata(
            youtube_video_id="vid_evt_off_new",
            youtube_channel_id="UC_EVT_OFF",
            title="New Off Channel Video",
            description="Should be skipped cleanly.",
            channel_title="Paused Channel",
            published_at=now + timedelta(seconds=6),
            view_count=100,
            privacy_status="public",
        ),
    }

    async def fake_meta(vid: str):
        return meta_map[vid]

    llm_calls: list[str] = []

    async def fake_gen(title, category, description, **kwargs):
        llm_calls.append(title)
        return _draft_payload(title)

    sent_messages: list[str] = []

    async def fake_tg(token, method, data=None):
        sent_messages.append(data["text"])
        return {"message_id": 777 + len(sent_messages)}

    polled_ids: list[str] = []

    async def fake_fetch_replies(comment_ids: list[str]):
        polled_ids.extend(comment_ids)
        return {
            cid: [
                CommentReplyInfo(
                    youtube_reply_id=f"rep_{cid}",
                    author_display_name="Viewer",
                    author_channel_id="UC_VIEWER",
                    text="Great point!",
                    published_at=now,
                )
            ]
            for cid in comment_ids
        }

    monkeypatch.setattr("app.jobs.fetch_video_metadata", fake_meta)
    monkeypatch.setattr("app.services.draft_generation.generate_initial_drafts", fake_gen)
    monkeypatch.setattr("app.services.workspace_telegram.telegram_api", fake_tg)
    monkeypatch.setattr("app.services.replies.fetch_comment_replies", fake_fetch_replies)

    async with async_session_factory() as db:
        subs = {
            s.channel_id: s.hub_secret
            for s in (await db.scalars(select(Subscription))).all()
        }

    for ch_id, ch_yt, vid_yt in (
        (ch_on_id, "UC_EVT_ON", "vid_evt_on_new"),
        (ch_off_id, "UC_EVT_OFF", "vid_evt_off_new"),
    ):
        payload = _atom_payload(ch_yt, vid_yt)
        res = await client.post(
            "/webhook",
            content=payload,
            headers={"X-Hub-Signature": _sign_body(payload, subs[ch_id])},
        )
        assert res.status_code == 202

    await process_pending_videos()
    await deliver_telegram_alerts()
    await poll_workspace_replies()
    await deliver_telegram_alerts()

    assert llm_calls == ["New On Channel Video"]
    assert polled_ids == ["yt_on_posted"]
    assert len(sent_messages) == 2
    assert any("New On Channel Video" in msg for msg in sent_messages)
    assert any("New reply on Always On Existing" in msg for msg in sent_messages)
