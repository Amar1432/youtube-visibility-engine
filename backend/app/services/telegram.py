import logging
from dataclasses import dataclass

import httpx

from app.config import get_settings

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class TelegramDraftItem:
    comment_id: int | None
    tone: str
    rank_score: int
    text: str


async def send_drafts_alert(
    channel_name: str,
    video_title: str,
    youtube_video_id: str,
    drafts: list[TelegramDraftItem],
    client: httpx.AsyncClient | None = None,
) -> bool:
    """Send a best-effort Telegram alert with ranked drafts and Approve/Reject buttons."""
    settings = get_settings()
    token = settings.telegram_bot_token.strip()
    chat_id = settings.telegram_chat_id.strip()
    if not token or not chat_id or not drafts:
        return False

    video_url = f"https://www.youtube.com/watch?v={youtube_video_id}"
    queue_url = f"{settings.public_base_url.rstrip('/')}/queue"

    lines = [
        f"New video from {channel_name}",
        f"Title: {video_title or youtube_video_id}",
        f"Watch: {video_url}",
        f"Review/Publish: {queue_url}",
        "",
        "Draft replies (AI estimate):",
    ]
    keyboard_rows: list[list[dict[str, str]]] = [
        [
            {
                "text": "Like Video",
                "callback_data": f"like:{youtube_video_id}",
            }
        ]
    ]
    for idx, d in enumerate(drafts, start=1):
        lines.append(f"{idx}. [{d.tone} · {d.rank_score}/100] {d.text}")
        if d.comment_id is not None:
            keyboard_rows.append(
                [
                    {
                        "text": f"Approve & Publish #{idx} ({d.tone})",
                        "callback_data": f"approve:{d.comment_id}",
                    },
                    {
                        "text": f"Reject #{idx}",
                        "callback_data": f"reject:{d.comment_id}",
                    },
                ]
            )

    message = "\n".join(lines)[:4000]
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload: dict = {
        "chat_id": chat_id,
        "text": message,
        "disable_web_page_preview": True,
    }
    if keyboard_rows:
        payload["reply_markup"] = {"inline_keyboard": keyboard_rows}

    try:
        if client is not None:
            resp = await client.post(url, json=payload, timeout=10.0)
        else:
            async with httpx.AsyncClient(timeout=10.0) as owned_client:
                resp = await owned_client.post(url, json=payload)
        if resp.status_code >= 400:
            logger.warning("Telegram alert failed: HTTP %s", resp.status_code)
            return False
        return True
    except httpx.HTTPError as exc:
        logger.warning("Telegram alert network error: %s", exc)
        return False


async def answer_callback_query(
    callback_query_id: str,
    text: str,
    client: httpx.AsyncClient | None = None,
) -> None:
    """Acknowledge a Telegram inline button press."""
    token = get_settings().telegram_bot_token.strip()
    if not token:
        return
    url = f"https://api.telegram.org/bot{token}/answerCallbackQuery"
    payload = {"callback_query_id": callback_query_id, "text": text[:200]}
    try:
        if client is not None:
            await client.post(url, json=payload, timeout=10.0)
        else:
            async with httpx.AsyncClient(timeout=10.0) as owned_client:
                await owned_client.post(url, json=payload)
    except httpx.HTTPError:
        pass


async def send_telegram_reply(
    chat_id: str,
    text: str,
    client: httpx.AsyncClient | None = None,
) -> None:
    """Send a plain-text status reply to a Telegram chat."""
    token = get_settings().telegram_bot_token.strip()
    if not token or not chat_id:
        return
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text[:4000],
        "disable_web_page_preview": True,
    }
    try:
        if client is not None:
            await client.post(url, json=payload, timeout=10.0)
        else:
            async with httpx.AsyncClient(timeout=10.0) as owned_client:
                await owned_client.post(url, json=payload)
    except httpx.HTTPError:
        pass


async def send_reply_alert(
    channel_name: str,
    video_title: str,
    youtube_video_id: str,
    original_comment: str,
    author_name: str,
    reply_text: str,
    youtube_reply_id: str,
    client: httpx.AsyncClient | None = None,
) -> bool:
    """Send a best-effort Telegram alert when someone replies to our posted comment."""
    settings = get_settings()
    token = settings.telegram_bot_token.strip()
    chat_id = settings.telegram_chat_id.strip()
    if not token or not chat_id:
        return False

    reply_url = f"https://www.youtube.com/watch?v={youtube_video_id}&lc={youtube_reply_id}"
    reports_url = f"{settings.public_base_url.rstrip('/')}/reports"

    lines = [
        f"New reply on your comment ({channel_name})",
        f"Video: {video_title or youtube_video_id}",
        f"Watch: {reply_url}",
        f"Reports: {reports_url}",
        "",
        f"Your comment: {original_comment[:400]}",
        "",
        f"Reply from {author_name}:",
        reply_text[:1500],
    ]
    message = "\n".join(lines)[:4000]
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": message,
        "disable_web_page_preview": True,
    }
    try:
        if client is not None:
            resp = await client.post(url, json=payload, timeout=10.0)
        else:
            async with httpx.AsyncClient(timeout=10.0) as owned_client:
                resp = await owned_client.post(url, json=payload)
        if resp.status_code >= 400:
            logger.warning("Telegram reply alert failed: HTTP %s", resp.status_code)
            return False
        return True
    except httpx.HTTPError as exc:
        logger.warning("Telegram reply alert network error: %s", exc)
        return False
