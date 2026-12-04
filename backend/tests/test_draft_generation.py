from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import func, select

from app.db import async_session_factory
from app.jobs import process_pending_videos
from app.models import Channel, Comment, Video
from app.services.comment_checks import (
    check_draft_text,
    compute_rank_score,
    validate_context,
)
from app.services.draft_generation import generate_drafts_for_video
from app.services.nebius import NebiusOutputError, build_untrusted_metadata_payload
from app.services.telegram import send_drafts_alert


def test_prd_score_example_yields_86() -> None:
    assert compute_rank_score(94, 74, 84, 92) == 86


def test_metadata_payload_caps_description_at_2000_chars() -> None:
    long_desc = "x" * 2500
    payload = build_untrusted_metadata_payload("  My Title ", " Gardening ", long_desc)
    assert payload["title"] == "My Title"
    assert payload["category"] == "Gardening"
    assert len(payload["description"]) == 2000
    assert set(payload.keys()) == {"title", "category", "description"}


def test_context_validation_without_audience() -> None:
    ctx = validate_context(
        {
            "topic": "Growing herbs on a shaded balcony",
            "content_style": "Practical guide",
            "key_points": ["Limited direct sunlight"],
        }
    )
    assert ctx is not None
    assert ctx.to_dict() == {
        "topic": "Growing herbs on a shaded balcony",
        "content_style": "Practical guide",
        "key_points": ["Limited direct sunlight"],
    }


def test_draft_checks_word_content_and_repetition() -> None:
    # Too short
    assert check_draft_text("Nice herbs on a balcony!", []) != []
    # URL & hashtag & generic praise
    assert (
        check_draft_text(
            "Great video check out https://example.com for more balcony herb gardening "
            "tips and tricks #gardening today.",
            [],
        )
        != []
    )
    # Valid 18-word draft
    valid = (
        "Which herbs would you start with if the balcony only gets an hour of direct "
        "sunlight in the morning?"
    )
    assert check_draft_text(valid, []) == []

    # Repeated opening phrase
    same_opening = (
        "Which herbs would you plant in terracotta pots when the balcony stays shaded "
        "all afternoon long?"
    )
    assert "repeated opening phrase" in check_draft_text(same_opening, [valid])

    # Near-duplicate >80% similarity
    near_dup = (
        "Which herbs would you start with if a balcony only gets one hour of direct "
        "sunlight in the morning?"
    )
    assert check_draft_text(near_dup, [valid]) != []

    # Repeated question
    same_q = (
        "Gardening on balconies is tricky. Which herbs would you start with if the "
        "balcony only gets an hour of direct sunlight in the morning?"
    )
    assert check_draft_text(same_q, [valid]) != []


async def _seed_eligible_video(
    youtube_video_id: str = "vid_m3_1",
    is_active: bool = True,
) -> tuple[int, int]:
    now = datetime.now(UTC)
    async with async_session_factory() as session:
        channel = Channel(
            youtube_channel_id=f"UC_{youtube_video_id}",
            resolved_name="Balcony Gardener",
            display_name="Balcony Gardener",
            category="Gardening",
            monitoring_started_at=now - timedelta(hours=1),
            is_active=is_active,
        )
        session.add(channel)
        await session.flush()
        video = Video(
            youtube_video_id=youtube_video_id,
            channel_id=channel.id,
            title="Growing Herbs on a Shaded Balcony",
            description="How to grow basil, mint, and parsley with limited morning sun.",
            channel_title="Balcony Gardener",
            published_at=now - timedelta(minutes=10),
            processing_state="eligible",
        )
        session.add(video)
        await session.commit()
        return channel.id, video.id


