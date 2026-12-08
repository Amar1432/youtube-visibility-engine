import json
import re
import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, SecretStr
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import WorkspaceRead, WorkspaceWrite
from app.config import get_settings
from app.db import get_db
from app.models import TelegramBinding
from app.routes.comments import (
    perform_approve_comment,
    perform_reject_comment,
    schedule_approved_comment,
)
from app.security import token_digest
from app.services.app_settings import get_or_create_app_settings
from app.services.oauth import OAuthError, decrypt_token, encrypt_token
from app.services.publishing import lock_publish_scope
from app.services.telegram import TelegramError, telegram_api
from app.services.workspace_telegram import REVIEW_LIFETIME, parse_review_data, record_update
from app.services.workspace_videos import lock_workspace

settings_router = APIRouter(prefix="/settings/telegram", tags=["telegram"])
webhook_router = APIRouter(tags=["telegram"])

Db = Annotated[AsyncSession, Depends(get_db)]
_TOKEN = re.compile(r"([1-9][0-9]{0,15}):[A-Za-z0-9_-]{20,100}")
_USERNAME = re.compile(r"[A-Za-z0-9_]{5,32}")
_PAIR_COMMAND = re.compile(r"/pair ([A-Za-z0-9_-]{22})")
_WEBHOOK_PATH = "/telegram/webhook/"
_PAIR_LIFETIME = timedelta(minutes=10)
_TEST_INTERVAL = timedelta(seconds=10)


class TelegramTokenRequest(BaseModel):
    token: SecretStr


class TelegramPreferences(BaseModel):
    draft_alerts: bool
    reply_alerts: bool


class ConfirmChatRequest(BaseModel):
    pairing_id: UUID


class PairingResponse(BaseModel):
    command: str
    expires_at: datetime


class TelegramState(BaseModel):
    status: Literal[
        "unavailable", "disconnected", "unpaired", "pairing", "verify_chat", "connected"
    ]
    bot_username: str | None = None
    pairing_id: UUID | None = None
    pairing_expires_at: datetime | None = None
    chat_id: str | None = None
    chat_label: str | None = None
    draft_alerts: bool = True
    reply_alerts: bool = True
    last_error: str | None = None


def _state(binding: TelegramBinding | None) -> TelegramState:
    if binding is None:
        return TelegramState(status="disconnected")
    pairing_active = (
        binding.pairing_expires_at is not None and binding.pairing_expires_at > datetime.now(UTC)
    )
    if binding.chat_confirmed_at is not None:
        status = "connected"
    elif pairing_active:
        status = "verify_chat" if binding.chat_id is not None else "pairing"
    else:
        status = "unpaired"
    show_chat = status in ("connected", "verify_chat")
    return TelegramState(
        status=status,
        bot_username=binding.bot_username,
        pairing_id=binding.pairing_id if status == "verify_chat" else None,
        pairing_expires_at=binding.pairing_expires_at if pairing_active else None,
        chat_id=str(binding.chat_id) if show_chat else None,
        chat_label=binding.chat_label if show_chat else None,
        draft_alerts=binding.draft_alerts,
        reply_alerts=binding.reply_alerts,
        last_error=binding.last_error,
    )


def _require_workspace(workspace_id: int | None) -> int:
    if workspace_id is None:
        raise HTTPException(status_code=409, detail="Open a workspace to configure Telegram.")
    return workspace_id


async def _require_binding(db: AsyncSession, workspace_id: int | None) -> TelegramBinding:
    binding = await db.get(TelegramBinding, _require_workspace(workspace_id), with_for_update=True)
    if binding is None:
        raise HTTPException(status_code=409, detail="Connect a Telegram bot first.")
    return binding


def _webhook_url(webhook_id: UUID) -> str:
    return get_settings().public_base_url.rstrip("/") + _WEBHOOK_PATH + str(webhook_id)


