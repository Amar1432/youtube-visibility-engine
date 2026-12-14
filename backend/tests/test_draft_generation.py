from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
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
from app.services.nebius import (
    DEFAULT_SYSTEM_PROMPT,
    NebiusError,
    NebiusOutputError,
    NebiusTransientError,
    _post_chat_completion,
    build_untrusted_metadata_payload,
    clean_video_description,
    generate_initial_drafts,
    has_sufficient_metadata,
)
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


async def test_legacy_telegram_alerts_and_old_actions_redirect_to_web(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.config import get_settings
    from app.models import OAuthAccount
    from app.services.oauth import encrypt_token
    from app.services.publishing import dispatch_due_comments
    from app.services.telegram import TelegramDraftItem

    config = get_settings()
    monkeypatch.setattr(config, "telegram_webhook_secret", "synthetic-webhook-secret")
    monkeypatch.setattr(config, "telegram_chat_id", "999999")
    monkeypatch.setattr(config, "public_base_url", "https://app.example.test")

    outbound_alert = AsyncMock(return_value=True)
    monkeypatch.setattr("app.services.telegram._send_message_to_chats", outbound_alert)
    text = (
        "Which herbs would you start with if the balcony only gets an hour "
        "of direct sunlight in the morning?"
    )
    assert await send_drafts_alert(
        channel_name="Test Channel",
        video_title="Test Video",
        youtube_video_id="vid_tg_1",
        drafts=[TelegramDraftItem(tone="curious", rank_score=86, text=text)],
    )
    assert outbound_alert.await_args.kwargs["reply_markup"] == {
        "inline_keyboard": [
            [{"text": "Open review queue", "url": "https://app.example.test/queue?video=vid_tg_1"}]
        ]
    }

    _, video_id = await _seed_eligible_video("dQw4w9WgXcQ")
    async with async_session_factory.begin() as session:
        comment = Comment(
            video_id=video_id,
            tone="curious",
            text=text,
            relevance_score=94,
            originality_score=74,
            engagement_score=84,
            naturalness_score=92,
            rank_score=86,
            state="pending_review",
        )
        session.add_all(
            [
                comment,
                OAuthAccount(
                    posting_channel_id="UC_TG_POST",
                    posting_channel_name="TG Poster",
                    encrypted_access_token=encrypt_token("synthetic-access"),
                    publishing_enabled=True,
                ),
            ]
        )
        await session.flush()
        comment_id = comment.id

    answer = AsyncMock()
    reply = AsyncMock()
    post = AsyncMock()
    monkeypatch.setattr("app.routes.telegram.answer_callback_query", answer)
    monkeypatch.setattr("app.routes.telegram.send_telegram_reply", reply)
    monkeypatch.setattr("app.services.publishing.post_top_level_comment", post)

    url = "/telegram/webhook"
    header = "X-Telegram-Bot-Api-Secret-Token"
    headers = {header: "synthetic-webhook-secret"}
    bad_update = {"message": {"chat": {"id": 7}, "from": {"id": 999999}, "text": "/comment"}}
    assert (await client.post(url, headers={header: "wrong"}, json=bad_update)).status_code == 403
    assert (await client.post(url, headers=headers, json=bad_update)).status_code == 403

    chat = {"id": 999999}
    for data in (f"approve:{comment_id}", f"reject:{comment_id}", "like:dQw4w9WgXcQ"):
        callback = {"id": "old-button", "message": {"chat": chat}, "data": data}
        for _ in range(2):
            result = await client.post(url, headers=headers, json={"callback_query": callback})
            assert result.status_code == 200 and result.json()["status"] == "ok"
    assert answer.await_count == 6
    assert reply.await_count == 4
    assert all(call.args[1].endswith("/queue") for call in reply.await_args_list)

    for command in ("/comment@OldBot dQw4w9WgXcQ custom text", "/like dQw4w9WgXcQ"):
        message = {"chat": chat, "text": command}
        result = await client.post(url, headers=headers, json={"message": message})
        assert result.status_code == 200 and result.json()["status"] == "ok"
    assert reply.await_args_list[-2].args[1].endswith("/queue")

    async with async_session_factory() as session:
        assert await dispatch_due_comments(session) == 0
        [stored] = (await session.scalars(select(Comment))).all()
        assert stored.id == comment_id
        assert stored.state == "pending_review" and stored.approved_at is None
        assert stored.due_at is None
    post.assert_not_awaited()


def test_description_cleaning_and_metadata_sufficiency() -> None:
    noisy = (
        "00:00 Intro\n"
        "Learn how PostgreSQL advisory locks prevent race conditions in FastAPI.\n"
        "Subscribe\n"
        "Join our Discord: https://discord.gg/example\n"
        "Check out https://example.com/sponsor #postgresql #fastapi #backend\n"
    )
    cleaned = clean_video_description(noisy)
    assert "PostgreSQL advisory locks prevent race conditions in FastAPI." in cleaned
    assert "https://" not in cleaned
    assert "#postgresql" not in cleaned
    assert "00:00" not in cleaned
    assert "Subscribe" not in cleaned

    assert has_sufficient_metadata("Clip", "#shorts https://example.com") is False
    assert has_sufficient_metadata("PostgreSQL Locks Deep Dive", cleaned) is True


async def test_prefix_cache_message_order_preflight_skip_and_replacement_threshold(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured_messages: list[list[dict[str, str]]] = []

    async def fake_post(messages, client=None):
        captured_messages.append(messages)
        return {
            "context": {"topic": "t", "content_style": "s", "key_points": ["k"]},
            "comments": [],
        }

    monkeypatch.setattr("app.services.nebius._post_chat_completion", fake_post)
    await generate_initial_drafts("Title", "Tech", "Description", comment_language="english")
    await generate_initial_drafts(
        "Title", "Tech", "Description", comment_language="hinglish", max_suggestions=3
    )
    assert len(captured_messages) == 2
    assert captured_messages[0][0]["content"] == DEFAULT_SYSTEM_PROMPT
    assert captured_messages[1][0]["content"] == DEFAULT_SYSTEM_PROMPT
    assert "Hinglish" in captured_messages[1][1]["content"]
    assert "at most 3 comments" in captured_messages[1][1]["content"]

    # Minimal upload skips Nebius entirely via pre-flight metadata check
    now = datetime.now(UTC)
    async with async_session_factory() as session:
        ch = Channel(
            youtube_channel_id="UC_minimal",
            resolved_name="Shorts",
            display_name="Shorts",
            category="",
            monitoring_started_at=now - timedelta(hours=1),
            is_active=True,
        )
        session.add(ch)
        await session.flush()
        minimal_video = Video(
            youtube_video_id="vid_minimal_preflight",
            channel_id=ch.id,
            title="Hi",
            description="#shorts https://example.com",
            published_at=now - timedelta(minutes=5),
            processing_state="eligible",
        )
        session.add(minimal_video)
        await session.commit()
        minimal_id = minimal_video.id

    mock_gen_skip = AsyncMock()
    monkeypatch.setattr("app.services.draft_generation.generate_initial_drafts", mock_gen_skip)
    async with async_session_factory() as session:
        await generate_drafts_for_video(session, minimal_id)
        row = (await session.execute(select(Video).where(Video.id == minimal_id))).scalar_one()
        assert row.processing_state == "insufficient_context"
    mock_gen_skip.assert_not_awaited()

    # 3 valid drafts out of 5 skips second replacement LLM call
    _, three_valid_id = await _seed_eligible_video("vid_three_valid")
    three_valid_response = {
        "context": {
            "topic": "Growing herbs on a shaded balcony",
            "content_style": "Practical guide",
            "key_points": ["Limited direct sunlight"],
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
            {
                "type": "funny",
                "text": "Too short",
                "relevance": 80,
                "originality": 80,
                "engagement": 80,
                "naturalness": 80,
            },
        ],
    }
    mock_repl_skip = AsyncMock()
    monkeypatch.setattr(
        "app.services.draft_generation.generate_initial_drafts",
        AsyncMock(return_value=three_valid_response),
    )
    monkeypatch.setattr(
        "app.services.draft_generation.request_replacement_drafts", mock_repl_skip
    )
    async with async_session_factory() as session:
        await generate_drafts_for_video(session, three_valid_id)
        row = (
            await session.execute(select(Video).where(Video.id == three_valid_id))
        ).scalar_one()
        assert row.processing_state == "ready"
        assert row.replacement_used is False
    mock_repl_skip.assert_not_awaited()


@pytest.mark.asyncio
async def test_gemini_primary_and_nebius_fallback_on_quota_exhaustion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, str]] = []
    fake_settings = SimpleNamespace(
        gemini_api_key="test-gemini-key",
        gemini_base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        gemini_model="gemini-3.1-flash-lite",
        nebius_api_key="test-nebius-key",
        nebius_base_url="https://api.tokenfactory.nebius.com/v1",
        nebius_model="deepseek-ai/DeepSeek-V4.1-Flash-1017",
    )
    monkeypatch.setattr("app.services.nebius.get_settings", lambda: fake_settings)

    def _ok_body(source: str) -> dict:
        return {
            "choices": [{"message": {"content": f'{{"source": "{source}", "comments": []}}'}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        }

    # 1. Gemini succeeds -> only Gemini is called, Nebius is not touched.
    gemini_payloads: list[dict] = []

    async def handler_gemini_ok(request: httpx.Request) -> httpx.Response:
        calls.append((str(request.url), request.headers.get("authorization", "")))
        import json as _json

        gemini_payloads.append(_json.loads(request.content))
        return httpx.Response(200, json=_ok_body("gemini"))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_gemini_ok)) as hc:
        out = await _post_chat_completion([{"role": "user", "content": "hi"}], client=hc)
    assert out["source"] == "gemini"
    assert len(calls) == 1
    assert calls[0][0].startswith("https://generativelanguage.googleapis.com/v1beta/openai/")
    assert calls[0][1] == "Bearer test-gemini-key"
    assert gemini_payloads[0]["reasoning_effort"] == "low"

    # 2. Gemini returns 429 RESOURCE_EXHAUSTED -> automatically falls back to Nebius.
    calls.clear()

    async def handler_gemini_429(request: httpx.Request) -> httpx.Response:
        calls.append((str(request.url), request.headers.get("authorization", "")))
        if "generativelanguage.googleapis.com" in str(request.url):
            return httpx.Response(
                429,
                json={"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "Quota"}},
            )
        return httpx.Response(200, json=_ok_body("nebius"))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_gemini_429)) as hc:
        out = await _post_chat_completion([{"role": "user", "content": "hi"}], client=hc)
    assert out["source"] == "nebius"
    assert len(calls) == 2
    assert "generativelanguage.googleapis.com" in calls[0][0]
    assert "tokenfactory.nebius.com" in calls[1][0]
    assert calls[1][1] == "Bearer test-nebius-key"

    # 3. Gemini 403 quota error also falls back, whereas 500 does NOT silently use Nebius.
    calls.clear()

    async def handler_gemini_500(request: httpx.Request) -> httpx.Response:
        calls.append((str(request.url), request.headers.get("authorization", "")))
        return httpx.Response(500, text="upstream glitch")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_gemini_500)) as hc:
        with pytest.raises(NebiusTransientError):
            await _post_chat_completion([{"role": "user", "content": "hi"}], client=hc)
    assert len(calls) == 1

    # 4. Gemini 401 bad key raises NebiusError without falling back to Nebius.
    calls.clear()

    async def handler_gemini_401(request: httpx.Request) -> httpx.Response:
        calls.append((str(request.url), request.headers.get("authorization", "")))
        return httpx.Response(401, text="invalid api key")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_gemini_401)) as hc:
        with pytest.raises(NebiusError):
            await _post_chat_completion([{"role": "user", "content": "hi"}], client=hc)
    assert len(calls) == 1

    # 5. Gemini exhausted with no Nebius key raises NebiusTransientError so worker retries.
    fake_settings.nebius_api_key = ""
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_gemini_429)) as hc:
        with pytest.raises(NebiusTransientError):
            await _post_chat_completion([{"role": "user", "content": "hi"}], client=hc)
