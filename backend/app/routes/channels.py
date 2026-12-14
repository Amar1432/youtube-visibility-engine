import csv
import io
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import ValidationError
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.auth import WorkspaceRead, WorkspaceWrite
from app.config import get_settings
from app.db import get_db
from app.models import Channel, Comment, Video, WorkspaceFollow, WorkspaceVideo
from app.schemas import (
    BulkChannelCsvRequest,
    BulkChannelRowResult,
    BulkChannelUploadResponse,
    ChannelCreate,
    ChannelPromptTest,
    ChannelResponse,
    ChannelUpdate,
    CustomToneItem,
    PromptAutoFixRequest,
    PromptAutoFixResponse,
    PromptIssueResponse,
    PromptReviewRequest,
    PromptReviewResponse,
    StatusResponse,
    SubscriptionResponse,
)
from app.services.app_settings import get_or_create_app_settings
from app.services.comment_checks import normalize_custom_tones, resolve_tone_validation
from app.services.inbox import _charge_generation_budget_if_needed
from app.services.limits import (
    get_effective_platform_limits,
    get_transcript_enabled,
    get_workspace_limits,
)
from app.services.nebius import (
    NebiusError,
    NebiusOutputError,
    generate_initial_drafts,
    has_sufficient_metadata,
)
from app.services.prompt_preview import parse_video_link, preview_output
from app.services.prompt_review import (
    apply_prompt_fix,
    review_channel_prompt,
    review_channel_prompt_detailed,
)
from app.services.publishing import lock_publish_scope
from app.services.subscriptions import (
    has_followers,
    lock_channel,
    monitored_channel,
    send_hub_request,
    stage_hub_request,
)
from app.services.transcript import fetch_video_transcript
from app.services.workspace_telegram import (
    clear_pending_channel_alerts,
    is_workspace_automation_enabled,
)
from app.services.youtube import (
    YouTubeAPIError,
    YouTubeChannelInfo,
    YouTubeChannelNotFoundError,
    YouTubeTransientError,
    fetch_channel_info,
    fetch_video_metadata,
)

router = APIRouter(prefix="/channels", tags=["channels"])

MAX_BULK_CSV_BYTES = 262144
MAX_BULK_CSV_ROWS = 100
_SAMPLE_CHANNELS_CSV = (
    "youtube_channel_id,display_name,category\n"
    "@Fireship,Fireship,Software Engineering\n"
    "UC_x5XG1OV2P6uZZ5FSM9Ttw,Google for Developers,Technology\n"
    "https://www.youtube.com/@mkbhd,Marques Brownlee,Tech Reviews\n"
)
_CHANNEL_HEADER_ALIASES = frozenset(
    {"youtube_channel_id", "channel_id", "channel", "handle", "url"}
)
_DISPLAY_NAME_ALIASES = frozenset({"display_name", "name", "label"})
_CATEGORY_ALIASES = frozenset({"category", "tag", "topic"})


def _looks_like_channel_value(value: str) -> bool:
    cleaned = value.strip()
    return cleaned.startswith(("@", "http://", "https://")) or (
        cleaned.startswith("UC") and len(cleaned) >= 12 and " " not in cleaned
    )