async def test_all_five_tones_and_idempotency(monkeypatch: pytest.MonkeyPatch) -> None:
    _, video_id = await _seed_eligible_video("vid_five_tones")

    initial_response = {
        "context": {
            "topic": "Growing herbs on a shaded balcony",
            "content_style": "Practical guide",
            "key_points": ["Limited direct sunlight"],
        },
        "comments": [
            {
                "type": "funny",
                "text": (
                    "My apartment balcony gets so little sun that even the basil started "
                    "asking for a vitamin D supplement every morning."
                ),
                "relevance": 80,
                "originality": 82,
                "engagement": 78,
                "naturalness": 84,
            },
            {
                "type": "curious",
                "text": (
                    "Which herbs would you start with if the balcony only gets an hour "
                    "of direct sunlight in the morning?"
                ),
                "relevance": 94,
                "originality": 74,
                "engagement": 84,
                "naturalness": 92,
            },
            {
                "type": "insightful",
                "text": (
                    "Focusing on shade-tolerant herbs like mint and parsley makes small "
                    "apartment spaces productive without needing expensive indoor grow lights."
                ),
                "relevance": 88,
                "originality": 80,
                "engagement": 80,
                "naturalness": 86,
            },
            {
                "type": "contrarian",
                "text": (
                    "Mint thrives in partial shade, though growing it next to basil in "
                    "one planter usually lets the mint crowd everything out."
                ),
                "relevance": 85,
                "originality": 88,
                "engagement": 83,
                "naturalness": 85,
            },
            {
                "type": "discussion",
                "text": (
                    "Has anyone tested reflective white planters on a north-facing "
                    "balcony to help parsley stay bushy through late summer?"
                ),
                "relevance": 82,
                "originality": 79,
                "engagement": 90,
                "naturalness": 88,
            },
        ],
    }

    mock_gen = AsyncMock(return_value=initial_response)
    monkeypatch.setattr("app.services.draft_generation.generate_initial_drafts", mock_gen)

    processed = await process_pending_videos()
    assert processed == 1
    assert mock_gen.await_count == 1

    async with async_session_factory() as session:
        video = (await session.execute(select(Video).where(Video.id == video_id))).scalar_one()
        assert video.processing_state == "ready"
        assert video.ready_at is not None
        assert video.context_json is not None
        assert "audience" not in video.context_json

        comments = (
            await session.execute(
                select(Comment)
                .where(Comment.video_id == video_id)
                .order_by(Comment.rank_score.desc())
            )
        ).scalars().all()
        assert len(comments) == 5
        assert {c.tone for c in comments} == {
            "funny",
            "curious",
            "insightful",
            "contrarian",
            "discussion",
        }
        assert comments[0].tone == "curious"
        assert comments[0].rank_score == 86

        # Replay/restart idempotency: running again does not call Nebius or create duplicates
        await generate_drafts_for_video(session, video_id)
        assert mock_gen.await_count == 1
        total = await session.scalar(
            select(func.count()).select_from(Comment).where(Comment.video_id == video_id)
        )
        assert total == 5


async def test_replacement_batch_fewer_valid_and_exhausted_allowance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, video_id = await _seed_eligible_video("vid_replace")

    initial_response = {
        "context": {
            "topic": "Balcony herbs",
            "content_style": "Practical guide",
            "key_points": ["Limited morning sun"],
        },
        "comments": [
            {
                "type": "curious",
                "text": (
                    "Which herbs would you start with if the balcony only gets an hour "
                    "of direct sunlight in the morning?"
                ),
                "relevance": 94,
                "originality": 74,
                "engagement": 84,
                "naturalness": 92,
            },
            {
                "type": "funny",
                "text": "Too short!",  # fails word count
                "relevance": 80,
                "originality": 80,
                "engagement": 80,
                "naturalness": 80,
            },
            {
                "type": "insightful",
                "text": (
                    "Great video thanks for sharing these awesome balcony herb gardening "
                    "tips with everyone watching today!"
                ),  # generic praise
                "relevance": 70,
                "originality": 70,
                "engagement": 70,
                "naturalness": 70,
            },
        ],
    }
    replacement_response = {
        "context": {
            "topic": "Balcony herbs",
            "content_style": "Practical guide",
            "key_points": ["Limited morning sun"],
        },
        "comments": [
            {
                "type": "funny",
                "text": (
                    "My shaded balcony produces mint fast enough to supply an entire "
                    "neighborhood tea shop without breaking a sweat."
                ),
                "relevance": 82,
                "originality": 84,
                "engagement": 80,
                "naturalness": 86,
            },
            {
                "type": "insightful",
                "text": "Still short",  # remains invalid -> keep fewer valid drafts
                "relevance": 70,
                "originality": 70,
                "engagement": 70,
                "naturalness": 70,
            },
        ],
    }

    mock_gen = AsyncMock(return_value=initial_response)
    mock_repl = AsyncMock(return_value=replacement_response)
    monkeypatch.setattr("app.services.draft_generation.generate_initial_drafts", mock_gen)
    monkeypatch.setattr("app.services.draft_generation.request_replacement_drafts", mock_repl)

    await process_pending_videos()
    assert mock_repl.await_count == 1

    async with async_session_factory() as session:
        video = (await session.execute(select(Video).where(Video.id == video_id))).scalar_one()
        assert video.processing_state == "ready"
        assert video.replacement_used is True
        comments = (
            await session.execute(select(Comment).where(Comment.video_id == video_id))
        ).scalars().all()
        assert len(comments) == 2
        assert {c.tone for c in comments} == {"curious", "funny"}


