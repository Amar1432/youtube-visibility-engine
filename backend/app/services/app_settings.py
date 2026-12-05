from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import AppSettings


async def get_or_create_app_settings(db: AsyncSession) -> AppSettings:
    """Return the singleton AppSettings row, creating it with defaults if absent."""
    row = (await db.execute(select(AppSettings).limit(1))).scalar_one_or_none()
    if row is not None:
        return row

    env_settings = get_settings()
    row = AppSettings(
        reply_polling_enabled=True,
        reply_check_interval_seconds=env_settings.reply_check_interval_seconds,
        publish_delay_seconds=env_settings.publish_default_delay_seconds,
        auto_reply_enabled=False,
        auto_like_enabled=False,
        comment_language="english",
        custom_generation_prompt=None,
    )
    db.add(row)
    await db.flush()
    return row
