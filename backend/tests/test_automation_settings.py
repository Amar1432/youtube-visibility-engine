from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.db import async_session_factory
from app.models import AppSettings, Channel, Comment, OAuthAccount, Video
from app.services import draft_generation
from app.services import youtube as youtube_service
from app.services.oauth import encrypt_token
from app.services.publishing import dispatch_due_comments
from app.setup_admin import ensure_admin_user


@pytest.mark.asyncio
async def test_automation_settings_defaults_and_update(client: AsyncClient) -> None:
    async with async_session_factory() as session:
        await ensure_admin_user(session, "admin", "StrongPass123!")

    login = await client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "StrongPass123!"},
    )
    assert login.status_code == 200
    csrf = login.json()["csrf_token"]

    res = await client.get("/api/settings")
    assert res.status_code == 200
    data = res.json()
    assert data["auto_reply_enabled"] is False
    assert data["auto_like_enabled"] is False
    assert data["reply_check_interval_seconds"] == 300
    assert data["publish_delay_seconds"] == 60

    enabled = await client.patch(
        "/api/settings",
        headers={"X-CSRF-Token": csrf},
        json={"auto_reply_enabled": True, "auto_like_enabled": True},
    )
    assert enabled.status_code == 200
    assert enabled.json()["auto_reply_enabled"] is True
    assert enabled.json()["auto_like_enabled"] is True
    assert (await client.get("/api/settings")).json()["auto_reply_enabled"] is True

    upd = await client.patch(
        "/api/settings",
        headers={"X-CSRF-Token": csrf},
        json={
            "reply_check_interval_seconds": 900,
            "publish_delay_seconds": 45,
            "auto_reply_enabled": False,
            "auto_like_enabled": False,
        },
    )
    assert upd.status_code == 200
    updated = upd.json()
    assert updated["reply_check_interval_seconds"] == 900
    assert updated["publish_delay_seconds"] == 45
    assert updated["auto_reply_enabled"] is False
    assert updated["auto_like_enabled"] is False


