from datetime import UTC, datetime

from sqlalchemy import select

from app.db import async_session_factory
from app.models import Channel, Comment, User, Video, Workspace, WorkspaceFollow, WorkspaceVideo
from app.security import hash_password
from tests.test_workspace_api import PASSWORD, sign_in
from tests.test_workspace_schema import draft


async def test_clear_queue_preserves_sends_history_and_other_workspaces(client):
    now = datetime.now(UTC)
    async with async_session_factory.begin() as db:
        users = [
            User(username=name, password_hash=hash_password(PASSWORD)) for name in ("one", "two")
        ]
        channel = Channel(
            youtube_channel_id="clear-source", resolved_name="Source", display_name="Source"
        )
        db.add_all([*users, channel])
        await db.flush()
        spaces = [Workspace(owner_user_id=user.id) for user in users]
        videos = [Video(channel_id=channel.id, youtube_video_id=f"clear-{i}") for i in range(3)]
        db.add_all([*spaces, *videos])
        await db.flush()
        db.add_all(
            [
                WorkspaceFollow(workspace_id=s.id, channel_id=channel.id, display_name="Source")
                for s in spaces
            ]
        )
        await db.flush()
        db.add_all(
            [
                WorkspaceVideo(
                    workspace_id=s.id,
                    video_id=v.id,
                    channel_id=channel.id,
                    processing_state="ready",
                )
                for s in spaces
                for v in videos
            ]
        )
        await db.flush()
        pending = draft(spaces[0].id, videos[0].id, state="pending_review")
        approved = draft(spaces[0].id, videos[0].id, state="approved")
        approved.approved_at = now
        approved.approved_text = approved.text
        scheduled = draft(spaces[0].id, videos[1].id, state="scheduled", identity="channel-one")
        scheduled.due_at = now
        other_pending = draft(spaces[1].id, videos[0].id, state="pending_review")
        uncertain = draft(spaces[0].id, videos[2].id, state="uncertain", identity="channel-one")
        db.add_all([pending, approved, scheduled, other_pending, uncertain])
        await db.flush()
        ids = [c.id for c in (pending, approved, scheduled, other_pending, uncertain)]
        workspace_id, video_id = spaces[0].id, videos[0].id

    headers = await sign_in(client, username="one")
    assert (await client.post("/api/comments/clear")).status_code == 403
    response = await client.post("/api/comments/clear", headers=headers)
    assert response.status_code == 200
    assert response.json() == {"cleared": 2}
    assert (await client.post("/api/comments/clear", headers=headers)).json() == {"cleared": 0}
    async with async_session_factory() as db:
        comments = {
            c.id: c for c in (await db.scalars(select(Comment).where(Comment.id.in_(ids)))).all()
        }
        assert [comments[i].state for i in ids] == [
            "rejected",
            "rejected",
            "scheduled",
            "pending_review",
            "uncertain",
        ]
        assert comments[ids[1]].approved_at == now
        assert comments[ids[1]].approved_text == comments[ids[1]].text
        assert comments[ids[2]].due_at == now
        work = await db.get(WorkspaceVideo, (workspace_id, video_id))
        assert work.processing_state == "skipped"
    assert {
        item["state"]
        for group in (await client.get("/api/comments")).json()
        for item in group["comments"]
    } == {"scheduled", "uncertain"}
    report = (await client.get("/api/comments/report")).json()
    assert report["summary"]["rejected"] == 2
