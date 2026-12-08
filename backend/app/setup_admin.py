import asyncio
import getpass
import sys

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import async_session_factory, engine
from app.models import User
from app.security import hash_password


async def ensure_admin_user(
    session: AsyncSession,
    username: str,
    password: str,
) -> tuple[User, bool]:
    """Create the single admin user if no admin exists yet."""
    clean_username = username.strip()
    if not clean_username or len(clean_username) > 64:
        raise ValueError("Admin username must be between 1 and 64 characters.")
    if len(password) < 8:
        raise ValueError("Admin password must be at least 8 characters.")

    existing = (await session.execute(select(User).limit(1))).scalar_one_or_none()
    if existing is not None:
        return existing, False

    user = User(
        username=clean_username,
        password_hash=hash_password(password),
        is_active=True,
        is_superadmin=True,
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)
    return user, True


async def _run_setup() -> int:
    settings = get_settings()
    password = settings.admin_password
    if not password:
        if sys.stdin.isatty():
            password = getpass.getpass(f"Password for admin '{settings.admin_username}': ")
        else:
            print("Error: ADMIN_PASSWORD must be set in non-interactive mode.", file=sys.stderr)
            return 1

    try:
        async with async_session_factory() as session:
            user, created = await ensure_admin_user(session, settings.admin_username, password)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        await engine.dispose()

    if created:
        print(f"Admin user '{user.username}' created.")
    else:
        print(f"Admin user '{user.username}' already exists; no changes made.")
    return 0


def main() -> None:
    raise SystemExit(asyncio.run(_run_setup()))


if __name__ == "__main__":
    main()
