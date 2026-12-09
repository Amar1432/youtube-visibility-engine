"""Resolved platform-wide defaults and per-workspace limit overrides."""

from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import PlatformLimits, User, Workspace


@dataclass(frozen=True)
class EffectivePlatformLimits:
    """Resolved global defaults combining DB overrides with env Settings fallback."""

    transcript_enabled: bool
    registration_enabled: bool
    max_active_accounts: int
    max_monitored_channels: int
    workspace_follow_limit: int
    workspace_daily_generation_limit: int
    global_daily_generation_limit: int
    daily_publish_limit: int
    global_daily_publish_limit: int


@dataclass(frozen=True)
class WorkspaceLimits:
    """Effective per-workspace limits after applying optional workspace overrides."""

    follow_limit: int
    daily_generation_limit: int
    daily_publish_limit: int


def resolve_platform_limits(row: PlatformLimits | None) -> EffectivePlatformLimits:
    """Merge persisted platform overrides over env defaults."""
    settings = get_settings()
    return EffectivePlatformLimits(
        transcript_enabled=(
            row.transcript_enabled
            if row is not None and row.transcript_enabled is not None
            else settings.transcript_fetch_enabled
        ),
        registration_enabled=(
            row.registration_enabled
            if row is not None and row.registration_enabled is not None
            else settings.registration_enabled
        ),
        max_active_accounts=(
            row.max_active_accounts
            if row is not None and row.max_active_accounts is not None
            else settings.max_active_accounts
        ),
        max_monitored_channels=(
            row.max_monitored_channels
            if row is not None and row.max_monitored_channels is not None
            else settings.max_monitored_channels
        ),
        workspace_follow_limit=(
            row.workspace_follow_limit
            if row is not None and row.workspace_follow_limit is not None
            else settings.workspace_follow_limit
        ),
        workspace_daily_generation_limit=(
            row.workspace_daily_generation_limit
            if row is not None and row.workspace_daily_generation_limit is not None
            else settings.workspace_daily_generation_limit
        ),
        global_daily_generation_limit=(
            row.global_daily_generation_limit
            if row is not None and row.global_daily_generation_limit is not None
            else settings.global_daily_generation_limit
        ),
        daily_publish_limit=(
            row.daily_publish_limit
            if row is not None and row.daily_publish_limit is not None
            else settings.daily_publish_limit
        ),
        global_daily_publish_limit=(
            row.global_daily_publish_limit
            if row is not None and row.global_daily_publish_limit is not None
            else settings.global_daily_publish_limit
        ),
    )


async def get_or_create_platform_limits(
    db: AsyncSession, *, lock: bool = False
) -> PlatformLimits:
    """Return the singleton platform_limits row, creating it if absent."""
    await db.execute(
        insert(PlatformLimits).values(id=1).on_conflict_do_nothing(index_elements=[PlatformLimits.id])
    )
    stmt = select(PlatformLimits).where(PlatformLimits.id == 1)
    if lock:
        stmt = stmt.with_for_update()
    return (await db.execute(stmt)).scalar_one()


async def get_effective_platform_limits(db: AsyncSession) -> EffectivePlatformLimits:
    """Return resolved global limits without requiring a write."""
    row = await db.get(PlatformLimits, 1)
    return resolve_platform_limits(row)


def resolve_workspace_limits(
    workspace: Workspace | None, platform: EffectivePlatformLimits
) -> WorkspaceLimits:
    """Resolve per-workspace overrides with platform defaults as fallback."""
    return WorkspaceLimits(
        follow_limit=(
            workspace.follow_limit
            if workspace is not None and workspace.follow_limit is not None
            else platform.workspace_follow_limit
        ),
        daily_generation_limit=(
            workspace.daily_generation_limit
            if workspace is not None and workspace.daily_generation_limit is not None
            else platform.workspace_daily_generation_limit
        ),
        daily_publish_limit=(
            workspace.daily_publish_limit
            if workspace is not None and workspace.daily_publish_limit is not None
            else platform.daily_publish_limit
        ),
    )


def transcript_enabled_for_workspace(
    workspace: Workspace | None, platform: EffectivePlatformLimits
) -> bool:
    """Global enable applies to everyone; otherwise use the workspace opt-in."""
    return platform.transcript_enabled or (
        workspace is not None and workspace.transcript_enabled is True
    )


async def get_transcript_enabled(db: AsyncSession, workspace_id: int | None) -> bool:
    platform = await get_effective_platform_limits(db)
    workspace = await db.get(Workspace, workspace_id) if workspace_id is not None else None
    return transcript_enabled_for_workspace(workspace, platform)


async def get_workspace_limits(
    db: AsyncSession,
    workspace_id: int | None,
    platform: EffectivePlatformLimits | None = None,
) -> tuple[EffectivePlatformLimits, WorkspaceLimits]:
    """Load platform defaults and resolved limits for one workspace."""
    resolved_platform = platform or await get_effective_platform_limits(db)
    workspace = await db.get(Workspace, workspace_id) if workspace_id is not None else None
    return resolved_platform, resolve_workspace_limits(workspace, resolved_platform)


async def count_active_accounts(db: AsyncSession, *, lock: bool = False) -> int:
    """Count active accounts, optionally acquiring the account-capacity advisory lock."""
    if lock:
        await db.execute(select(func.pg_advisory_xact_lock(func.hashtext("active accounts"))))
    return int(
        (await db.scalar(select(func.count()).select_from(User).where(User.is_active.is_(True))))
        or 0
    )
