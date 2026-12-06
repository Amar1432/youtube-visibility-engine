from datetime import UTC, datetime
from unittest.mock import AsyncMock

from httpx import ASGITransport, AsyncClient

from app.db import async_session_factory
from app.jobs import process_pending_videos
from app.main import app
from app.models import (
    AppSettings,
    CommentReply,
    User,
    Video,
    Workspace,
    WorkspaceVideo,
)
from app.security import hash_password
from app.services.youtube import YouTubeChannelInfo
from tests.test_workspace_schema import account, draft

PASSWORD = "workspace-test-password"


async def sign_in(client, **identity):
    response = await client.post("/api/auth/login", json={**identity, "password": PASSWORD})
    assert response.status_code == 200
    return {"X-CSRF-Token": response.json()["csrf_token"]}


async def test_workspace_api_isolates_shared_sources_and_private_actions(client, monkeypatch):
    now = datetime.now(UTC)
    password_hash = hash_password(PASSWORD)
    async with async_session_factory.begin() as db:
        first = User(username="legacy", password_hash=password_hash)
        second = User(
            email="other@example.test", email_verified_at=now, password_hash=password_hash
        )
        db.add_all((first, second))
        await db.flush()
        first_space, second_space = [Workspace(owner_user_id=user.id) for user in (first, second)]
        db.add_all((first_space, second_space))

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as other:
        first_headers = await sign_in(client, username="legacy")
        second_headers = await sign_in(other, email="other@example.test")
        for path in ("channels", "videos", "comments"):
            response = await other.get(f"/api/{path}")
            assert response.status_code == 200 and response.json() == []

        fetch = AsyncMock(side_effect=lambda identifier: YouTubeChannelInfo(identifier, "Public"))
        monkeypatch.setattr("app.routes.channels.fetch_channel_info", fetch)
        subscribe = AsyncMock()
        monkeypatch.setattr("app.services.subscriptions.request_hub_subscription", subscribe)
        ids = []
        for api, headers, label in (
            (client, first_headers, "First label"),
            (other, second_headers, "Second label"),
        ):
            response = await api.post(
                "/api/channels",
                headers=headers,
                json={"youtube_channel_id": "UC_shared", "display_name": label},
            )
            assert response.status_code == 201, response.text
            ids.append(response.json()["id"])
        assert ids[0] == ids[1]
        shared_id = ids[0]
        assert subscribe.await_count == 1
        private = await client.post(
            "/api/channels", headers=first_headers, json={"youtube_channel_id": "UC_private"}
        )
        assert private.status_code == 201, private.text
        private_id = private.json()["id"]
        assert (
            await other.put(
                f"/api/channels/{private_id}",
                headers=second_headers,
                json={"display_name": "No"},
            )
        ).status_code == 404

        async with async_session_factory.begin() as db:
            shared = Video(
                channel_id=shared_id, youtube_video_id="shared-upload", title="Gardening"
            )
            hidden = Video(
                channel_id=private_id, youtube_video_id="hidden-upload", title="Private history"
            )
            db.add_all((shared, hidden))
            await db.flush()
            for space, video, topic in (
                (first_space, shared, "First context"),
                (second_space, shared, "Second context"),
                (first_space, hidden, "Hidden context"),
            ):
                db.add(
                    WorkspaceVideo(
                        workspace_id=space.id,
                        video_id=video.id,
                        channel_id=video.channel_id,
                        processing_state="ready",
                        context_json={"topic": topic},
                    )
                )
            await db.flush()
            reserved = draft(first_space.id, shared.id, state="uncertain", identity="first-id")
            reserved.text = "First private text"
            owned = draft(second_space.id, shared.id, state="posted", identity="second-id")
            owned.text = "Second private text"
            owned.youtube_comment_id = "second-post"
            owned.posted_at = now
            scheduled = draft(first_space.id, hidden.id, state="scheduled", identity="first-id")
            scheduled.due_at = now
            db.add_all(
                [
                    reserved,
                    owned,
                    scheduled,
                    account(first_space.id, "first-id"),
                    AppSettings(
                        workspace_id=first_space.id, custom_generation_prompt="First private prompt"
                    ),
                ]
            )
            await db.flush()
            db.add(
                CommentReply(
                    comment_id=owned.id,
                    youtube_reply_id="reply",
                    author_display_name="Reader",
                    text="Second-only reply",
                )
            )

        assert await process_pending_videos() == 0
        channel_rows = (await other.get("/api/channels")).json()
        assert [(row["id"], row["display_name"]) for row in channel_rows] == [
            (shared_id, "Second label")
        ]
        videos = (await other.get("/api/videos")).json()
        assert len(videos) == 1 and videos[0]["channel_name"] == "Second label"
        queue = (await other.get("/api/comments")).json()
        assert queue[0]["context_json"] == {"topic": "Second context"}
        assert [item["id"] for item in queue[0]["comments"]] == [owned.id]
        assert "Second-only reply" in queue[0]["comments"][0]["replies"][0]["text"]
        assert "First private text" not in str(queue)
        report = (await other.get("/api/comments/report", params={"channel_id": shared_id})).json()
        assert [row["id"] for row in report["items"]] == [owned.id]
        assert report["items"][0]["channel_name"] == "Second label"
        filtered = (
            await other.get("/api/comments/report", params={"channel_id": private_id})
        ).json()
        assert filtered["summary"]["total"] == 0 and filtered["items"] == []
        totals = (await other.get("/api/analytics")).json()
        assert totals["videos_detected"] == totals["comments_generated"] == 1
        settings = (await other.get("/api/settings")).json()
        assert not settings["connected"] and settings["custom_generation_prompt"] is None
        assert (
            await other.patch(
                "/api/settings", headers=second_headers, json={"custom_generation_prompt": "Second"}
            )
        ).status_code == 200
        assert (await client.get("/api/settings")).json()[
            "custom_generation_prompt"
        ] == "First private prompt"

        for action, payload in (
            ("approve", None),
            ("reject", None),
            ("regenerate", None),
            ("cancel", None),
            ("publish", {"delay_seconds": 60}),
            ("recover", {"outcome": "confirmed_not_sent"}),
        ):
            response = await other.post(
                f"/api/comments/{reserved.id}/{action}",
                headers=second_headers,
                json=payload,
            )
            assert response.status_code == 404, (action, response.text)
        assert (
            await other.patch(
                f"/api/comments/{reserved.id}", headers=second_headers, json={"text": "No"}
            )
        ).status_code == 404
        assert (
            await other.post(
                "/api/comments/custom",
                headers=second_headers,
                json={"video_id": hidden.id, "text": "Unauthorized comment"},
            )
        ).status_code == 404

        fetch_replies = AsyncMock(return_value={})
        monkeypatch.setattr("app.services.replies.fetch_comment_replies", fetch_replies)
        response = await other.post("/api/comments/check-replies", headers=second_headers)
        assert response.status_code == 200 and response.json()["checked_comments"] == 1
        fetch_replies.assert_awaited_once_with(["second-post"])
        response = await client.post(
            f"/api/comments/{reserved.id}/recover",
            headers=first_headers,
            json={"outcome": "confirmed_not_sent"},
        )
        assert response.status_code == 200 and response.json()["state"] == "approved"
        rejected = await client.post(f"/api/comments/{reserved.id}/reject", headers=first_headers)
        assert rejected.status_code == 200 and rejected.json()["state"] == "rejected"
        first_rows = (await client.get("/api/videos")).json()
        assert (
            next(row for row in first_rows if row["id"] == shared.id)["processing_state"]
            == "skipped"
        )
        assert (await other.get("/api/videos")).json()[0]["processing_state"] == "ready"
        assert (
            await client.delete(f"/api/channels/{shared_id}", headers=first_headers)
        ).status_code == 200
        assert (await other.get("/api/channels")).json()[0]["id"] == shared_id
        assert (
            await client.delete(f"/api/channels/{private_id}", headers=first_headers)
        ).status_code == 200
        report = (await client.get("/api/comments/report")).json()
        assert {row["id"]: row["state"] for row in report["items"]} == {
            reserved.id: "rejected",
            scheduled.id: "approved",
        }