async def test_insufficient_context_malformed_and_empty_outcomes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, v_insuff = await _seed_eligible_video("vid_insuff")
    _, v_malformed = await _seed_eligible_video("vid_malformed")
    _, v_empty = await _seed_eligible_video("vid_empty")

    async def fake_gen(title: str, category: str, description: str) -> dict:
        raise AssertionError("Should be dispatched per test below")

    # 1. Insufficient context
    monkeypatch.setattr(
        "app.services.draft_generation.generate_initial_drafts",
        AsyncMock(
            return_value={
                "context": {
                    "topic": "Unclear",
                    "content_style": "Unknown",
                    "key_points": ["Minimal description"],
                },
                "comments": [],
            }
        ),
    )
    async with async_session_factory() as session:
        await generate_drafts_for_video(session, v_insuff)
        vid = (await session.execute(select(Video).where(Video.id == v_insuff))).scalar_one()
        assert vid.processing_state == "insufficient_context"
        assert vid.status_reason == "Insufficient context"

    # 2. Malformed output
    monkeypatch.setattr(
        "app.services.draft_generation.generate_initial_drafts",
        AsyncMock(side_effect=NebiusOutputError("Malformed JSON")),
    )
    async with async_session_factory() as session:
        await generate_drafts_for_video(session, v_malformed)
        vid = (await session.execute(select(Video).where(Video.id == v_malformed))).scalar_one()
        assert vid.processing_state == "failed"
        assert "Malformed" in (vid.status_reason or "")

    # 3. Empty after validation + exhausted replacement
    monkeypatch.setattr(
        "app.services.draft_generation.generate_initial_drafts",
        AsyncMock(
            return_value={
                "context": {
                    "topic": "Herbs",
                    "content_style": "Guide",
                    "key_points": ["Morning sun"],
                },
                "comments": [
                    {
                        "type": "funny",
                        "text": "Too short",
                        "relevance": 50,
                        "originality": 50,
                        "engagement": 50,
                        "naturalness": 50,
                    }
                ],
            }
        ),
    )
    mock_repl = AsyncMock(
        return_value={
            "context": {
                "topic": "Herbs",
                "content_style": "Guide",
                "key_points": ["Morning sun"],
            },
            "comments": [
                {
                    "type": "funny",
                    "text": "Still short",
                    "relevance": 50,
                    "originality": 50,
                    "engagement": 50,
                    "naturalness": 50,
                }
            ],
        }
    )
    monkeypatch.setattr("app.services.draft_generation.request_replacement_drafts", mock_repl)

    async with async_session_factory() as session:
        await generate_drafts_for_video(session, v_empty)
        vid = (await session.execute(select(Video).where(Video.id == v_empty))).scalar_one()
        assert vid.processing_state == "no_drafts"
        assert vid.status_reason is not None
        assert vid.replacement_used is True

        # Exhausted replacement allowance causes no further replacement even if retried
        vid.processing_state = "eligible"
        await session.commit()
        await generate_drafts_for_video(session, v_empty)
        assert mock_repl.await_count == 1


