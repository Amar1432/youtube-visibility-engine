from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.db import async_session_factory
from app.jobs import process_pending_videos
from app.main import app
from app.models import Comment, Video
from app.services.websub import build_topic_url
from app.services.youtube import YouTubeChannelInfo, YouTubeVideoMetadata
from tests.test_channels_websub_videos import _atom_payload, _sign_body
from tests.test_shared_websub import setup_workspaces, verify
from tests.test_workspace_api import sign_in


@pytest.mark.asyncio
async def test_custom_tones_crud_validation_and_workspace_isolation(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await setup_workspaces()
    monkeypatch.setattr(
        "app.routes.channels.fetch_channel_info",
        AsyncMock(return_value=YouTubeChannelInfo("UC_TONE_CRUD", "Tone Channel")),
    )
    monkeypatch.setattr("app.services.subscriptions.request_hub_subscription", AsyncMock())

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as other:
        h1 = await sign_in(client, username="legacy")
        h2 = await sign_in(other, email="new@example.test")

        # Global settings custom tones
        s_upd = await client.patch(
            "/api/settings",
            headers=h1,
            json={
                "custom_tones": [
                    {"name": "Analytical", "description": "Sharp metric breakdown"},
                    {"name": "supportive", "description": "Encouraging creator note"},
                ]
            },
        )
        assert s_upd.status_code == 200
        assert s_upd.json()["custom_tones"] == [
            {"name": "analytical", "description": "Sharp metric breakdown"},
            {"name": "supportive", "description": "Encouraging creator note"},
        ]
        assert len(s_upd.json()["default_tones"]) == 5

        # Invalid global prompt is blocked with 422
        bad_global_prompt = await client.patch(
            "/api/settings",
            headers=h1,
            json={"custom_generation_prompt": "Return only markdown"},
        )
        assert bad_global_prompt.status_code == 422

        c1 = await client.post(
            "/api/channels",
            headers=h1,
            json={"youtube_channel_id": "UC_TONE_CRUD", "category": "Tech"},
        )
        c2 = await other.post(
            "/api/channels",
            headers=h2,
            json={"youtube_channel_id": "UC_TONE_CRUD", "category": "Tech"},
        )
        assert c1.status_code == 201 and c2.status_code == 201
        ch_id = c1.json()["id"]
        assert c1.json()["custom_tones"] is None

        # Duplicate tone name rejected
        dup_resp = await client.put(
            f"/api/channels/{ch_id}",
            headers=h1,
            json={
                "custom_tones": [
                    {"name": "hype", "description": "one"},
                    {"name": "Hype", "description": "two"},
                ]
            },
        )
        assert dup_resp.status_code == 422

        # Save channel-specific custom tones
        upd = await client.put(
            f"/api/channels/{ch_id}",
            headers=h1,
            json={
                "custom_tones": [
                    {"name": "Founder-Voice", "description": "Pragmatic builder perspective"},
                    {"name": "Skeptical", "description": "Respectful technical edge-case check"},
                ]
            },
        )
        assert upd.status_code == 200
        assert upd.json()["custom_tones"] == [
            {"name": "founder-voice", "description": "Pragmatic builder perspective"},
            {"name": "skeptical", "description": "Respectful technical edge-case check"},
        ]

        # Other workspace remains isolated
        ws2_ch = next(
            row for row in (await other.get("/api/channels")).json() if row["id"] == ch_id
        )
        assert ws2_ch["custom_tones"] is None

        # Reset channel tones to inherit global
        reset = await client.put(
            f"/api/channels/{ch_id}",
            headers=h1,
            json={"custom_tones": None},
        )
        assert reset.status_code == 200
        assert reset.json()["custom_tones"] is None


@pytest.mark.asyncio
async def test_custom_tones_generation_preview_and_regeneration(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await setup_workspaces()
    monkeypatch.setattr(
        "app.routes.channels.fetch_channel_info",
        AsyncMock(return_value=YouTubeChannelInfo("UC_CUSTOM_TONE_GEN", "Custom Tone Channel")),
    )
    monkeypatch.setattr("app.services.subscriptions.request_hub_subscription", AsyncMock())
    headers = await sign_in(client, username="legacy")

    created = await client.post(
        "/api/channels",
        headers=headers,
        json={
            "youtube_channel_id": "UC_CUSTOM_TONE_GEN",
            "category": "Systems",
            "custom_generation_prompt": (
                "Write sharp engineering comments.\n"
                'Return JSON with "context" and "comments".'
            ),
            "custom_tones": [
                {"name": "analytical", "description": "Break down latency or memory tradeoffs"},
                {"name": "builder", "description": "Practical implementation question"},
            ],
        },
    )
    assert created.status_code == 201
    ch_id = created.json()["id"]

    # 1. Test prompt preview with unsaved custom tones in payload
    video_meta = YouTubeVideoMetadata(
        youtube_video_id="vid_tone_01",
        youtube_channel_id="UC_CUSTOM_TONE_GEN",
        channel_title="Custom Tone Channel",
        title="Postgres partitioning benchmarks under load",
        description="Comparing range and hash partitioning across 100M rows.",
        published_at=datetime.now(UTC) - timedelta(minutes=2),
        view_count=120,
        privacy_status="public",
    )
    monkeypatch.setattr(
        "app.routes.channels.fetch_video_metadata", AsyncMock(return_value=video_meta)
    )
    preview_gen = AsyncMock(
        return_value={
            "context": {
                "topic": "Postgres partitioning benchmarks",
                "content_style": "Benchmark deep dive",
                "key_points": ["Range vs hash partitioning"],
            },
            "comments": [
                {
                    "type": "deep-dive",
                    "text": (
                        "Splitting 100M rows by hash helps write balance, though range "
                        "partitioning makes old partition pruning way cleaner later."
                    ),
                    "relevance": 92,
                    "originality": 86,
                    "engagement": 84,
                    "naturalness": 90,
                }
            ],
        }
    )
    monkeypatch.setattr("app.routes.channels.generate_initial_drafts", preview_gen)

    preview_res = await client.post(
        f"/api/channels/{ch_id}/test-prompt",
        headers=headers,
        json={
            "video_url": "https://www.youtube.com/watch?v=vid_tone_01",
            "custom_generation_prompt": "Write sharp engineering comments.",
            "custom_tones": [{"name": "deep-dive", "description": "Technical tradeoff"}],
        },
    )
    assert preview_res.status_code == 200
    preview_data = preview_res.json()
    assert preview_data["issues"] == []
    assert [c["tone"] for c in preview_data["comments"]] == ["deep-dive"]
    assert preview_gen.await_args.kwargs["custom_tones"] == [
        {"name": "deep-dive", "description": "Technical tradeoff"}
    ]

    # 2. Full video pipeline using saved channel custom tones (analytical, builder)
    ver = await verify(
        client, "subscribe", lease=86400, topic=build_topic_url("UC_CUSTOM_TONE_GEN")
    )
    assert ver.status_code == 200
    body = _atom_payload("UC_CUSTOM_TONE_GEN", "vid_tone_02", video_meta.title)
    async with async_session_factory() as db:
        from app.models import Subscription

        sub = await db.scalar(select(Subscription).where(Subscription.channel_id == ch_id))
        assert sub is not None
        secret = sub.hub_secret
    hook_res = await client.post(
        "/webhook",
        content=body,
        headers={"X-Hub-Signature": _sign_body(body, secret)},
    )
    assert hook_res.status_code == 202

    monkeypatch.setattr(
        "app.jobs.fetch_video_metadata",
        AsyncMock(
            return_value=YouTubeVideoMetadata(
                youtube_video_id="vid_tone_02",
                youtube_channel_id="UC_CUSTOM_TONE_GEN",
                channel_title="Custom Tone Channel",
                title="Postgres partitioning benchmarks under load",
                description="Comparing range and hash partitioning across 100M rows.",
                published_at=datetime.now(UTC) + timedelta(seconds=5),
                view_count=10,
                privacy_status="public",
            )
        ),
    )
    pipeline_gen = AsyncMock(
        return_value={
            "context": {
                "topic": "Postgres partitioning",
                "content_style": "Benchmark",
                "key_points": ["100M rows"],
            },
            "comments": [
                {
                    "type": "analytical",
                    "text": (
                        "Range partitioning keeps retention drops instantaneous, whereas hash "
                        "partitions spread hot inserts evenly when keys arrive monotonically."
                    ),
                    "relevance": 91,
                    "originality": 85,
                    "engagement": 84,
                    "naturalness": 90,
                },
                {
                    "type": "builder",
                    "text": (
                        "Did cross-partition index scans noticeably hurt p99 latency once "
                        "you moved past thirty two partitions in testing?"
                    ),
                    "relevance": 89,
                    "originality": 84,
                    "engagement": 88,
                    "naturalness": 91,
                },
            ],
        }
    )
    monkeypatch.setattr("app.services.draft_generation.generate_initial_drafts", pipeline_gen)

    await process_pending_videos()

    async with async_session_factory() as db:
        vid = await db.scalar(select(Video).where(Video.youtube_video_id == "vid_tone_02"))
        assert vid is not None
        saved = (
            await db.execute(select(Comment).where(Comment.video_id == vid.id))
        ).scalars().all()
        assert {c.tone for c in saved} == {"analytical", "builder"}
        analytical_comment_id = next(c.id for c in saved if c.tone == "analytical")

    # 3. Regenerate a custom-tone comment cleanly
    regen_mock = AsyncMock(
        return_value={
            "context": {
                "topic": "Postgres partitioning",
                "content_style": "Benchmark",
                "key_points": ["100M rows"],
            },
            "comments": [
                {
                    "type": "analytical",
                    "text": (
                        "Partition pruning helps selective queries a lot, though planning "
                        "overhead can still creep up with many subpartitions."
                    ),
                    "relevance": 93,
                    "originality": 87,
                    "engagement": 85,
                    "naturalness": 92,
                }
            ],
        }
    )
    monkeypatch.setattr("app.routes.comments.request_replacement_drafts", regen_mock)

    regen_res = await client.post(
        f"/api/comments/{analytical_comment_id}/regenerate",
        headers=headers,
    )
    assert regen_res.status_code == 200
    assert regen_res.json()["tone"] == "analytical"
    assert regen_mock.await_args.kwargs["custom_tones"] == [
        {"name": "analytical", "description": "Break down latency or memory tradeoffs"},
        {"name": "builder", "description": "Practical implementation question"},
    ]


@pytest.mark.asyncio
async def test_prompt_defined_custom_tones_work_even_without_saved_tone_list(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await setup_workspaces()
    monkeypatch.setattr(
        "app.routes.channels.fetch_channel_info",
        AsyncMock(return_value=YouTubeChannelInfo("UC_PROMPT_ONLY_TONE", "Prompt Only Tone")),
    )
    monkeypatch.setattr("app.services.subscriptions.request_hub_subscription", AsyncMock())
    headers = await sign_in(client, username="legacy")

    created = await client.post(
        "/api/channels",
        headers=headers,
        json={"youtube_channel_id": "UC_PROMPT_ONLY_TONE", "category": "Comedy"},
    )
    assert created.status_code == 201
    ch_id = created.json()["id"]

    video_meta = YouTubeVideoMetadata(
        youtube_video_id="vid_prompt1",
        youtube_channel_id="UC_PROMPT_ONLY_TONE",
        channel_title="Prompt Only Tone",
        title="Debugging production race conditions at 3am",
        description="Lessons from chasing a subtle async lock issue.",
        published_at=datetime.now(UTC) - timedelta(minutes=2),
        view_count=50,
        privacy_status="public",
    )
    monkeypatch.setattr(
        "app.routes.channels.fetch_video_metadata", AsyncMock(return_value=video_meta)
    )
    monkeypatch.setattr(
        "app.routes.channels.generate_initial_drafts",
        AsyncMock(
            return_value={
                "context": {
                    "topic": "Production race conditions",
                    "content_style": "Storytelling",
                    "key_points": ["Async lock bug"],
                },
                "comments": [
                    {
                        "type": "roast",
                        "text": (
                            "Nothing builds team character faster than discovering a shared "
                            "mutex across event loops during a Friday night deploy."
                        ),
                        "relevance": 88,
                        "originality": 90,
                        "engagement": 89,
                        "naturalness": 91,
                    }
                ],
            }
        ),
    )

    res = await client.post(
        f"/api/channels/{ch_id}/test-prompt",
        headers=headers,
        json={
            "video_url": "https://www.youtube.com/watch?v=vid_prompt1",
            "custom_generation_prompt": (
                'Use custom tone "type": one of "roast", "supportive"\n'
                '- "roast": playful dev humor\n'
                '- "supportive": warm encouragement'
            ),
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["issues"] == []
    assert [c["tone"] for c in data["comments"]] == ["roast"]
