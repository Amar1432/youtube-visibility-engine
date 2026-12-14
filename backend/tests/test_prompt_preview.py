from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from app.db import async_session_factory
from app.main import app
from app.models import Comment, Workspace
from app.services.comment_checks import validate_context
from app.services.nebius import NebiusOutputError, generate_initial_drafts
from app.services.prompt_preview import parse_video_link, preview_output
from app.services.youtube import YouTubeChannelInfo, YouTubeVideoMetadata
from tests.test_channel_overrides import _draft_payload
from tests.test_shared_websub import setup_workspaces
from tests.test_workspace_api import sign_in


@pytest.mark.parametrize(
    "url",
    [
        "https://youtu.be/abcdefghijk",
        "https://www.youtube.com/watch?v=abcdefghijk",
        "https://youtube.com/shorts/abcdefghijk",
    ],
)
def test_valid_links(url):
    assert parse_video_link(url) == "abcdefghijk"


@pytest.mark.parametrize(
    "url",
    [
        "http://youtube.com/watch?v=abcdefghijk",
        "https://youtube.com.evil.test/watch?v=abcdefghijk",
        "https://user@youtube.com/watch?v=abcdefghijk",
        "https://youtu.be/invalid",
        "https://youtube.com/watch?v=abcdefghijk&v=12345678901",
    ],
)
def test_invalid_links(url):
    with pytest.raises(HTTPException):
        parse_video_link(url)


def test_invalid_output_explains_problem():
    assert "comments" in preview_output({}, "", [])["issues"][0]
    assert "context" in preview_output({"comments": [{}]}, "", [])["issues"][0]


def test_custom_prompt_context_resilience():
    # String or partial context returned by a custom prompt is normalized
    str_ctx = validate_context("Worker retries and queue partitioning overview")
    assert str_ctx is not None and str_ctx.key_points

    partial_ctx = validate_context({"topic": "Worker retries", "key_points": "Backoff scheduling"})
    assert partial_ctx is not None
    assert partial_ctx.content_style == "Video"
    assert partial_ctx.key_points == ["Backoff scheduling"]

    assert validate_context({}) is None

    # Valid comments still preview cleanly if a custom prompt model response omitted "context"
    valid_text = (
        "How does retry jitter interact with worker leases when jobs pile up during traffic spikes?"
    )
    res = preview_output(
        {
            "comments": [
                {
                    "tone": "sarcastic",
                    "text": valid_text,
                    "relevance": 88,
                    "originality": 82,
                    "engagement": 91,
                    "naturalness": 89,
                }
            ]
        },
        "Worker retries",
        [],
        allow_custom_tones=True,
    )
    assert len(res["comments"]) == 1
    assert res["comments"][0]["tone"] == "sarcastic"
    assert any('omitted "context"' in issue for issue in res["issues"])


@pytest.mark.asyncio
async def test_custom_prompt_injects_required_json_schema(monkeypatch):
    captured: list[list[dict[str, str]]] = []

    async def fake_post(messages, client=None):
        captured.append(messages)
        return _draft_payload()

    monkeypatch.setattr("app.services.nebius._post_chat_completion", fake_post)
    await generate_initial_drafts(
        "Worker retries",
        "Tech",
        "Retry backoff scheduling",
        custom_prompt="Write witty developer comments.",
        custom_tones=[{"name": "witty", "description": "sharp engineering joke"}],
    )
    assert len(captured) == 1
    assert captured[0][0]["content"] == "Write witty developer comments."
    user_msg = captured[0][1]["content"]
    expected_ctx = (
        '"context": {"topic": string, "content_style": string, "key_points": [string, ...]}'
    )
    assert expected_ctx in user_msg
    assert '"comments": list of comment objects' in user_msg
    assert '"witty"' in user_msg


@pytest.mark.asyncio
async def test_preview_is_owned_ephemeral_and_charges_budget(client, monkeypatch):
    await setup_workspaces()
    monkeypatch.setattr(
        "app.routes.channels.fetch_channel_info",
        AsyncMock(return_value=YouTubeChannelInfo("UC_PREVIEW", "Preview")),
    )
    monkeypatch.setattr("app.services.subscriptions.request_hub_subscription", AsyncMock())
    video = YouTubeVideoMetadata(
        youtube_video_id="abcdefghijk",
        youtube_channel_id="UC_PREVIEW",
        channel_title="Preview",
        title="Worker partitioning and retry scheduling",
        description="Managing worker load and retries",
        published_at=datetime.now(UTC),
        view_count=0,
        privacy_status="public",
    )
    fetch = AsyncMock(return_value=video)
    generate = AsyncMock(return_value=_draft_payload())
    monkeypatch.setattr("app.routes.channels.fetch_video_metadata", fetch)
    monkeypatch.setattr("app.routes.channels.generate_initial_drafts", generate)
    headers = await sign_in(client, username="legacy")
    created = await client.post(
        "/api/channels",
        headers=headers,
        json={"youtube_channel_id": "UC_PREVIEW", "category": "Tech"},
    )
    assert created.status_code == 201
    channel_id = created.json()["id"]
    payload = {
        "video_url": "https://youtu.be/abcdefghijk",
        "custom_generation_prompt": "Use a friendly tone.",
    }
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as other:
        other_headers = await sign_in(other, email="new@example.test")
        denied = await other.post(
            f"/api/channels/{channel_id}/test-prompt", headers=other_headers, json=payload
        )
        assert denied.status_code == 404
        assert fetch.await_count == 0
    response = await client.post(
        f"/api/channels/{channel_id}/test-prompt", headers=headers, json=payload
    )
    assert response.status_code == 200
    assert response.json()["comments"]
    assert generate.await_args.kwargs["custom_prompt"] == "Use a friendly tone."
    async with async_session_factory() as db:
        assert await db.scalar(select(func.count()).select_from(Comment)) == 0
        assert (
            await db.scalar(
                select(Workspace.generation_attempts).where(Workspace.generation_attempts > 0)
            )
            == 1
        )
    video.youtube_channel_id = "UC_OTHER"
    mismatch = await client.post(
        f"/api/channels/{channel_id}/test-prompt", headers=headers, json=payload
    )
    assert mismatch.status_code == 422
    assert generate.await_count == 1
    video.youtube_channel_id = "UC_PREVIEW"
    generate.side_effect = NebiusOutputError("bad output")
    malformed = await client.post(
        f"/api/channels/{channel_id}/test-prompt", headers=headers, json=payload
    )
    assert malformed.status_code == 200
    assert "invalid JSON" in malformed.json()["issues"][0]
    async with async_session_factory() as db:
        workspace = await db.scalar(select(Workspace).where(Workspace.generation_attempts > 0))
        assert workspace.generation_attempts == 2
        workspace.daily_generation_limit = 2
        await db.commit()
    limited = await client.post(
        f"/api/channels/{channel_id}/test-prompt", headers=headers, json=payload
    )
    assert limited.status_code == 429
    assert generate.await_count == 2