def _is_app_webhook(url: str) -> bool:
    prefix = get_settings().public_base_url.rstrip("/") + _WEBHOOK_PATH
    return url.startswith(prefix) and bool(
        re.fullmatch(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", url[len(prefix) :])
    )


async def _registered_webhook(token: str) -> str:
    info = await telegram_api(token, "getWebhookInfo")
    if not isinstance(info, dict) or not isinstance(info.get("url"), str):
        raise TelegramError("Invalid Telegram webhook information")
    return info["url"]


async def _remove_webhook(encrypted_token: str, webhook_id: UUID) -> bool:
    try:
        token = decrypt_token(encrypted_token)
        # The owner may already have moved this bot elsewhere.
        if await _registered_webhook(token) != _webhook_url(webhook_id):
            return True
        return (await telegram_api(token, "deleteWebhook", {"drop_pending_updates": True})) is True
    except (OAuthError, TelegramError):
        return False


def _clear_pairing(binding: TelegramBinding) -> None:
    binding.chat_id = None
    binding.chat_label = None
    binding.chat_confirmed_at = None
    binding.pairing_id = None
    binding.pairing_code_digest = None
    binding.pairing_expires_at = None
    binding.last_test_at = None


@settings_router.get("", response_model=TelegramState)
async def telegram_settings(
    workspace_id: WorkspaceRead, db: Db, response: Response
) -> TelegramState:
    response.headers["Cache-Control"] = "no-store"
    if workspace_id is None:
        return TelegramState(status="unavailable")
    return _state(await db.get(TelegramBinding, workspace_id))


@settings_router.put("", response_model=TelegramState)
async def connect_bot(
    payload: TelegramTokenRequest, workspace_id: WorkspaceWrite, db: Db
) -> TelegramState:
    owner = _require_workspace(workspace_id)
    token = payload.token.get_secret_value().strip()
    match = _TOKEN.fullmatch(token)
    if match is None:
        raise HTTPException(status_code=422, detail="Enter a valid BotFather token.")
    bot_id = int(match[1])
    if str(bot_id) == get_settings().telegram_bot_token.strip().partition(":")[0]:
        raise HTTPException(status_code=409, detail="This bot is reserved for the private install.")
    origin = urlsplit(get_settings().public_base_url)
    if origin.scheme != "https" or not origin.hostname:
        raise HTTPException(status_code=503, detail="Telegram pairing requires a public HTTPS URL.")

    try:
        identity = await telegram_api(token, "getMe")
        encrypted_token = encrypt_token(token)
    except (TelegramError, OAuthError):
        raise HTTPException(
            status_code=400,
            detail="Could not verify this Telegram bot. Check the token and try again.",
        ) from None
    if (
        not isinstance(identity, dict)
        or identity.get("is_bot") is not True
        or identity.get("id") != bot_id
        or not isinstance(username := identity.get("username"), str)
        or not _USERNAME.fullmatch(username)
    ):
        raise HTTPException(status_code=400, detail="Telegram did not return a valid bot identity.")

    await lock_workspace(db, owner)
    binding = await db.get(TelegramBinding, owner, with_for_update=True)
    bot_ids = {bot_id, binding.bot_id} if binding is not None else {bot_id}
    for locked_id in sorted(bot_ids):
        await db.execute(select(func.pg_advisory_xact_lock(locked_id)))
    if await db.scalar(
        select(TelegramBinding.workspace_id).where(
            TelegramBinding.bot_id == bot_id, TelegramBinding.workspace_id != owner
        )
    ):
        raise HTTPException(status_code=409, detail="This bot is already connected.")
    previous = (
        (binding.encrypted_token, binding.webhook_id)
        if binding is not None and binding.bot_id != bot_id
        else None
    )

    webhook_id = uuid4()
    secret = secrets.token_urlsafe(32)
    try:
        current_url = await _registered_webhook(token)
        if current_url and not _is_app_webhook(current_url):
            raise HTTPException(
                status_code=409, detail="This bot already has a webhook. Use a dedicated bot."
            )
        if binding is None:
            binding = TelegramBinding(workspace_id=owner)
            db.add(binding)
        binding.bot_id = bot_id
        binding.bot_username = username
        binding.encrypted_token = encrypted_token
        binding.webhook_id = webhook_id
        binding.webhook_secret_digest = token_digest(secret)
        binding.review_callbacks_enabled = True
        binding.last_error = None
        _clear_pairing(binding)
        await db.flush()
        registered = await telegram_api(
            token,
            "setWebhook",
            {
                "url": _webhook_url(webhook_id),
                "secret_token": secret,
                "allowed_updates": ["message", "callback_query"],
                "max_connections": 1,
                "drop_pending_updates": True,
            },
        )
        if registered is not True:
            raise TelegramError("Telegram did not register the webhook")
    except TelegramError:
        raise HTTPException(
            status_code=502, detail="Could not set up the Telegram webhook. Try connecting again."
        ) from None

    if previous is not None and not await _remove_webhook(*previous):
        binding.last_error = (
            "The previous bot was disconnected here. Telegram did not confirm webhook removal."
        )
    await db.commit()
    return _state(binding)


@settings_router.delete("", response_model=TelegramState)
async def disconnect_bot(workspace_id: WorkspaceWrite, db: Db) -> TelegramState:
    owner = _require_workspace(workspace_id)
    await lock_workspace(db, owner)
    binding = await db.get(TelegramBinding, owner, with_for_update=True)
    state = TelegramState(status="disconnected")
    if binding is not None:
        await db.execute(select(func.pg_advisory_xact_lock(binding.bot_id)))
        if not await _remove_webhook(binding.encrypted_token, binding.webhook_id):
            state.last_error = (
                "The bot was disconnected here. Telegram did not confirm webhook removal."
            )
        await db.delete(binding)
    await db.commit()
    return state


@settings_router.patch("", response_model=TelegramState)
async def update_preferences(
    payload: TelegramPreferences, workspace_id: WorkspaceWrite, db: Db
) -> TelegramState:
    binding = await _require_binding(db, workspace_id)
    binding.draft_alerts = payload.draft_alerts
    binding.reply_alerts = payload.reply_alerts
    await db.commit()
    return _state(binding)


@settings_router.post("/pairing", response_model=PairingResponse)
async def start_pairing(
    workspace_id: WorkspaceWrite, db: Db, response: Response
) -> PairingResponse:
    binding = await _require_binding(db, workspace_id)
    _clear_pairing(binding)
    code = secrets.token_urlsafe(16)
    expires = datetime.now(UTC) + _PAIR_LIFETIME
    binding.pairing_id = uuid4()
    binding.pairing_code_digest = token_digest(code)
    binding.pairing_expires_at = expires
    await db.commit()
    response.headers["Cache-Control"] = "no-store"
    return PairingResponse(command=f"/pair {code}", expires_at=expires)


@settings_router.post("/pairing/confirm", response_model=TelegramState)
async def confirm_pairing(
    payload: ConfirmChatRequest, workspace_id: WorkspaceWrite, db: Db
) -> TelegramState:
    binding = await _require_binding(db, workspace_id)
    now = datetime.now(UTC)
    if (
        binding.pairing_id != payload.pairing_id
        or binding.pairing_expires_at is None
        or binding.pairing_expires_at <= now
        or binding.chat_id is None
        or binding.pairing_code_digest is not None
    ):
        raise HTTPException(
            status_code=409, detail="The pairing changed or expired. Start a new pairing."
        )
    binding.chat_confirmed_at = now
    binding.pairing_expires_at = None
    binding.pairing_id = None
    await db.commit()
    return _state(binding)


@settings_router.post("/test", response_model=TelegramState)
async def send_test_alert(workspace_id: WorkspaceWrite, db: Db) -> TelegramState:
    binding = await _require_binding(db, workspace_id)
    if binding.chat_confirmed_at is None or binding.chat_id is None:
        raise HTTPException(status_code=409, detail="Confirm the private chat in Settings first.")
    now = datetime.now(UTC)
    if binding.last_test_at is not None and binding.last_test_at + _TEST_INTERVAL > now:
        raise HTTPException(
            status_code=429, detail="Wait a few seconds before sending another test."
        )
    binding.last_test_at = now
    try:
        sent = await telegram_api(
            decrypt_token(binding.encrypted_token),
            "sendMessage",
            {
                "chat_id": binding.chat_id,
                "text": "Your private chat is connected to YouTube Visibility Engine.",
            },
        )
        if not isinstance(sent, dict):
            raise TelegramError("Telegram did not confirm message delivery")
        binding.last_error = None
    except (OAuthError, TelegramError):
        binding.last_error = (
            "Telegram did not confirm delivery. Check that the bot is unblocked and try again."
        )
    await db.commit()
    return _state(binding)


def _private_sender(chat: object, sender: object) -> int | None:
    if not isinstance(chat, dict) or not isinstance(sender, dict):
        return None
    chat_id = chat.get("id")
    if (
        chat.get("type") != "private"
        or type(chat_id) is not int
        or not 0 < chat_id < 2**52
        or type(sender.get("id")) is not int
        or chat_id != sender.get("id")
        or sender.get("is_bot") is not False
    ):
        return None
    return chat_id


def _private_pair_message(message: object) -> tuple[int, str, str] | None:
    if not isinstance(message, dict) or not isinstance(text := message.get("text"), str):
        return None
    sender = message.get("from")
    chat_id = _private_sender(message.get("chat"), sender)
    if chat_id is None:
        return None
    match = _PAIR_COMMAND.fullmatch(text.strip())
    if match is None:
        return None
    username = sender.get("username")
    name = " ".join(
        value.strip()
        for key in ("first_name", "last_name")
        if isinstance(value := sender.get(key), str)
    ).strip()
    if isinstance(username, str) and _USERNAME.fullmatch(username):
        name = f"@{username}"
    return chat_id, name[:160] or "Private chat", token_digest(match[1])


async def _review_from_telegram(
    db: AsyncSession, binding: TelegramBinding, update_id: int, callback: dict
) -> Response:
    message = callback.get("message")
    callback_id, data = callback.get("id"), callback.get("data")
    if (
        binding.chat_confirmed_at is None
        or not isinstance(message, dict)
        or not isinstance(callback_id, str)
        or not 0 < len(callback_id) <= 128
        or not isinstance(data, str)
    ):
        return Response(status_code=204)
    chat_id = _private_sender(message.get("chat"), callback.get("from"))
    if chat_id is None or chat_id != binding.chat_id:
        return Response(status_code=204)
    if data.startswith("like:"):
        text = "Video likes are unavailable in this app."
    elif not binding.review_callbacks_enabled:
        if data.partition(":")[0] not in ("approve", "reject"):
            return Response(status_code=204)
        text = "Continue in the web review queue."
    else:
        now = datetime.now(UTC)
        message_date = message.get("date")
        review = parse_review_data(binding, data)
        if (
            review is None
            or type(message_date) is not int
            or not (now - REVIEW_LIFETIME).timestamp() <= message_date <= now.timestamp() + 60
        ):
            text = "This review button has expired. Open the review queue."
        elif not await record_update(db, binding, update_id):
            text = "This review was already handled."
        else:
            action, comment_id = review
            try:
                if action == "a":
                    # Match the canonical lock order in publish_comment to prevent deadlocks.
                    await db.execute(
                        select(func.pg_advisory_xact_lock(func.hashtext("global publish budget")))
                    )
                    await lock_publish_scope(db, binding.workspace_id)
                async with db.begin_nested():
                    if action == "a":
                        comment = await perform_approve_comment(
                            db, comment_id, workspace_id=binding.workspace_id, commit=False
                        )
                    else:
                        await perform_reject_comment(
                            db, comment_id, workspace_id=binding.workspace_id, commit=False
                        )
                        text = "Draft rejected."
                if action == "a":
                    app_settings = await get_or_create_app_settings(db, binding.workspace_id)
                    delay = app_settings.publish_delay_seconds
                    try:
                        async with db.begin_nested():
                            scheduled = await schedule_approved_comment(
                                db,
                                comment.id,
                                workspace_id=binding.workspace_id,
                                delay_seconds=delay,
                                require_confirmation=False,
                                acquire_locks=False,
                                commit=False,
                            )
                        channel_label = scheduled.posting_identity or "connected channel"
                        msg = (
                            f"Draft approved & scheduled to post in {delay}s as {channel_label}."
                        )
                        text = msg[:200]
                    except HTTPException as exc:
                        detail = str(exc.detail)
                        if exc.status_code == 429:
                            text = (
                                "Draft approved. Daily publishing limit reached;"
                                " confirm in the web queue."
                            )
                        elif "Enable YouTube publishing" in detail:
                            text = (
                                "Draft approved. Enable YouTube publishing"
                                " in Settings to auto-schedule."
                            )
                        elif "already exists" in detail:
                            text = (
                                "Draft approved. Another post is already active for this video."
                            )
                        else:
                            text = "Draft approved. Open the web queue to confirm publishing."
            except HTTPException:
                text = "This draft can no longer be reviewed here. Open the web queue."
            await db.commit()

    # Telegram can perform a Bot API method from the webhook response.
    return JSONResponse({
        "method": "answerCallbackQuery",
        "callback_query_id": callback_id,
        "text": text,
    })


async def _legacy_command_from_telegram(
    db: AsyncSession, binding: TelegramBinding, update_id: int, message: object
) -> Response:
    if (
        binding.chat_confirmed_at is None
        or not isinstance(message, dict)
        or not isinstance(text := message.get("text"), str)
    ):
        return Response(status_code=204)
    chat_id = _private_sender(message.get("chat"), message.get("from"))
    if chat_id is None or chat_id != binding.chat_id:
        return Response(status_code=204)
    parts = text.split(maxsplit=1)
    command = parts[0].split("@", 1)[0].lower() if parts else ""
    if command not in ("/comment", "/like"):
        return Response(status_code=204)
    if not await record_update(db, binding, update_id):
        return Response(status_code=204)
    await db.commit()
    if command == "/like":
        reply_text = "Video likes are unavailable in this app."
    else:
        queue_url = get_settings().public_base_url.rstrip("/") + "/queue"
        reply_text = (
            f"Add your draft in the web review queue and confirm Publish there. {queue_url}"
        )
    return JSONResponse({
        "method": "sendMessage",
        "chat_id": chat_id,
        "text": reply_text,
        "link_preview_options": {"is_disabled": True},
    })


@webhook_router.post(_WEBHOOK_PATH + "{webhook_id}", status_code=204)
async def receive_telegram_update(webhook_id: UUID, request: Request, db: Db) -> Response:
    digest = token_digest(request.headers.get("X-Telegram-Bot-Api-Secret-Token", ""))
    query = select(TelegramBinding).where(
        TelegramBinding.webhook_id == webhook_id,
        TelegramBinding.webhook_secret_digest == digest,
    )
    if await db.scalar(query) is None:
        raise HTTPException(status_code=403, detail="Telegram webhook rejected")

    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 32768:
            raise HTTPException(status_code=413, detail="Telegram update too large")
        body.extend(chunk)
    try:
        update = json.loads(body)
    except (ValueError, RecursionError):
        raise HTTPException(status_code=400, detail="Invalid Telegram update") from None
    if (
        not isinstance(update, dict)
        or type(update_id := update.get("update_id")) is not int
        or not 0 <= update_id < 2**63
    ):
        return Response(status_code=204)
    callback = update.get("callback_query")
    message = update.get("message")
    candidate = _private_pair_message(message)
    is_legacy_cmd = (
        isinstance(message, dict)
        and isinstance(msg_text := message.get("text"), str)
        and msg_text.lstrip().startswith(("/comment", "/like"))
    )
    if candidate is None and not isinstance(callback, dict) and not is_legacy_cmd:
        return Response(status_code=204)
    binding = await db.scalar(query.with_for_update().execution_options(populate_existing=True))
    if binding is None:
        raise HTTPException(status_code=403, detail="Telegram webhook rejected")
    if isinstance(callback, dict):
        return await _review_from_telegram(db, binding, update_id, callback)
    if candidate is not None:
        chat_id, label, code_digest = candidate
        if (
            binding.pairing_code_digest is not None
            and binding.pairing_expires_at is not None
            and binding.pairing_expires_at > datetime.now(UTC)
            and secrets.compare_digest(binding.pairing_code_digest, code_digest)
            and await record_update(db, binding, update_id)
        ):
            binding.chat_id = chat_id
            binding.chat_label = label
            binding.pairing_code_digest = None
            await db.commit()
        return Response(status_code=204)
    return await _legacy_command_from_telegram(db, binding, update_id, message)
