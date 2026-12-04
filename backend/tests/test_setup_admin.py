from sqlalchemy import func, select

from app.db import async_session_factory
from app.models import User
from app.setup_admin import ensure_admin_user


async def test_setup_admin_is_repeatable() -> None:
    """Running admin setup twice creates only one admin user."""
    async with async_session_factory() as session:
        user1, created1 = await ensure_admin_user(session, "admin", "strong-password-123")
        assert created1 is True
        assert user1.username == "admin"
        assert user1.password_hash != "strong-password-123"

        user2, created2 = await ensure_admin_user(session, "second-admin", "another-password-456")
        assert created2 is False
        assert user2.id == user1.id
        assert user2.username == "admin"

        count = await session.scalar(select(func.count()).select_from(User))
        assert count == 1
