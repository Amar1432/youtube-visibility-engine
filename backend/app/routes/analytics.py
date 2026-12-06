from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import WorkspaceRead
from app.db import get_db
from app.models import Channel, Comment, Subscription, Video, WorkspaceFollow, WorkspaceVideo
from app.schemas import AnalyticsResponse
from app.services.workspace_videos import legacy_video

router = APIRouter(prefix="/analytics", tags=["analytics"])

KOLKATA_TZ = ZoneInfo("Asia/Kolkata")


def get_kolkata_period_bounds(
    period: Literal["day", "week", "month"],
    now_utc: datetime | None = None,
) -> tuple[datetime, datetime]:
    """Return [start_utc, end_utc) for the current Asia/Kolkata day, Monday-week, or month."""
    current = (now_utc or datetime.now(UTC)).astimezone(KOLKATA_TZ)
    day_start = current.replace(hour=0, minute=0, second=0, microsecond=0)

    if period == "day":
        start_ist = day_start
        end_ist = day_start + timedelta(days=1)
    elif period == "week":
        start_ist = day_start - timedelta(days=day_start.weekday())
        end_ist = start_ist + timedelta(days=7)
    else:
        start_ist = day_start.replace(day=1)
        if start_ist.month == 12:
            end_ist = start_ist.replace(year=start_ist.year + 1, month=1)
        else:
            end_ist = start_ist.replace(month=start_ist.month + 1)

    return start_ist.astimezone(UTC), end_ist.astimezone(UTC)


@router.get("", response_model=AnalyticsResponse)
async def get_analytics(
    workspace_id: WorkspaceRead,
    db: Annotated[AsyncSession, Depends(get_db)],
    period: Annotated[Literal["day", "week", "month"], Query()] = "day",
) -> AnalyticsResponse:
    """Return active subscriptions now and period counts in Asia/Kolkata boundaries."""
    start_utc, end_utc = get_kolkata_period_bounds(period)

    subscriptions = select(func.count()).select_from(Subscription)
    if workspace_id is None:
        subscriptions = subscriptions.join(Channel).where(Channel.is_active.is_(True))
        videos = (
            select(func.count())
            .select_from(Video)
            .where(
                legacy_video(),
                Video.detected_at >= start_utc,
                Video.detected_at < end_utc,
            )
        )
    else:
        subscriptions = subscriptions.join(
            WorkspaceFollow, Subscription.channel_id == WorkspaceFollow.channel_id
        ).where(
            WorkspaceFollow.workspace_id == workspace_id,
            WorkspaceFollow.is_active.is_(True),
            Subscription.lease_expires_at > datetime.now(UTC),
        )
        videos = (
            select(func.count())
            .select_from(WorkspaceVideo)
            .where(
                WorkspaceVideo.workspace_id == workspace_id,
                WorkspaceVideo.detected_at >= start_utc,
                WorkspaceVideo.detected_at < end_utc,
            )
        )
    active_subscriptions = await db.scalar(subscriptions.where(Subscription.status == "active"))
    videos_detected = await db.scalar(videos)
    comments_generated = await db.scalar(
        select(func.count())
        .select_from(Comment)
        .where(Comment.workspace_id == workspace_id)
        .where(Comment.created_at >= start_utc, Comment.created_at < end_utc)
    )
    comments_approved = await db.scalar(
        select(func.count())
        .select_from(Comment)
        .where(Comment.workspace_id == workspace_id)
        .where(
            Comment.approved_at.is_not(None),
            Comment.approved_at >= start_utc,
            Comment.approved_at < end_utc,
        )
    )
    comments_posted = await db.scalar(
        select(func.count())
        .select_from(Comment)
        .where(Comment.workspace_id == workspace_id)
        .where(
            Comment.posted_at.is_not(None),
            Comment.posted_at >= start_utc,
            Comment.posted_at < end_utc,
        )
    )

    return AnalyticsResponse(
        period=period,
        active_subscriptions=active_subscriptions or 0,
        videos_detected=videos_detected or 0,
        comments_generated=comments_generated or 0,
        comments_approved=comments_approved or 0,
        comments_posted=comments_posted or 0,
    )