@pytest.mark.asyncio
async def test_generation_runs_auto_like_and_auto_comment_only_when_publishing_enabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime.now(UTC)
    async with async_session_factory() as session:
        session.add(
            AppSettings(
                reply_check_interval_seconds=300,
                publish_delay_seconds=45,
                auto_reply_enabled=True,
                auto_like_enabled=True,
            )
        )
        session.add(
            OAuthAccount(
                posting_channel_id="UC_OUR_AUTO",
                posting_channel_name="Our Auto Channel",
                encrypted_access_token=encrypt_token("tok"),
                encrypted_refresh_token=encrypt_token("ref"),
                token_expires_at=now.replace(year=now.year + 1),
                publishing_enabled=False,
            )
        )
        ch = Channel(
            youtube_channel_id="UC_AUTO_SRC",
            resolved_name="Source Channel",
            display_name="Source Channel",
        )
        session.add(ch)
        await session.flush()

        v_off = Video(
            channel_id=ch.id,
            youtube_video_id="vid_auto_off",
            title="Kubernetes Autoscaling Deep Dive",
            description="Detailed walkthrough of HPA and KEDA.",
            processing_state="eligible",
            detected_at=now,
        )
        v_on = Video(
            channel_id=ch.id,
            youtube_video_id="vid_auto_on",
            title="Kubernetes Pod Disruption Budgets Explained",
            description="Production guide to PDBs and graceful drains.",
            processing_state="eligible",
            detected_at=now,
        )
        session.add_all([v_off, v_on])
        await session.commit()
        v_off_id = v_off.id
        v_on_id = v_on.id

    draft_calls = 0

    async def fake_generate_initial(*_args, **_kwargs):
        nonlocal draft_calls
        draft_calls += 1
        if draft_calls == 1:
            return {
                "context": {
                    "topic": "Kubernetes autoscaling",
                    "content_style": "Technical tutorial",
                    "key_points": ["HPA", "KEDA"],
                },
                "comments": [
                    {
                        "type": "insightful",
                        "text": (
                            "Pairing HPA for baseline CPU targets with KEDA for queue depth "
                            "keeps cluster scaling predictable under burst traffic."
                        ),
                        "relevance": 82,
                        "originality": 95,
                        "engagement": 95,
                        "naturalness": 95,
                    },
                    {
                        "type": "curious",
                        "text": (
                            "Have you tested how KEDA cooldown periods interact with HPA "
                            "stabilization windows during sudden traffic spikes?"
                        ),
                        "relevance": 97,
                        "originality": 80,
                        "engagement": 80,
                        "naturalness": 85,
                    },
                ],
            }
        return {
            "context": {
                "topic": "Pod Disruption Budgets",
                "content_style": "Infrastructure deep dive",
                "key_points": ["PDBs", "Graceful node drains"],
            },
            "comments": [
                {
                    "type": "insightful",
                    "text": (
                        "Setting minAvailable carefully prevents rolling maintenance from "
                        "evicting quorum replicas while stateful workloads remain healthy."
                    ),
                    "relevance": 90,
                    "originality": 95,
                    "engagement": 92,
                    "naturalness": 94,
                },
                {
                    "type": "curious",
                    "text": (
                        "Did voluntary eviction budgets stall upgrades when pods got "
                        "stuck in terminating state across multiple zones?"
                    ),
                    "relevance": 96,
                    "originality": 82,
                    "engagement": 81,
                    "naturalness": 84,
                },
            ],
        }

    monkeypatch.setattr(draft_generation, "generate_initial_drafts", fake_generate_initial)
    alert = AsyncMock(return_value=True)
    rate = AsyncMock()
    post = AsyncMock(return_value="yt_auto_posted_1")
    monkeypatch.setattr(
        draft_generation,
        "request_replacement_drafts",
        AsyncMock(return_value={"comments": []}),
    )
    monkeypatch.setattr(draft_generation, "send_drafts_alert", alert)
    monkeypatch.setattr(draft_generation, "rate_video", rate)
    monkeypatch.setattr("app.services.publishing.post_top_level_comment", post)

    # With publishing disabled, opt-in flags must NOT rate or schedule.
    async with async_session_factory() as session:
        await draft_generation.generate_drafts_for_video(session, v_off_id)
        assert await dispatch_due_comments(session) == 0
    alert.assert_awaited_once()
    rate.assert_not_awaited()
    post.assert_not_awaited()

    async with async_session_factory() as session:
        off_comments = (
            await session.execute(
                select(Comment).where(Comment.video_id == v_off_id).order_by(Comment.id.asc())
            )
        ).scalars().all()
        assert len(off_comments) == 2
        assert all(c.state == "pending_review" and c.due_at is None for c in off_comments)

    # Turn publishing ON -> generation likes video and schedules the top-ranked draft.
    async with async_session_factory.begin() as session:
        account = await session.scalar(select(OAuthAccount))
        account.publishing_enabled = True

    before = datetime.now(UTC)
    async with async_session_factory() as session:
        await draft_generation.generate_drafts_for_video(session, v_on_id)

    rate.assert_awaited_once_with("tok", "vid_auto_on", rating="like")
    assert alert.await_count == 1  # No extra draft review alert once auto-scheduled

    async with async_session_factory() as session:
        on_comments = (
            await session.execute(
                select(Comment)
                .where(Comment.video_id == v_on_id)
                .order_by(Comment.rank_score.desc())
            )
        ).scalars().all()
        assert len(on_comments) == 2
        best, other = on_comments
        assert best.state == "scheduled"
        assert best.confirmed_text == best.text
        assert best.posting_channel_id == "UC_OUR_AUTO"
        assert before + timedelta(seconds=40) <= best.due_at <= datetime.now(UTC) + timedelta(
            seconds=60
        )
        assert other.state == "superseded"

    # Dispatch when due posts the auto-scheduled comment to YouTube.
    async with async_session_factory.begin() as session:
        best_row = await session.get(Comment, best.id)
        best_row.due_at = now - timedelta(seconds=5)
    async with async_session_factory() as session:
        assert await dispatch_due_comments(session) == 1
    post.assert_awaited_once()


@pytest.mark.asyncio
async def test_rate_video_calls_youtube_endpoint() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(204)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as mock_client:
        await youtube_service.rate_video(
            "tok-rate", "vid_rate_1", rating="like", client=mock_client
        )
    assert calls == ["https://www.googleapis.com/youtube/v3/videos/rate?id=vid_rate_1&rating=like"]


