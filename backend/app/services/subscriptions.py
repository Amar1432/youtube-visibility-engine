"""Shared WebSub lease lifecycle. Callers lock the channel before changing its intent."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from sqlalchemy import exists, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import async_session_factory
from app.models import Channel, Subscription, User, Workspace, WorkspaceFollow
from app.services.websub import (
    WebSubError,
    build_topic_url,
    generate_hub_secret,
    request_hub_subscription,
)

_VERIFICATION_TIMEOUT = timedelta(seconds=60)
_FAILURE_BACKOFF = timedelta(minutes=5)


@dataclass(frozen=True)
class HubRequest:
    subscription_id: int
    mode: Literal["subscribe", "unsubscribe"]
    topic: str
    requested_at: datetime
    secret: str | None


def monitored_channel():
    """A legacy flag counts only before the private owner has migrated."""
    has_follow = exists().where(
        WorkspaceFollow.channel_id == Channel.id, WorkspaceFollow.is_active.is_(True)
    )
    legacy_migrated = exists(
        select(Workspace.id)
        .join(User, Workspace.owner_user_id == User.id)
        .where(User.username.is_not(None))
        .correlate(None)
    )
    return or_(has_follow, Channel.is_active.is_(True) & ~legacy_migrated)


async def has_followers(db: AsyncSession, channel_id: int) -> bool:
    return bool(await db.scalar(select(monitored_channel()).where(Channel.id == channel_id)))


async def lock_channel(db: AsyncSession, channel_id: int) -> Channel | None:
    return await db.scalar(select(Channel).where(Channel.id == channel_id).with_for_update())


async def stage_hub_request(db: AsyncSession, channel: Channel) -> HubRequest | None:
    """Persist at most one operation while the caller holds the channel row lock."""
    now = datetime.now(UTC)
    desired = await has_followers(db, channel.id)
    sub = await db.scalar(select(Subscription).where(Subscription.channel_id == channel.id))

    if sub is None:
        if not desired:
            return None
        sub = Subscription(
            channel_id=channel.id, topic_url=build_topic_url(channel.youtube_channel_id)
        )
        db.add(sub)
    elif sub.pending_mode is not None:
        waiting = sub.next_renewal_at is not None and sub.next_renewal_at > now
        # Serialize in-flight unsubscribe and re-follow. Verification or timeout will
        # reconcile the latest follow state. Last-unfollow can supersede subscribe.
        if waiting and (sub.pending_mode == "unsubscribe" or desired):
            return None
    elif desired and sub.next_renewal_at is not None and sub.next_renewal_at > now:
        return None
    elif not desired and sub.status == "unsubscribed":
        return None

    mode: Literal["subscribe", "unsubscribe"] = "subscribe" if desired else "unsubscribe"
    if mode == "subscribe":
        sub.hub_secret = sub.hub_secret or generate_hub_secret()
        if not lease_is_active(sub, now):
            sub.status = "pending"
    else:
        sub.status = "unsubscribing"
    sub.pending_mode = mode
    sub.pending_requested_at = now
    sub.next_renewal_at = now + _VERIFICATION_TIMEOUT
    sub.last_error = None
    await db.flush()
    return HubRequest(sub.id, mode, sub.topic_url, now, sub.hub_secret)


def lease_is_active(sub: Subscription, now: datetime) -> bool:
    return (
        sub.status == "active" and sub.lease_expires_at is not None and sub.lease_expires_at > now
    )


async def send_hub_request(operation: HubRequest | None) -> None:
    """Send after commit so an immediate verification can see the pending intent."""
    if operation is None:
        return
    try:
        if operation.mode == "subscribe":
            await request_hub_subscription(
                operation.topic, "subscribe", hub_secret=operation.secret
            )
        else:
            await request_hub_subscription(operation.topic, "unsubscribe")
    except WebSubError as exc:
        async with async_session_factory.begin() as db:
            await db.execute(
                update(Subscription)
                .where(
                    Subscription.id == operation.subscription_id,
                    Subscription.pending_mode == operation.mode,
                    Subscription.pending_requested_at == operation.requested_at,
                )
                .values(
                    last_error=str(exc),
                    next_renewal_at=datetime.now(UTC) + _FAILURE_BACKOFF,
                )
            )