def _parse_bulk_channels_csv(
    raw_text: str,
) -> list[tuple[int, ChannelCreate | None, str, str | None]]:
    text = raw_text.lstrip("\ufeff")
    if not text.strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="CSV file is empty",
        )

    rows = [
        (idx + 1, row)
        for idx, row in enumerate(csv.reader(io.StringIO(text)))
        if any(cell.strip() for cell in row)
    ]
    if not rows:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="CSV file contains no channel rows",
        )

    _, first_row = rows[0]
    normalized_headers = [cell.strip().lower().replace(" ", "_") for cell in first_row]

    id_col: int | None = next(
        (i for i, h in enumerate(normalized_headers) if h in _CHANNEL_HEADER_ALIASES),
        None,
    )
    name_col: int | None = next(
        (i for i, h in enumerate(normalized_headers) if h in _DISPLAY_NAME_ALIASES),
        None,
    )
    cat_col: int | None = next(
        (i for i, h in enumerate(normalized_headers) if h in _CATEGORY_ALIASES),
        None,
    )

    if id_col is not None:
        data_rows = rows[1:]
    elif first_row and _looks_like_channel_value(first_row[0]):
        id_col, name_col, cat_col = 0, 1, 2
        data_rows = rows
    else:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                "CSV must start with column header 'youtube_channel_id,display_name,category' "
                "or valid channel identifiers. Download the sample CSV for reference."
            ),
        )

    if not data_rows:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="CSV contains header only and no channel rows",
        )
    if len(data_rows) > MAX_BULK_CSV_ROWS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"CSV exceeds maximum of {MAX_BULK_CSV_ROWS} channels per upload",
        )

    parsed: list[tuple[int, ChannelCreate | None, str, str | None]] = []
    for row_num, cells in data_rows:
        raw_id = cells[id_col].strip() if id_col < len(cells) else ""
        raw_name = cells[name_col].strip() if name_col is not None and name_col < len(cells) else ""
        raw_cat = cells[cat_col].strip() if cat_col is not None and cat_col < len(cells) else ""
        if not raw_id:
            parsed.append((row_num, None, "", "Missing youtube_channel_id value"))
            continue
        if len(raw_id) > 255:
            parsed.append((row_num, None, raw_id[:64], "Channel identifier exceeds 255 chars"))
            continue
        if len(raw_name) > 255:
            parsed.append((row_num, None, raw_id, "Display name exceeds 255 chars"))
            continue
        if len(raw_cat) > 100:
            parsed.append((row_num, None, raw_id, "Category exceeds 100 chars"))
            continue
        parsed.append(
            (
                row_num,
                ChannelCreate(
                    youtube_channel_id=raw_id,
                    display_name=raw_name or None,
                    category=raw_cat,
                ),
                raw_id,
                None,
            )
        )
    return parsed


def _normalize_prompt(raw: str | None) -> str | None:
    cleaned = (raw or "").strip()
    issues = review_channel_prompt(cleaned)
    if issues:
        raise HTTPException(status_code=422, detail=" ".join(issues))
    return cleaned or None


def _normalize_tones(raw_tones: list[CustomToneItem] | None) -> list[dict[str, str]] | None:
    try:
        return normalize_custom_tones(raw_tones)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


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
        custom_generation_prompt=preferences.custom_generation_prompt,
        custom_tones=(
            [CustomToneItem(**t) for t in preferences.custom_tones]
            if preferences.custom_tones
            else None
        ),
        auto_reply_enabled=preferences.auto_reply_enabled,
        shorts_comments_enabled=preferences.shorts_comments_enabled,
        automation_enabled=preferences.automation_enabled,
        subscription=sub_resp,
        metadata_retry_at=metadata_retry_at,
    )


@router.get("/sample-csv")
async def download_sample_channels_csv(
    _workspace_id: WorkspaceRead,
) -> Response:
    """Download a starter CSV template showing supported channel ID, handle, and URL columns."""
    return Response(
        content=_SAMPLE_CHANNELS_CSV,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="channels-sample.csv"',
            "Cache-Control": "no-store",
        },
    )


async def _check_workspace_follow_capacity(db: AsyncSession, workspace_id: int) -> None:
    await db.execute(
        select(func.pg_advisory_xact_lock(func.hashtext("workspace follows"), workspace_id))
    )
    _, ws_limits = await get_workspace_limits(db, workspace_id)
    follow_limit = ws_limits.follow_limit
    active_follows = await db.scalar(
        select(func.count())
        .select_from(WorkspaceFollow)
        .where(
            WorkspaceFollow.workspace_id == workspace_id,
            WorkspaceFollow.is_active.is_(True),
        )
    )
    if (active_follows or 0) >= follow_limit:
        raise HTTPException(
            status_code=409,
            detail=f"You can follow up to {follow_limit} channels. Remove one to add another.",
        )