@pytest.mark.asyncio
async def test_language_prompt_and_polling_toggle(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services import replies as replies_service
    from app.services.comment_checks import check_draft_text, normalize_text
    from app.services.nebius import DEFAULT_SYSTEM_PROMPT, build_system_prompt

    async with async_session_factory() as session:
        await ensure_admin_user(session, "admin", "StrongPass123!")

    login = await client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "StrongPass123!"},
    )
    assert login.status_code == 200
    csrf = login.json()["csrf_token"]

    res = await client.get("/api/settings")
    assert res.status_code == 200
    data = res.json()
    assert data["reply_polling_enabled"] is True
    assert data["comment_language"] == "english"
    assert data["suggested_comment_count"] == 5
    assert data["custom_generation_prompt"] is None
    assert data["default_generation_prompt"] == DEFAULT_SYSTEM_PROMPT

    for bad_count in (0, 6):
        invalid = await client.patch(
            "/api/settings",
            headers={"X-CSRF-Token": csrf},
            json={"suggested_comment_count": bad_count},
        )
        assert invalid.status_code == 422

    upd = await client.patch(
        "/api/settings",
        headers={"X-CSRF-Token": csrf},
        json={
            "reply_polling_enabled": False,
            "comment_language": "hinglish",
            "suggested_comment_count": 2,
            "custom_generation_prompt": "Custom prompt for Indian tech viewers.",
        },
    )
    assert upd.status_code == 200
    updated = upd.json()
    assert updated["reply_polling_enabled"] is False
    assert updated["comment_language"] == "hinglish"
    assert updated["suggested_comment_count"] == 2
    assert updated["custom_generation_prompt"] == "Custom prompt for Indian tech viewers."

    # Build prompt includes custom prompt + Hinglish instruction + count limit
    built = build_system_prompt(
        comment_language=updated["comment_language"],
        custom_prompt=updated["custom_generation_prompt"],
        max_suggestions=updated["suggested_comment_count"],
    )
    assert "Custom prompt for Indian tech viewers." in built
    assert "Hinglish" in built
    assert "at most 2 comments" in built

    # Clear custom prompt back to None
    reset_res = await client.patch(
        "/api/settings",
        headers={"X-CSRF-Token": csrf},
        json={"custom_generation_prompt": ""},
    )
    assert reset_res.status_code == 200
    assert reset_res.json()["custom_generation_prompt"] is None

    # Hindi Devanagari normalization & checks work without stripping Devanagari to empty
    hindi_text = (
        "यह आर्किटेक्चर वास्तव में बहुत उपयोगी है क्या आपने इसे उच्च ट्रैफ़िक पर "
        "भी टेस्ट किया है और लेटेंसी कैसी रही"
    )
    assert normalize_text(hindi_text) != ""
    assert check_draft_text(hindi_text, existing_texts=[]) == []

    # Disabled polling skips scheduled sync_comment_replies()
    mock_fetch = AsyncMock()
    monkeypatch.setattr(replies_service, "fetch_comment_replies", mock_fetch)
    skipped = await replies_service.sync_comment_replies()
    assert skipped == {"checked_comments": 0, "new_replies": 0}
    assert mock_fetch.await_count == 0


@pytest.mark.asyncio
async def test_suggested_comment_count_caps_saved_drafts(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime.now(UTC)
    async with async_session_factory() as session:
        await ensure_admin_user(session, "admin", "StrongPass123!")
    login = await client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "StrongPass123!"},
    )
    assert login.status_code == 200
    csrf = login.json()["csrf_token"]
    assert (
        await client.patch(
            "/api/settings",
            headers={"X-CSRF-Token": csrf},
            json={"suggested_comment_count": 2},
        )
    ).status_code == 200

    async with async_session_factory() as session:
        ch = Channel(
            youtube_channel_id="UC_CAP_DRAFTS",
            resolved_name="Cap Channel",
            display_name="Cap Channel",
        )
        session.add(ch)
        await session.flush()
        video = Video(
            channel_id=ch.id,
            youtube_video_id="vid_cap_drafts_1",
            title="Database Indexing Patterns",
            description="Walkthrough of B-tree, GIN, and partial indexes.",
            processing_state="eligible",
            detected_at=now,
        )
        session.add(video)
        await session.commit()
        video_id = video.id

    mock_gen = AsyncMock(
        return_value={
            "context": {
                "topic": "Database indexing",
                "content_style": "Tutorial",
                "key_points": ["B-tree", "GIN", "Partial indexes"],
            },
            "comments": [
                {
                    "type": "insightful",
                    "text": (
                        "Partial indexes shrink index size dramatically when queries always "
                        "filter on a narrow active subset of rows."
                    ),
                    "relevance": 96,
                    "originality": 92,
                    "engagement": 90,
                    "naturalness": 94,
                },
                {
                    "type": "curious",
                    "text": (
                        "Did write amplification from the GIN index stay manageable when "
                        "your concurrent insert traffic spiked in benchmarks?"
                    ),
                    "relevance": 90,
                    "originality": 88,
                    "engagement": 92,
                    "naturalness": 90,
                },
                {
                    "type": "discussion",
                    "text": (
                        "Composite indexes often drift in query plans once bulk data loads "
                        "shift table selectivity in production workloads."
                    ),
                    "relevance": 82,
                    "originality": 80,
                    "engagement": 84,
                    "naturalness": 86,
                },
            ],
        }
    )
    mock_repl = AsyncMock()
    monkeypatch.setattr(draft_generation, "generate_initial_drafts", mock_gen)
    monkeypatch.setattr(draft_generation, "request_replacement_drafts", mock_repl)
    monkeypatch.setattr(draft_generation, "send_drafts_alert", AsyncMock(return_value=True))

    async with async_session_factory() as session:
        await draft_generation.generate_drafts_for_video(session, video_id)

    assert mock_gen.await_args.kwargs["max_suggestions"] == 2
    mock_repl.assert_not_awaited()

    async with async_session_factory() as session:
        saved = (
            await session.scalars(
                select(Comment)
                .where(Comment.video_id == video_id)
                .order_by(Comment.rank_score.desc())
            )
        ).all()
        assert len(saved) == 2
        assert [c.tone for c in saved] == ["insightful", "curious"]
