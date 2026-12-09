import os
import secrets
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

os.environ.setdefault(
    "DATABASE_URL",
    os.environ.get(
        "TEST_DATABASE_URL",
        "postgresql+psycopg://amarjeet@localhost:5432/youtube_visibility_engine_test",
    ),
)
os.environ.setdefault("JWT_SECRET", secrets.token_hex(32))
os.environ.setdefault("PUBLIC_BASE_URL", "http://localhost:8000")
os.environ.setdefault("ENABLE_SCHEDULER", "false")
os.environ.setdefault("TRANSCRIPT_FETCH_ENABLED", "false")
os.environ.setdefault("TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode())
os.environ.setdefault("GOOGLE_CLIENT_ID", "test-google-client-id")
os.environ.setdefault("GOOGLE_CLIENT_SECRET", "test-google-client-secret")

from app.db import async_session_factory, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.routes.accounts import account_rate_limiter  # noqa: E402
from app.routes.auth import login_rate_limiter  # noqa: E402
from app.services.nebius import close_nebius_client  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def apply_migrations() -> None:
    """Ensure the test database schema is freshly migrated via Alembic."""
    backend_dir = Path(__file__).resolve().parent.parent
    alembic_cfg = Config(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_dir / "migrations"))
    command.downgrade(alembic_cfg, "base")
    command.upgrade(alembic_cfg, "head")


@pytest.fixture(autouse=True)
async def clean_state() -> AsyncIterator[None]:
    """Reset database tables and rate limiter between tests."""
    login_rate_limiter.reset()
    account_rate_limiter.reset()
    try:
        yield
    finally:
        async with async_session_factory() as session:
            await session.execute(
                text(
                    "TRUNCATE TABLE inbox_reply_drafts, inbox_comments, account_links, "
                    "app_settings, platform_limits, oauth_accounts, comment_replies, comments, "
                    "videos, subscriptions, channels, users RESTART IDENTITY CASCADE"
                )
            )
            await session.commit()
        await close_nebius_client()
        await engine.dispose()


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    """Provide an async HTTP client against the FastAPI app."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac
