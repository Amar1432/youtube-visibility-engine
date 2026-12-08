from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.auth import WorkspaceRead, WorkspaceWrite
from app.db import get_db
from app.models import Channel, Comment, Video, WorkspaceFollow, WorkspaceVideo
from app.schemas import (
    ChannelCreate,
    ChannelResponse,
    ChannelUpdate,
    StatusResponse,
    SubscriptionResponse,
)
from app.services.limits import get_effective_platform_limits, get_workspace_limits
from app.services.publishing import lock_publish_scope
from app.services.subscriptions import (
    has_followers,
    lock_channel,
    monitored_channel,
    send_hub_request,
    stage_hub_request,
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
    channel: Channel,
    follow: WorkspaceFollow | None = None,
    metadata_retry_at: datetime | None = None,
) -> ChannelResponse:
    preferences = follow if follow is not None else channel
    sub = channel.subscription
    status_name = sub.status if sub is not None else None
    if (
        sub is not None
        and sub.status == "active"
        and sub.lease_expires_at is not None
        and sub.lease_expires_at <= datetime.now(UTC)
    ):
        status_name = "expired"
    sub_resp = (
        SubscriptionResponse(
            status=status_name or sub.status,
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
        metadata_retry_at=metadata_retry_at,
    )


@router.get("", response_model=list[ChannelResponse])
async def list_channels(
    workspace_id: WorkspaceRead,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> list[ChannelResponse]:
    """List active monitored channels newest first."""
    if workspace_id is not None:
        metadata_retry = (
            select(func.min(Video.next_retry_at))
            .where(
                Video.channel_id == WorkspaceFollow.channel_id,
                Video.detected_at >= WorkspaceFollow.monitoring_started_at,
                Video.processing_state.in_(("received", "pending")),
            )
            .correlate(WorkspaceFollow)
            .scalar_subquery()
        )
        rows = await db.execute(
            _owned_follows(workspace_id)
            .add_columns(metadata_retry)
            .order_by(WorkspaceFollow.monitoring_started_at.desc(), Channel.id.desc())
        )
        return [_to_channel_response(channel, follow, retry) for channel, follow, retry in rows]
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

    if workspace_id is not None:
        # Serialize additions across different channels before spending provider quota.
        await db.execute(
            select(func.pg_advisory_xact_lock(func.hashtext("workspace follows"), workspace_id))
        )
        _, ws_limits = await get_workspace_limits(db, workspace_id)
        follow_limit = ws_limits.follow_limit
        active_follows = await db.scalar(
            select(func.count())
            .select_from(WorkspaceFollow)
            .where(
                WorkspaceFollow.workspace_id == workspace_id, WorkspaceFollow.is_active.is_(True)
            )
        )
        if active_follows >= follow_limit:
            raise HTTPException(
                status_code=409,
                detail=f"You can follow up to {follow_limit} channels. Remove one to add another.",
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

    channel = await _lock_source(db, info)
    if channel.is_active:
        raise HTTPException(status_code=409, detail="Channel is already monitored")

    monitoring_start = payload.monitoring_started_at or datetime.now(UTC)
    if monitoring_start.tzinfo is None:
        monitoring_start = monitoring_start.replace(tzinfo=UTC)
    channel.resolved_name = info.title
    channel.display_name = (payload.display_name or "").strip() or info.title
    channel.category = payload.category.strip()
    channel.monitoring_started_at = monitoring_start
    channel.is_active = True
    await _commit_lease_change(db, channel)
    return _to_channel_response(channel)


def _owned_follows(workspace_id: int):
    return (
        select(Channel, WorkspaceFollow)
        .join(WorkspaceFollow, WorkspaceFollow.channel_id == Channel.id)
        .options(selectinload(Channel.subscription))
        .where(WorkspaceFollow.workspace_id == workspace_id, WorkspaceFollow.is_active.is_(True))
    )


async def _lock_source(db: AsyncSession, info: YouTubeChannelInfo) -> Channel:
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
    return (
        await db.execute(
            select(Channel)
            .where(Channel.youtube_channel_id == info.youtube_channel_id)
            .with_for_update()
        )
    ).scalar_one()


async def _commit_lease_change(db: AsyncSession, channel: Channel) -> None:
    operation = await stage_hub_request(db, channel)
    await db.commit()
    await send_hub_request(operation)
    await db.refresh(channel, attribute_names=["subscription"])


async def _require_monitored_channel_capacity(db: AsyncSession, channel_id: int) -> None:
    if await has_followers(db, channel_id):
        return
    platform = await get_effective_platform_limits(db)
    monitored = await db.scalar(
        select(func.count()).select_from(Channel).where(monitored_channel())
    )
    if (monitored or 0) >= platform.max_monitored_channels:
        raise HTTPException(
            status_code=503,
            detail="Channel monitoring capacity reached. Please try again later.",
        )


async def _create_follow(
    db: AsyncSession, workspace_id: int, info: YouTubeChannelInfo, payload: ChannelCreate
) -> ChannelResponse:
    await db.execute(select(func.pg_advisory_xact_lock(func.hashtext("monitored channels"))))
    channel = await _lock_source(db, info)
    await _require_monitored_channel_capacity(db, channel.id)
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
    await _commit_lease_change(db, channel)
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
            Comment.in_flight_at.is_(None),
        )
        .values(
            state="approved",
            due_at=None,
            confirmed_text=None,
            posting_channel_id=None,
            posting_identity=None,
            posting_authorization_version=None,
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
    await lock_publish_scope(db, workspace_id)
    channel = await lock_channel(db, channel_id)
    if channel is None:
        raise HTTPException(status_code=404, detail="Channel not found")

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
        await _commit_lease_change(db, channel)
        return StatusResponse(status="removed")

    if not channel.is_active:
        raise HTTPException(status_code=404, detail="Channel not found")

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

    await _commit_lease_change(db, channel)
    return StatusResponse(status="removed")
