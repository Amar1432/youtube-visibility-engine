from collections.abc import AsyncGenerator

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.config import get_settings


class Base(DeclarativeBase):
    """Base class for SQLAlchemy ORM models."""


def create_engine(database_url: str | None = None) -> AsyncEngine:
    """Create an async SQLAlchemy engine with a small PostgreSQL pool."""
    settings = get_settings()
    return create_async_engine(
        database_url or settings.database_url,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_pre_ping=True,
    )


engine = create_engine()
async_session_factory = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """Yield a database session per request."""
    async with async_session_factory() as session:
        yield session


async def check_db_connection(target_engine: AsyncEngine | None = None) -> None:
    """Verify database connectivity with a lightweight query."""
    eng = target_engine or engine
    async with eng.connect() as conn:
        await conn.execute(text("SELECT 1"))
