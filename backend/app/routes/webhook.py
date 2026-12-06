from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response
from fastapi.responses import PlainTextResponse
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import legacy_owner_migrated
from app.config import get_settings
from app.db import get_db
from app.jobs import schedule_early_renewal
from app.models import Channel, Subscription, Video
from app.services.subscriptions import (
    has_followers,
    lease_is_active,
    send_hub_request,
    stage_hub_request,
)
from app.services.websub import (
    WebSubError,
    build_topic_url,
    compute_renewal_times,
    parse_atom_delivery,
    verify_hub_signature,
)

router = APIRouter(tags=["webhook"])


@router.get("/webhook")
async def verify_webhook(
    background: BackgroundTasks,
    db: Annotated[AsyncSession, Depends(get_db)],
    hub_mode: Annotated[Literal["subscribe", "unsubscribe"], Query(alias="hub.mode")],
    hub_topic: Annotated[str, Query(alias="hub.topic", max_length=512)],
    hub_challenge: Annotated[str, Query(alias="hub.challenge", min_length=1, max_length=512)],
    hub_lease_seconds: Annotated[str | None, Query(alias="hub.lease_seconds")] = None,
) -> PlainTextResponse:
    """Verify a pending hub operation while serialized with follow changes."""
    channel = await db.scalar(
        select(Channel)
        .join(Subscription)
        .where(Subscription.topic_url == hub_topic)
        .with_for_update(of=Channel)
    )
    if channel is None or hub_topic != build_topic_url(channel.youtube_channel_id):
        raise HTTPException(status_code=404, detail="Unknown subscription topic")

    sub = (
        await db.execute(
            select(Subscription).where(Subscription.channel_id == channel.id).with_for_update()
        )
    ).scalar_one()
    if sub.pending_mode != hub_mode or sub.pending_requested_at is None:
        raise HTTPException(status_code=404, detail="No matching pending subscription operation")

    now = datetime.now(UTC)
    if hub_mode == "subscribe":
        if not await has_followers(db, channel.id):
            raise HTTPException(status_code=404, detail="Channel is no longer monitored")
        lease = hub_lease_seconds or ""
        if not (lease.isascii() and lease.isdecimal() and len(lease) <= 10):
            raise HTTPException(status_code=400, detail="A positive hub lease is required")
        seconds = int(lease)
        if not 0 < seconds <= 2_147_483_647:
            raise HTTPException(status_code=400, detail="Invalid hub lease")
    sub.pending_mode = None
    sub.pending_requested_at = None
    sub.last_error = None
    sub.last_verified_at = now
    if hub_mode == "subscribe":
        sub.status = "active"
        sub.lease_seconds = seconds
        sub.lease_expires_at, sub.next_renewal_at = compute_renewal_times(seconds, now=now)
    else:
        sub.status = "unsubscribed"
        sub.lease_seconds = None
        sub.lease_expires_at = None
        sub.next_renewal_at = None
        sub.hub_secret = None
        operation = await stage_hub_request(db, channel)
        if operation is not None:
            background.add_task(send_hub_request, operation)

    await db.commit()
    if hub_mode == "subscribe" and sub.next_renewal_at is not None:
        schedule_early_renewal(sub.id, sub.next_renewal_at)
    return PlainTextResponse(hub_challenge, headers={"X-Content-Type-Options": "nosniff"})


@router.post("/webhook", status_code=202)
async def receive_webhook(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Response:
    """Authenticate a current lease and persist each canonical upload once."""
    settings = get_settings()
    max_bytes = settings.websub_webhook_max_bytes

    content_length = request.headers.get("Content-Length")
    if content_length is not None:
        if not content_length.isascii() or not content_length.isdecimal():
            raise HTTPException(status_code=400, detail="Invalid Content-Length")
        if len(content_length) > 20 or int(content_length) > max_bytes:
            raise HTTPException(status_code=413, detail="Webhook payload too large")

    buffer = bytearray()
    async for chunk in request.stream():
        if len(buffer) + len(chunk) > max_bytes:
            raise HTTPException(status_code=413, detail="Webhook payload too large")
        buffer.extend(chunk)
    body = bytes(buffer)

    try:
        topic, entries = parse_atom_delivery(body)
    except WebSubError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not entries:
        return Response(status_code=202)
    channel_id = entries[0][0]
    canonical_topic = build_topic_url(channel_id)
    if (topic is not None and topic != canonical_topic) or any(
        source != channel_id for source, _ in entries
    ):
        raise HTTPException(status_code=400, detail="Atom delivery must match one channel topic")

    channel = await db.scalar(
        select(Channel).where(Channel.youtube_channel_id == channel_id).with_for_update()
    )
    if channel is None or not await has_followers(db, channel.id):
        return Response(status_code=202)

    sub = await db.scalar(select(Subscription).where(Subscription.channel_id == channel.id))
    if sub is None or sub.topic_url != canonical_topic:
        return Response(status_code=202)
    received_at = datetime.now(UTC)
    if sub.last_verified_at is None or not lease_is_active(sub, received_at):
        return Response(status_code=202)

    if settings.websub_require_signature and (
        sub.hub_secret is None
        or not verify_hub_signature(body, request.headers.get("X-Hub-Signature"), sub.hub_secret)
    ):
        raise HTTPException(status_code=403, detail="Invalid or missing X-Hub-Signature")

    legacy_delivery = channel.is_active and not await legacy_owner_migrated(db)
    await db.execute(
        insert(Video)
        .values(
            [
                {
                    "youtube_video_id": video_id,
                    "channel_id": channel.id,
                    "detected_at": received_at,
                    "processing_state": "pending" if legacy_delivery else "received",
                    "retry_count": 0,
                }
                for _, video_id in entries
            ]
        )
        .on_conflict_do_nothing(index_elements=[Video.youtube_video_id])
    )
    await db.commit()
    return Response(status_code=202)
