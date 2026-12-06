import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import legacy_owner_migrated
from app.config import get_settings
from app.db import get_db
from app.schemas import StatusResponse
from app.services.telegram import answer_callback_query, get_telegram_chat_ids, send_telegram_reply

router = APIRouter(tags=["telegram"])


def _allowed_chat(message: object, allowed_chats: set[str]) -> str:
    if isinstance(message, dict) and isinstance(chat := message.get("chat"), dict):
        chat_id = chat.get("id")
        if type(chat_id) is int and str(chat_id) in allowed_chats:
            return str(chat_id)
    raise HTTPException(status_code=403, detail="Unauthorized chat")


@router.post("/telegram/webhook", response_model=StatusResponse)
async def telegram_webhook(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> StatusResponse:
    """Guide old bot commands and buttons to the signed-in review queue."""
    settings = get_settings()
    expected_secret = settings.telegram_webhook_secret.strip()
    if not expected_secret:
        raise HTTPException(status_code=404, detail="Telegram webhook is not configured")

    provided_secret = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
    if not secrets.compare_digest(expected_secret, provided_secret):
        raise HTTPException(status_code=403, detail="Invalid Telegram webhook secret")
    if await legacy_owner_migrated(db):
        raise HTTPException(status_code=404, detail="Telegram webhook is not configured")

    try:
        payload = await request.json()
    except (ValueError, RecursionError):
        raise HTTPException(status_code=400, detail="Invalid Telegram update") from None
    if not isinstance(payload, dict):
        return StatusResponse(status="ignored")

    allowed_chats = set(get_telegram_chat_ids(settings.telegram_chat_id))
    if not allowed_chats:
        raise HTTPException(status_code=403, detail="Unauthorized chat")
    queue_url = f"{settings.public_base_url.rstrip('/')}/queue"

    if isinstance(message := payload.get("message"), dict):
        chat_id = _allowed_chat(message, allowed_chats)
        text = message.get("text")
        parts = text.split(maxsplit=1) if isinstance(text, str) else []
        command = parts[0].split("@", 1)[0].lower() if parts else ""
        if command == "/comment":
            await send_telegram_reply(
                chat_id,
                f"Add your draft in the web review queue and confirm Publish there. {queue_url}",
            )
            return StatusResponse(status="ok")
        if command == "/like":
            await send_telegram_reply(chat_id, "Video likes are unavailable in this app.")
            return StatusResponse(status="ok")
    elif isinstance(callback := payload.get("callback_query"), dict):
        chat_id = _allowed_chat(callback.get("message"), allowed_chats)
        callback_id, data = callback.get("id"), callback.get("data")
        if isinstance(callback_id, str) and callback_id and isinstance(data, str):
            action = data.partition(":")[0]
            if action in ("approve", "reject"):
                await answer_callback_query(callback_id, "Continue in the web review queue.")
                await send_telegram_reply(chat_id, f"Open the web review queue. {queue_url}")
                return StatusResponse(status="ok")
            if action == "like":
                await answer_callback_query(callback_id, "Video likes are unavailable in this app.")
                return StatusResponse(status="ok")
    return StatusResponse(status="ignored")