async def test_telegram_alert_and_webhook_approve_reject(
    client,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services.telegram import TelegramDraftItem

    sent = await send_drafts_alert(
        channel_name="Test Channel",
        video_title="Test Video",
        youtube_video_id="vid_tg_1",
        drafts=[
            TelegramDraftItem(
                comment_id=1,
                tone="curious",
                rank_score=86,
                text=(
                    "Which herbs would you start with if the balcony only gets an hour "
                    "of direct sunlight in the morning?"
                ),
            )
        ],
    )
    assert sent is False

    # Seed a ready video + comment for Telegram webhook approve/reject tests
    _, video_id = await _seed_eligible_video("vid_tg_cb")
    async with async_session_factory() as session:
        c = Comment(
            video_id=video_id,
            tone="curious",
            text=(
                "Which herbs would you start with if the balcony only gets an hour "
                "of direct sunlight in the morning?"
            ),
            relevance_score=94,
            originality_score=74,
            engagement_score=84,
            naturalness_score=92,
            rank_score=86,
            state="pending_review",
        )
        session.add(c)
        await session.commit()
        comment_id = c.id

    from app.config import Settings

    s = Settings()  # type: ignore[call-arg]
    s.telegram_webhook_secret = "tg-secret-123"
    s.telegram_chat_id = "999999"
    monkeypatch.setattr("app.routes.telegram.get_settings", lambda: s)
    monkeypatch.setattr("app.routes.telegram.answer_callback_query", AsyncMock())

    # Wrong secret rejected
    bad_secret = await client.post(
        "/telegram/webhook",
        headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"},
        json={"callback_query": {"id": "cb1", "data": f"approve:{comment_id}"}},
    )
    assert bad_secret.status_code == 403

    # Wrong chat rejected
    bad_chat = await client.post(
        "/telegram/webhook",
        headers={"X-Telegram-Bot-Api-Secret-Token": "tg-secret-123"},
        json={
            "callback_query": {
                "id": "cb1",
                "from": {"id": 111111},
                "message": {"chat": {"id": 111111}},
                "data": f"approve:{comment_id}",
            }
        },
    )
    assert bad_chat.status_code == 403

    # Valid approve without OAuth -> stays approved
    ok_approve = await client.post(
        "/telegram/webhook",
        headers={"X-Telegram-Bot-Api-Secret-Token": "tg-secret-123"},
        json={
            "callback_query": {
                "id": "cb2",
                "from": {"id": 999999},
                "message": {"chat": {"id": 999999}},
                "data": f"approve:{comment_id}",
            }
        },
    )
    assert ok_approve.status_code == 200
    async with async_session_factory() as session:
        c_db = (await session.execute(select(Comment).where(Comment.id == comment_id))).scalar_one()
        assert c_db.state == "approved"
        assert c_db.approved_at is not None

        # Now connect OAuth with publishing enabled and approve a second comment -> scheduled in 30s
        from app.models import OAuthAccount
        from app.services.oauth import encrypt_token

        session.add(
            OAuthAccount(
                posting_channel_id="UC_TG_POST",
                posting_channel_name="TG Poster",
                encrypted_access_token=encrypt_token("acc"),
                publishing_enabled=True,
            )
        )
        c2 = Comment(
            video_id=video_id,
            tone="funny",
            text=(
                "My apartment balcony gets so little sun that even the basil started "
                "asking for a vitamin D supplement every morning."
            ),
            relevance_score=80,
            originality_score=82,
            engagement_score=78,
            naturalness_score=84,
            rank_score=81,
            state="pending_review",
        )
        session.add(c2)
        await session.commit()
        c2_id = c2.id

    ok_pub = await client.post(
        "/telegram/webhook",
        headers={"X-Telegram-Bot-Api-Secret-Token": "tg-secret-123"},
        json={
            "callback_query": {
                "id": "cb3",
                "from": {"id": 999999},
                "message": {"chat": {"id": 999999}},
                "data": f"approve:{c2_id}",
            }
        },
    )
    assert ok_pub.status_code == 200
    async with async_session_factory() as session:
        c2_db = (await session.execute(select(Comment).where(Comment.id == c2_id))).scalar_one()
        assert c2_db.state == "scheduled"
        assert c2_db.due_at is not None
        delta = (c2_db.due_at - datetime.now(UTC)).total_seconds()
        assert 20 <= delta <= 35

    # Test /like command (replying to an alert) and /comment command with custom text
    rate_mock = AsyncMock()
    reply_mock = AsyncMock()
    monkeypatch.setattr("app.routes.telegram.rate_video", rate_mock)
    monkeypatch.setattr("app.routes.telegram.send_telegram_reply", reply_mock)

    like_cmd = await client.post(
        "/telegram/webhook",
        headers={"X-Telegram-Bot-Api-Secret-Token": "tg-secret-123"},
        json={
            "message": {
                "chat": {"id": 999999},
                "from": {"id": 999999},
                "text": "/like",
                "reply_to_message": {"text": "Watch: https://www.youtube.com/watch?v=vid_tg_cb"},
            }
        },
    )
    assert like_cmd.status_code == 200
    assert rate_mock.await_count == 1

    # Seed another video for custom comment command
    _, v_custom_id = await _seed_eligible_video("dQw4w9WgXcQ")
    comment_cmd = await client.post(
        "/telegram/webhook",
        headers={"X-Telegram-Bot-Api-Secret-Token": "tg-secret-123"},
        json={
            "message": {
                "chat": {"id": 999999},
                "from": {"id": 999999},
                "text": "/comment dQw4w9WgXcQ Really helpful breakdown!",
            }
        },
    )
    assert comment_cmd.status_code == 200
    async with async_session_factory() as session:
        custom_c = (
            await session.execute(
                select(Comment).where(Comment.video_id == v_custom_id, Comment.tone == "custom")
            )
        ).scalar_one()
        assert custom_c.text == "Really helpful breakdown!"
        assert custom_c.state == "scheduled"
