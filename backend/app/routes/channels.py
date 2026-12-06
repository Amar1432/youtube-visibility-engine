from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.auth import WorkspaceRead, WorkspaceWrite
from app.db import get_db
from app.models import Channel, Comment, Subscription, Video, WorkspaceFollow, WorkspaceVideo
from app.schemas import (
    ChannelCreate,
    ChannelResponse,
    ChannelUpdate,
    StatusResponse,
    SubscriptionResponse,
)
from app.services.websub import (
    WebSubError,
    build_topic_url,
    generate_hub_secret,
    request_hub_subscription,
)
from app.services.youtube import (
    YouTubeAPIError,
    YouTubeChannelInfo,
    YouTubeChannelNotFoundError,
    YouTubeTransientError,
    fetch_channel_info,
)

router = APIRouter(prefix="/channels", tags=["channels"])


def _to_channel_response(
    channel: Channel, follow: WorkspaceFollow | None = None
) -> ChannelResponse:
    preferences = follow if follow is not None else channel
    sub = channel.subscription
    sub_resp = (
        SubscriptionResponse(
            status=sub.status,
            lease_expires_at=sub.lease_expires_at,
            next_renewal_at=sub.next_renewal_at,
            last_error=sub.last_error,
        )
        if sub is not None
        else None
    )
    return ChannelResponse(
        id=channel.id,
        youtube_channel_id=channel.youtube_channel_id,
        resolved_name=channel.resolved_name,
        display_name=preferences.display_name,
        category=preferences.category,
        monitoring_started_at=preferences.monitoring_started_at,
        is_active=preferences.is_active,
        subscription=sub_resp,
    )


@router.get("", response_model=list[ChannelResponse])
async def list_channels(
    workspace_id: WorkspaceRead,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> list[ChannelResponse]:
    """List active monitored channels newest first."""
    if workspace_id is not None:
        rows = await db.execute(
            _owned_follows(workspace_id).order_by(
                WorkspaceFollow.monitoring_started_at.desc(), Channel.id.desc()
            )
        )
        return [_to_channel_response(channel, follow) for channel, follow in rows]
    result = await db.execute(
        select(Channel)
        .options(selectinload(Channel.subscription))
        .where(Channel.is_active.is_(True))
        .order_by(Channel.created_at.desc(), Channel.id.desc())
    )
    channels = result.scalars().all()
    return [_to_channel_response(ch) for ch in channels]


@router.post("", response_model=ChannelResponse, status_code=status.HTTP_201_CREATED)
async def create_channel(
    payload: ChannelCreate,
    workspace_id: WorkspaceWrite,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ChannelResponse:
    """Validate a public YouTube channel (ID, @handle, or URL) and initiate WebSub."""
    raw_identifier = payload.youtube_channel_id.strip()
    if not raw_identifier:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="youtube_channel_id is required",
        )

    try:
        info = await fetch_channel_info(raw_identifier)
    except YouTubeChannelNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except YouTubeTransientError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    except YouTubeAPIError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    if workspace_id is not None:
        return await _create_follow(db, workspace_id, info, payload)

    existing = (
        await db.execute(
            select(Channel)
            .options(selectinload(Channel.subscription))
            .where(Channel.youtube_channel_id == info.youtube_channel_id)
        )
    ).scalar_one_or_none()
    if existing is not None and existing.is_active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Channel is already monitored",
        )

    now = datetime.now(UTC)
    monitoring_start = payload.monitoring_started_at or now
    if monitoring_start.tzinfo is None:
        monitoring_start = monitoring_start.replace(tzinfo=UTC)

    display_name = (payload.display_name or "").strip() or info.title
    category = payload.category.strip()
    topic_url = build_topic_url(info.youtube_channel_id)
    hub_secret = generate_hub_secret()

    if existing is not None:
        channel = existing
        channel.resolved_name = info.title
        channel.display_name = display_name
        channel.category = category
        channel.monitoring_started_at = monitoring_start
        channel.is_active = True
        if channel.subscription is None:
            channel.subscription = Subscription(
                topic_url=topic_url,
                status="pending",
                pending_mode="subscribe",
                pending_requested_at=now,
                hub_secret=hub_secret,
            )
        else:
            channel.subscription.topic_url = topic_url
            channel.subscription.status = "pending"
            channel.subscription.pending_mode = "subscribe"
            channel.subscription.pending_requested_at = now
            channel.subscription.hub_secret = hub_secret
            channel.subscription.last_error = None
    else:
        channel = Channel(
            youtube_channel_id=info.youtube_channel_id,
            resolved_name=info.title,
            display_name=display_name,
            category=category,
            monitoring_started_at=monitoring_start,
            is_active=True,
            subscription=Subscription(
                topic_url=topic_url,
                status="pending",
                pending_mode="subscribe",
                pending_requested_at=now,
                hub_secret=hub_secret,
            ),
        )
        db.add(channel)

    await db.commit()
    await db.refresh(channel, attribute_names=["subscription"])

    try:
        await request_hub_subscription(topic_url, "subscribe", hub_secret=hub_secret)
    except WebSubError as exc:
        if channel.subscription is not None:
            channel.subscription.status = "failed"
            channel.subscription.last_error = str(exc)
            await db.commit()
            await db.refresh(channel, attribute_names=["subscription"])

    return _to_channel_response(channel)


def _owned_follows(workspace_id: int):
    return (
        select(Channel, WorkspaceFollow)
        .join(WorkspaceFollow, WorkspaceFollow.channel_id == Channel.id)
        .options(selectinload(Channel.subscription))
        .where(WorkspaceFollow.workspace_id == workspace_id, WorkspaceFollow.is_active.is_(True))
    )


