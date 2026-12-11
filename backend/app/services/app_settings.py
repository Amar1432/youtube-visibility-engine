from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import AppSettings


async def get_or_create_app_settings(
    db: AsyncSession, workspace_id: int | None = None
) -> AppSettings:
    """Read workspace settings or the explicitly unassigned private-install settings."""
    query = select(AppSettings).where(AppSettings.workspace_id == workspace_id).limit(1)
    row = await db.scalar(query)
    if row is not None:
        return row

    env_settings = get_settings()
    values = {
        "workspace_id": workspace_id,
        "reply_polling_enabled": True,
        "reply_check_interval_seconds": env_settings.reply_check_interval_seconds,
        "publish_delay_seconds": env_settings.publish_default_delay_seconds,
        "auto_reply_enabled": False,
        "auto_like_enabled": False,
        "shorts_comments_enabled": True,
        "automation_enabled": True,
        "comment_language": "english",
        "suggested_comment_count": 5,
    }
    if workspace_id is not None:
        await db.execute(
            insert(AppSettings)
            .values(**values)
            .on_conflict_do_nothing(index_elements=[AppSettings.workspace_id])
        )
        return (await db.execute(query)).scalar_one()

    row = AppSettings(**values)
    db.add(row)
    await db.flush()
    return row
