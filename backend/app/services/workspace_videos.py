from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import Channel, Video, WorkspaceFollow, WorkspaceVideo


def select_video_rows(workspace_id: int | None):
    """Return public metadata, owner processing state and owner channel label."""
    if workspace_id is None:
        return (
            select(Video, Video, Channel.display_name)
            .join(Channel)
            .options(selectinload(Video.channel))
        )
    return (
        select(Video, WorkspaceVideo, WorkspaceFollow.display_name)
        .join(WorkspaceVideo, WorkspaceVideo.video_id == Video.id)
        .join(
            WorkspaceFollow,
            and_(
                WorkspaceFollow.workspace_id == WorkspaceVideo.workspace_id,
                WorkspaceFollow.channel_id == WorkspaceVideo.channel_id,
            ),
        )
        .where(WorkspaceVideo.workspace_id == workspace_id)
        .options(selectinload(Video.channel))
    )


async def lock_video_state(
    db: AsyncSession, video_id: int, workspace_id: int | None
) -> Video | WorkspaceVideo | None:
    if workspace_id is None:
        query = select(Video).where(Video.id == video_id)
    else:
        query = select(WorkspaceVideo).where(
            WorkspaceVideo.workspace_id == workspace_id, WorkspaceVideo.video_id == video_id
        )
    return await db.scalar(query.with_for_update())
