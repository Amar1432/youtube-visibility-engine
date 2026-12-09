from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.db import async_session_factory
from app.models import Channel, Comment, Subscription, Video
from app.routes.analytics import get_kolkata_period_bounds
from app.services.nebius import NebiusError
from app.setup_admin import ensure_admin_user


async def _login_admin(client: AsyncClient) -> str:
    async with async_session_factory() as session:
        await ensure_admin_user(session, "admin", "correct-horse-battery")
    resp = await client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "correct-horse-battery"},
    )
    assert resp.status_code == 200
    return resp.json()["csrf_token"]


async def _seed_queue_data() -> tuple[int, int, int]:
    now = datetime.now(UTC)
    async with async_session_factory() as session:
        ch = Channel(
            youtube_channel_id="UC_REVIEW",
            resolved_name="Review Channel",
            display_name="Review Channel",
            category="Tech",
            monitoring_started_at=now - timedelta(days=1),
            is_active=True,
        )
        session.add(ch)
        await session.flush()

        sub = Subscription(
            channel_id=ch.id,
            topic_url="https://www.youtube.com/xml/feeds/videos.xml?channel_id=UC_REVIEW",
            status="active",
        )
        session.add(sub)

        v_older = Video(
            youtube_video_id="vid_older",
            channel_id=ch.id,
            title="Older Detection",
            description="Testing Python async workers and Postgres locks.",
            detected_at=now - timedelta(hours=1),
            ready_at=now - timedelta(minutes=59),
            processing_state="ready",
        )
        v_newer = Video(
            youtube_video_id="vid_newer",
            channel_id=ch.id,
            title="Newer Detection",
            description="Testing shaded balcony herb gardening in containers.",
            detected_at=now - timedelta(minutes=10),
            ready_at=now - timedelta(minutes=9),
            processing_state="ready",
        )
        session.add_all([v_older, v_newer])
        await session.flush()

        c1 = Comment(
            video_id=v_newer.id,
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
        c2 = Comment(
            video_id=v_newer.id,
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
        c_old = Comment(
            video_id=v_older.id,
            tone="insightful",
            text=(
                "Using row-level locks in Postgres prevents duplicate workers from "
                "claiming the same pending video during bursts."
            ),
            relevance_score=88,
            originality_score=85,
            engagement_score=82,
            naturalness_score=89,
            rank_score=86,
            state="pending_review",
        )
        session.add_all([c1, c2, c_old])
        await session.commit()
        return c1.id, c2.id, v_newer.id


async def test_grouped_reads_approve_edit_and_reject_all_skips_video(
    client: AsyncClient,
) -> None:
    csrf = await _login_admin(client)
    c1_id, c2_id, v_newer_id = await _seed_queue_data()

    # Grouped reads newest video first, alternatives sorted by descending rank_score
    groups_resp = await client.get("/api/comments")
    assert groups_resp.status_code == 200
    groups = groups_resp.json()
    assert [g["youtube_video_id"] for g in groups] == ["vid_newer", "vid_older"]
    assert [c["id"] for c in groups[0]["comments"]] == [c1_id, c2_id]

    filtered_resp = await client.get(f"/api/comments?video_id={v_newer_id}")
    assert filtered_resp.status_code == 200
    assert [g["youtube_video_id"] for g in filtered_resp.json()] == ["vid_newer"]

    # Approve c1 -> discards c2 immediately and leaves only c1 active in queue
    assert (
        await client.post(
            f"/api/comments/{c1_id}/approve", headers={"X-CSRF-Token": csrf}
        )
    ).status_code == 200
    assert (
        await client.post(
            f"/api/comments/{c2_id}/approve", headers={"X-CSRF-Token": csrf}
        )
    ).status_code == 409

    groups_after = (await client.get("/api/comments")).json()
    assert [c["id"] for c in groups_after[0]["comments"]] == [c1_id]

    async with async_session_factory() as session:
        c1_db = (await session.execute(select(Comment).where(Comment.id == c1_id))).scalar_one()
        c2_db = (await session.execute(select(Comment).where(Comment.id == c2_id))).scalar_one()
        assert c1_db.state == "approved"
        assert c1_db.approved_at is not None
        assert c2_db.state == "superseded"
        assert c2_db.approved_at is None

    # Edit fails validation on short text
    bad_edit = await client.patch(
        f"/api/comments/{c1_id}",
        headers={"X-CSRF-Token": csrf},
        json={"text": "Too short"},
    )
    assert bad_edit.status_code == 422

    # Valid edit clears prior approval, preserves superseded history, creates new pending_review
    good_edit = await client.patch(
        f"/api/comments/{c1_id}",
        headers={"X-CSRF-Token": csrf},
        json={
            "text": (
                "Shaded balconies can still grow plenty of fresh mint and parsley "
                "if you use well-draining containers and morning light."
            )
        },
    )
    assert good_edit.status_code == 200
    edited = good_edit.json()
    assert edited["id"] != c1_id
    assert edited["state"] == "pending_review"
    assert edited["approved_at"] is None

    # Reject remaining active alternative on v_newer -> skips video
    assert (
        await client.post(
            f"/api/comments/{edited['id']}/reject", headers={"X-CSRF-Token": csrf}
        )
    ).status_code == 200

    async with async_session_factory() as session:
        v_db = (await session.execute(select(Video).where(Video.id == v_newer_id))).scalar_one()
        assert v_db.processing_state == "skipped"
        assert v_db.status_reason == "All draft alternatives rejected"


async def test_regenerate_selected_tone_and_retain_on_failure(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    csrf = await _login_admin(client)
    c1_id, _, _ = await _seed_queue_data()

    # Approve c1 first
    assert (
        await client.post(
            f"/api/comments/{c1_id}/approve", headers={"X-CSRF-Token": csrf}
        )
    ).status_code == 200

    # Failed regeneration retains original approved c1
    monkeypatch.setattr(
        "app.routes.comments.request_replacement_drafts",
        AsyncMock(side_effect=NebiusError("provider down")),
    )
    fail_resp = await client.post(
        f"/api/comments/{c1_id}/regenerate", headers={"X-CSRF-Token": csrf}
    )
    assert fail_resp.status_code == 502

    async with async_session_factory() as session:
        c1_db = (await session.execute(select(Comment).where(Comment.id == c1_id))).scalar_one()
        assert c1_db.state == "approved"

    # Successful regeneration replaces only c1 and requires fresh approval
    monkeypatch.setattr(
        "app.routes.comments.request_replacement_drafts",
        AsyncMock(
            return_value={
                "context": {
                    "topic": "Balcony herbs",
                    "content_style": "Guide",
                    "key_points": ["Morning sun"],
                },
                "comments": [
                    {
                        "type": "curious",
                        "text": (
                            "Have you noticed whether clay pots dry out too slowly "
                            "when a balcony only receives one hour of morning light?"
                        ),
                        "relevance": 90,
                        "originality": 82,
                        "engagement": 86,
                        "naturalness": 88,
                    }
                ],
            }
        ),
    )
    ok_resp = await client.post(
        f"/api/comments/{c1_id}/regenerate", headers={"X-CSRF-Token": csrf}
    )
    assert ok_resp.status_code == 200
    regen = ok_resp.json()
    assert regen["id"] != c1_id
    assert regen["tone"] == "curious"
    assert regen["state"] == "pending_review"
    assert regen["approved_at"] is None


def test_kolkata_period_boundaries_against_utc() -> None:
    # 2026-12-06 is Sunday; 18:29 UTC is 23:59 IST (still Sunday),
    # while 18:30 UTC is Monday 00:00 IST (new day and new Monday-week).
    sunday_late_utc = datetime(2026, 12, 6, 18, 29, tzinfo=UTC)
    monday_start_utc = datetime(2026, 12, 6, 18, 30, tzinfo=UTC)

    day_s, day_e = get_kolkata_period_bounds("day", sunday_late_utc)
    assert day_s == datetime(2026, 12, 5, 18, 30, tzinfo=UTC)
    assert day_e == datetime(2026, 12, 6, 18, 30, tzinfo=UTC)

    week_s_sun, _ = get_kolkata_period_bounds("week", sunday_late_utc)
    week_s_mon, _ = get_kolkata_period_bounds("week", monday_start_utc)
    assert week_s_sun == datetime(2026, 11, 29, 18, 30, tzinfo=UTC)
    assert week_s_mon == datetime(2026, 12, 6, 18, 30, tzinfo=UTC)

    month_s, month_e = get_kolkata_period_bounds("month", monday_start_utc)
    assert month_s == datetime(2026, 11, 30, 18, 30, tzinfo=UTC)
    assert month_e == datetime(2026, 12, 31, 18, 30, tzinfo=UTC)


async def test_analytics_counts_and_retains_approval_after_posting(
    client: AsyncClient,
) -> None:
    await _login_admin(client)
    c1_id, _, _ = await _seed_queue_data()

    # Mark c1 as both approved and posted today
    now = datetime.now(UTC)
    async with async_session_factory() as session:
        c1 = (await session.execute(select(Comment).where(Comment.id == c1_id))).scalar_one()
        c1.state = "posted"
        c1.approved_at = now
        c1.posted_at = now
        await session.commit()

    resp = await client.get("/api/analytics", params={"period": "day"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["active_subscriptions"] == 1
    assert data["videos_detected"] == 2
    assert data["comments_generated"] == 3
    assert data["comments_approved"] == 1
    assert data["comments_posted"] == 1

    # Channel-filtered comment report
    report_all = await client.get("/api/comments/report")
    assert report_all.status_code == 200
    assert report_all.json()["summary"]["total"] == 3
    assert report_all.json()["summary"]["posted"] == 1

    ch_id = report_all.json()["items"][0]["channel_id"]
    report_posted = await client.get(
        "/api/comments/report",
        params={"channel_id": ch_id, "state": "posted", "period": "day"},
    )
    assert report_posted.status_code == 200
    assert len(report_posted.json()["items"]) == 1
    assert report_posted.json()["items"][0]["id"] == c1_id