@router.post("/bulk", response_model=BulkChannelUploadResponse)
async def bulk_create_channels(
    request: Request,
    workspace_id: WorkspaceWrite,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> BulkChannelUploadResponse:
    """Import multiple YouTube channels from CSV (JSON csv_text or text/csv body)."""
    raw_body = await request.body()
    if len(raw_body) > MAX_BULK_CSV_BYTES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="CSV upload exceeds 256 KB size limit",
        )
    content_type = (request.headers.get("content-type") or "").lower()
    if "application/json" in content_type or raw_body.lstrip().startswith(b"{"):
        try:
            payload = BulkChannelCsvRequest.model_validate_json(raw_body)
            csv_text = payload.csv_text
        except ValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Provide non-empty csv_text under 256 KB",
            ) from exc
    else:
        try:
            csv_text = raw_body.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="CSV file must be UTF-8 encoded",
            ) from exc

    parsed_rows = _parse_bulk_channels_csv(csv_text)
    results: list[BulkChannelRowResult] = []
    seen_inputs: set[str] = set()
    added_count = 0
    skipped_count = 0
    failed_count = 0

    for row_num, create_payload, raw_id, parse_err in parsed_rows:
        if create_payload is None:
            failed_count += 1
            results.append(
                BulkChannelRowResult(
                    row_number=row_num,
                    input_identifier=raw_id,
                    status="failed",
                    reason=parse_err or "Invalid row",
                )
            )
            continue

        dedup_key = raw_id.strip().lower()
        if dedup_key in seen_inputs:
            skipped_count += 1
            results.append(
                BulkChannelRowResult(
                    row_number=row_num,
                    input_identifier=raw_id,
                    status="skipped",
                    reason="Duplicate entry in CSV",
                )
            )
            continue
        seen_inputs.add(dedup_key)

        if workspace_id is not None:
            try:
                await _check_workspace_follow_capacity(db, workspace_id)
                await db.commit()
            except HTTPException as exc:
                await db.rollback()
                failed_count += 1
                results.append(
                    BulkChannelRowResult(
                        row_number=row_num,
                        input_identifier=raw_id,
                        status="failed",
                        reason=str(exc.detail),
                    )
                )
                continue

        try:
            info = await fetch_channel_info(create_payload.youtube_channel_id)
        except (YouTubeChannelNotFoundError, YouTubeTransientError, YouTubeAPIError) as exc:
            failed_count += 1
            results.append(
                BulkChannelRowResult(
                    row_number=row_num,
                    input_identifier=raw_id,
                    status="failed",
                    reason=str(exc),
                )
            )
            continue

        try:
            if workspace_id is not None:
                await _check_workspace_follow_capacity(db, workspace_id)
                created = await _create_follow(db, workspace_id, info, create_payload)
            else:
                channel = await _lock_source(db, info)
                if channel.is_active:
                    raise HTTPException(status_code=409, detail="Channel is already monitored")
                monitoring_start = datetime.now(UTC)
                channel.resolved_name = info.title
                channel.display_name = (create_payload.display_name or "").strip() or info.title
                channel.category = create_payload.category.strip()
                channel.monitoring_started_at = monitoring_start
                channel.is_active = True
                await _commit_lease_change(db, channel)
                created = _to_channel_response(channel)
            added_count += 1
            results.append(
                BulkChannelRowResult(
                    row_number=row_num,
                    input_identifier=raw_id,
                    status="added",
                    channel=created,
                )
            )
        except HTTPException as exc:
            await db.rollback()
            detail = str(exc.detail)
            if exc.status_code == 409 and "already monitored" in detail.lower():
                skipped_count += 1
                row_status = "skipped"
            else:
                failed_count += 1
                row_status = "failed"
            results.append(
                BulkChannelRowResult(
                    row_number=row_num,
                    input_identifier=raw_id,
                    status=row_status,
                    reason=detail,
                )
            )

    return BulkChannelUploadResponse(
        total_rows=len(parsed_rows),
        added_count=added_count,
        skipped_count=skipped_count,
        failed_count=failed_count,
        results=results,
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
    channel.custom_generation_prompt = _normalize_prompt(payload.custom_generation_prompt)
    channel.custom_tones = _normalize_tones(payload.custom_tones)
    channel.auto_reply_enabled = payload.auto_reply_enabled
    channel.shorts_comments_enabled = payload.shorts_comments_enabled
    channel.automation_enabled = payload.automation_enabled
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
        "custom_generation_prompt": _normalize_prompt(payload.custom_generation_prompt),
        "custom_tones": _normalize_tones(payload.custom_tones),
        "auto_reply_enabled": payload.auto_reply_enabled,
        "shorts_comments_enabled": payload.shorts_comments_enabled,
        "automation_enabled": payload.automation_enabled,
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


def _apply_channel_updates(target: WorkspaceFollow | Channel, payload: ChannelUpdate) -> None:
    if payload.display_name is not None:
        target.display_name = payload.display_name.strip()
    if payload.category is not None:
        target.category = payload.category.strip()
    if "custom_generation_prompt" in payload.model_fields_set:
        target.custom_generation_prompt = _normalize_prompt(payload.custom_generation_prompt)
    if "custom_tones" in payload.model_fields_set:
        target.custom_tones = _normalize_tones(payload.custom_tones)
    if "auto_reply_enabled" in payload.model_fields_set:
        target.auto_reply_enabled = payload.auto_reply_enabled
    if "shorts_comments_enabled" in payload.model_fields_set:
        target.shorts_comments_enabled = payload.shorts_comments_enabled
    if "automation_enabled" in payload.model_fields_set:
        target.automation_enabled = payload.automation_enabled


@router.post("/review-prompt", response_model=PromptReviewResponse)
async def review_prompt(
    payload: PromptReviewRequest, workspace_id: WorkspaceWrite
) -> PromptReviewResponse:
    """Review a prompt without saving or sending it to a model."""
    tones = _normalize_tones(payload.custom_tones) if payload.custom_tones else None
    result = review_channel_prompt_detailed(payload.custom_generation_prompt, custom_tones=tones)
    return PromptReviewResponse(
        can_save=result.can_save,
        summary=result.summary,
        issues=result.blocking_messages,
        items=[PromptIssueResponse(**item.to_dict()) for item in result.issues],
    )


@router.post("/autofix-prompt", response_model=PromptAutoFixResponse)
async def autofix_prompt(
    payload: PromptAutoFixRequest, workspace_id: WorkspaceWrite
) -> PromptAutoFixResponse:
    """Fix only the targeted failing part(s) of a prompt without rewriting the rest."""
    tones = _normalize_tones(payload.custom_tones) if payload.custom_tones else None
    fixed_prompt, applied_fixes, review = apply_prompt_fix(
        payload.custom_generation_prompt,
        issue_id=payload.issue_id,
        custom_tones=tones,
    )
    return PromptAutoFixResponse(
        fixed_prompt=fixed_prompt,
        applied_count=len(applied_fixes),
        applied_fixes=applied_fixes,
        review=PromptReviewResponse(
            can_save=review.can_save,
            summary=review.summary,
            issues=review.blocking_messages,
            items=[PromptIssueResponse(**item.to_dict()) for item in review.issues],
        ),
    )


@router.post("/{channel_id}/test-prompt")
async def test_channel_prompt(
    channel_id: int,
    payload: ChannelPromptTest,
    workspace_id: WorkspaceWrite,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    """Generate an ephemeral preview; never save or publish its output."""
    prompt = _normalize_prompt(payload.custom_generation_prompt)
    video_id = parse_video_link(payload.video_url)
    if workspace_id is not None:
        row = (
            await db.execute(_owned_follows(workspace_id).where(Channel.id == channel_id))
        ).one_or_none()
        if row is None:
            raise HTTPException(status_code=404, detail="Channel not found")
        channel, source = row
    else:
        channel = await db.scalar(
            select(Channel).where(Channel.id == channel_id, Channel.is_active.is_(True))
        )
        if channel is None:
            raise HTTPException(status_code=404, detail="Channel not found")
        source = channel
    channel_youtube_id, category = channel.youtube_channel_id, source.category or ""
    try:
        video = await fetch_video_metadata(video_id)
    except YouTubeAPIError as exc:
        raise HTTPException(
            status_code=502, detail="Could not fetch video details from YouTube."
        ) from exc
    if video is None or video.privacy_status != "public":
        raise HTTPException(status_code=404, detail="Public video not found.")
    if video.youtube_channel_id != channel_youtube_id:
        raise HTTPException(status_code=422, detail="The video must belong to this channel.")

    app_settings = await get_or_create_app_settings(db, workspace_id)
    language = app_settings.comment_language
    count = max(1, min(5, app_settings.suggested_comment_count))
    effective_prompt = prompt or app_settings.custom_generation_prompt
    if "custom_tones" in payload.model_fields_set:
        req_tones = _normalize_tones(payload.custom_tones)
        effective_tones = req_tones if req_tones is not None else app_settings.custom_tones
    else:
        effective_tones = (
            source.custom_tones if source.custom_tones is not None else app_settings.custom_tones
        )
    allowed_tones, allow_custom_tones = resolve_tone_validation(
        effective_tones, effective_prompt
    )
    transcript_enabled = await get_transcript_enabled(db, workspace_id)
    recent = list(
        (
            await db.execute(
                select(Comment.text)
                .where(Comment.workspace_id == workspace_id)
                .order_by(Comment.created_at.desc(), Comment.id.desc())
                .limit(get_settings().recent_comments_comparison_limit)
            )
        ).scalars()
    )
    await db.commit()
    transcript = await fetch_video_transcript(video_id) if transcript_enabled else ""
    if not has_sufficient_metadata(video.title, video.description) and not has_sufficient_metadata(
        video.title, transcript
    ):
        return {
            "video_title": video.title,
            "comments": [],
            "issues": ["Insufficient video context to generate comments."],
        }
    await _charge_generation_budget_if_needed(db, workspace_id)
    try:
        gen_kwargs: dict = {
            "comment_language": language,
            "custom_prompt": effective_prompt,
            "max_suggestions": count,
            "transcript": transcript,
        }
        if effective_tones:
            gen_kwargs["custom_tones"] = effective_tones
        raw = await generate_initial_drafts(
            video.title,
            category,
            video.description,
            **gen_kwargs,
        )
    except NebiusOutputError:
        return {
            "video_title": video.title,
            "comments": [],
            "issues": [
                "The model returned invalid JSON. Ask for a JSON object with context and comments."
            ],
        }
    except NebiusError as exc:
        raise HTTPException(
            status_code=502, detail="Comment generation failed. Try again later."
        ) from exc
    return {
        "video_title": video.title,
        **preview_output(
            raw,
            f"{video.title}\n{video.description}",
            recent,
            allowed_tones=allowed_tones,
            allow_custom_tones=allow_custom_tones,
        ),
    }


@router.put("/{channel_id}", response_model=ChannelResponse)
async def update_channel(
    channel_id: int,
    payload: ChannelUpdate,
    workspace_id: WorkspaceWrite,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ChannelResponse:
    """Update a monitored channel's display name, category, and per-channel overrides."""
    if workspace_id is not None:
        channel, follow = await _lock_follow(db, workspace_id, channel_id)
        _apply_channel_updates(follow, payload)
        eff_automation = (
            follow.automation_enabled
            if follow.automation_enabled is not None
            else await is_workspace_automation_enabled(db, workspace_id)
        )
        if not eff_automation:
            await clear_pending_channel_alerts(db, workspace_id, channel_id)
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

    _apply_channel_updates(channel, payload)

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
