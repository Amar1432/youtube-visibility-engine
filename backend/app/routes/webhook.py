from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import PlainTextResponse
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.db import get_db
from app.jobs import schedule_early_renewal
from app.models import Channel, Subscription, Video
from app.services.websub import (
    WebSubError,
    compute_renewal_times,
    parse_atom_entries,
    verify_hub_signature,
)

router = APIRouter(tags=["webhook"])


@router.get("/webhook")
async def verify_webhook(
    db: Annotated[AsyncSession, Depends(get_db)],
    hub_mode: Annotated[str, Query(alias="hub.mode")],
    hub_topic: Annotated[str, Query(alias="hub.topic")],
    hub_challenge: Annotated[str, Query(alias="hub.challenge")],
    hub_lease_seconds: Annotated[int | None, Query(alias="hub.lease_seconds")] = None,
) -> PlainTextResponse:
    """Handle WebSub hub verification challenge for pending subscribe/unsubscribe."""
    sub = (
        await db.execute(
            select(Subscription)
            .options(selectinload(Subscription.channel))
            .where(
                Subscription.topic_url == hub_topic,
                Subscription.pending_mode == hub_mode,
            )
        )
    ).scalar_one_or_none()
    if sub is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No matching pending subscription operation",
        )

    now = datetime.now(UTC)
    if hub_mode == "subscribe":
        if not sub.channel.is_active:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Channel is no longer active",
            )
        settings = get_settings()
        granted_lease = hub_lease_seconds or settings.websub_lease_seconds
        expires_at, renewal_at = compute_renewal_times(granted_lease, now=now)
        sub.status = "active"
        sub.pending_mode = None
        sub.last_error = None
        sub.last_verified_at = now
        sub.lease_seconds = granted_lease
        sub.lease_expires_at = expires_at
        sub.next_renewal_at = renewal_at
    elif hub_mode == "unsubscribe":
        sub.status = "unsubscribed"
        sub.pending_mode = None
        sub.last_error = None
        sub.last_verified_at = now
        sub.lease_expires_at = None
        sub.next_renewal_at = None
    else:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported hub.mode")

    await db.commit()
    if hub_mode == "subscribe" and sub.next_renewal_at is not None:
        schedule_early_renewal(sub.id, sub.next_renewal_at)
    return PlainTextResponse(content=hub_challenge, status_code=status.HTTP_200_OK)


@router.post("/webhook", status_code=status.HTTP_202_ACCEPTED)
async def receive_webhook(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Response:
    """Verify WebSub signature, safely parse Atom XML, and enqueue active-source videos."""
    settings = get_settings()
    max_bytes = settings.websub_webhook_max_bytes

    content_length = request.headers.get("Content-Length")
    if content_length is not None:
        try:
            if int(content_length) > max_bytes:
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail="Webhook payload too large",
                )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid Content-Length"
            ) from exc

    body = await request.body()
    if len(body) > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="Webhook payload too large",
        )

    try:
        entries = parse_atom_entries(body)
    except WebSubError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if not entries:
        return Response(status_code=status.HTTP_202_ACCEPTED)

    channel_ids = list({cid for cid, _ in entries})
    result = await db.execute(
        select(Channel)
        .options(selectinload(Channel.subscription))
        .where(Channel.youtube_channel_id.in_(channel_ids), Channel.is_active.is_(True))
    )
    active_channels = {ch.youtube_channel_id: ch for ch in result.scalars().all()}

    if not active_channels:
        return Response(status_code=status.HTTP_202_ACCEPTED)

    sig_header = request.headers.get("X-Hub-Signature")
    now = datetime.now(UTC)

    rows_to_insert: list[dict] = []
    for yt_channel_id, yt_video_id in entries:
        channel = active_channels.get(yt_channel_id)
        if channel is None:
            continue

        sub = channel.subscription
        if settings.websub_require_signature and sub is not None and sub.hub_secret:
            if not verify_hub_signature(body, sig_header, sub.hub_secret):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Invalid or missing X-Hub-Signature",
                )

        rows_to_insert.append(
            {
                "youtube_video_id": yt_video_id,
                "channel_id": channel.id,
                "detected_at": now,
                "processing_state": "pending",
                "retry_count": 0,
            }
        )

    if rows_to_insert:
        stmt = (
            pg_insert(Video)
            .values(rows_to_insert)
            .on_conflict_do_nothing(index_elements=["youtube_video_id"])
        )
        await db.execute(stmt)
        await db.commit()

    return Response(status_code=status.HTTP_202_ACCEPTED)