async def _create_follow(
    db: AsyncSession, workspace_id: int, info: YouTubeChannelInfo, payload: ChannelCreate
) -> ChannelResponse:
    await db.execute(
        insert(Channel)
        .values(
            youtube_channel_id=info.youtube_channel_id,
            resolved_name=info.title,
            display_name=info.title,
            category="",
            is_active=False,
        )
        .on_conflict_do_nothing(index_elements=[Channel.youtube_channel_id])
    )
    channel = (
        await db.execute(
            select(Channel)
            .options(selectinload(Channel.subscription))
            .where(Channel.youtube_channel_id == info.youtube_channel_id)
        )
    ).scalar_one()
    values = {
        "display_name": (payload.display_name or "").strip() or info.title,
        "category": payload.category.strip(),
        "monitoring_started_at": datetime.now(UTC),
        "is_active": True,
    }
    follow = await db.scalar(
        insert(WorkspaceFollow)
        .values(workspace_id=workspace_id, channel_id=channel.id, **values)
        .on_conflict_do_update(
            index_elements=[WorkspaceFollow.workspace_id, WorkspaceFollow.channel_id],
            set_=values,
            where=WorkspaceFollow.is_active.is_(False),
        )
        .returning(WorkspaceFollow)
    )
    if follow is None:
        raise HTTPException(status_code=409, detail="Channel is already monitored")
    await db.commit()
    return _to_channel_response(channel, follow)


async def _lock_follow(db: AsyncSession, workspace_id: int, channel_id: int):
    row = (
        await db.execute(
            _owned_follows(workspace_id)
            .where(Channel.id == channel_id)
            .with_for_update(of=WorkspaceFollow)
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Channel not found")
    return row


async def _cancel_channel_posts(db: AsyncSession, channel_id: int, workspace_id: int | None):
    video_ids = select(Video.id).where(Video.channel_id == channel_id)
    await db.execute(
        update(Comment)
        .where(
            Comment.workspace_id == workspace_id,
            Comment.video_id.in_(video_ids),
            Comment.state == "scheduled",
        )
        .values(
            state="approved",
            due_at=None,
            confirmed_text=None,
            posting_channel_id=None,
            posting_identity=None,
            last_error="Source channel removed",
        )
    )


@router.put("/{channel_id}", response_model=ChannelResponse)
async def update_channel(
    channel_id: int,
    payload: ChannelUpdate,
    workspace_id: WorkspaceWrite,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ChannelResponse:
    """Update a monitored channel's display name or category."""
    if workspace_id is not None:
        channel, follow = await _lock_follow(db, workspace_id, channel_id)
        if payload.display_name is not None:
            follow.display_name = payload.display_name.strip()
        if payload.category is not None:
            follow.category = payload.category.strip()
        await db.commit()
        return _to_channel_response(channel, follow)

    channel = (
        await db.execute(
            select(Channel)
            .options(selectinload(Channel.subscription))
            .where(Channel.id == channel_id, Channel.is_active.is_(True))
        )
    ).scalar_one_or_none()
    if channel is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Channel not found")

    if payload.display_name is not None:
        channel.display_name = payload.display_name.strip()
    if payload.category is not None:
        channel.category = payload.category.strip()

    await db.commit()
    await db.refresh(channel, attribute_names=["subscription"])
    return _to_channel_response(channel)


@router.delete("/{channel_id}", response_model=StatusResponse)
async def delete_channel(
    channel_id: int,
    workspace_id: WorkspaceWrite,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> StatusResponse:
    """Deactivate a monitored channel immediately and request WebSub unsubscription."""
    if workspace_id is not None:
        _, follow = await _lock_follow(db, workspace_id, channel_id)
        follow.is_active = False
        await db.execute(
            update(WorkspaceVideo)
            .where(
                WorkspaceVideo.workspace_id == workspace_id,
                WorkspaceVideo.channel_id == channel_id,
                WorkspaceVideo.processing_state.in_(
                    ("pending", "processing", "eligible", "generating")
                ),
            )
            .values(
                processing_state="skipped",
                status_reason="Source channel removed",
                next_retry_at=None,
                claimed_at=None,
            )
        )
        await _cancel_channel_posts(db, channel_id, workspace_id)
        await db.commit()
        return StatusResponse(status="removed")

    channel = (
        await db.execute(
            select(Channel)
            .options(selectinload(Channel.subscription))
            .where(Channel.id == channel_id, Channel.is_active.is_(True))
        )
    ).scalar_one_or_none()
    if channel is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Channel not found")

    now = datetime.now(UTC)
    channel.is_active = False

    await db.execute(
        update(Video)
        .where(
            Video.channel_id == channel.id,
            Video.processing_state.in_(["pending", "processing"]),
        )
        .values(
            processing_state="skipped",
            status_reason="Source channel removed",
            next_retry_at=None,
            claimed_at=None,
        )
    )

    await _cancel_channel_posts(db, channel_id, workspace_id)

    topic_url: str | None = None
    if channel.subscription is not None:
        topic_url = channel.subscription.topic_url
        channel.subscription.status = "unsubscribing"
        channel.subscription.pending_mode = "unsubscribe"
        channel.subscription.pending_requested_at = now
        channel.subscription.next_renewal_at = None

    await db.commit()

    if topic_url is not None:
        try:
            await request_hub_subscription(topic_url, "unsubscribe")
        except WebSubError as exc:
            if channel.subscription is not None:
                channel.subscription.last_error = str(exc)
                await db.commit()

    return StatusResponse(status="removed")
