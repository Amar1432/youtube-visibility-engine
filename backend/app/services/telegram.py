import logging
from dataclasses import dataclass

import httpx

from app.config import get_settings

logger = logging.getLogger(__name__)


class _TelegramRequestLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        # HTTPX includes the request URL as a log argument. Bot API URLs contain tokens.
        return not (
            isinstance(args, tuple)
            and any(str(arg).startswith("https://api.telegram.org/bot") for arg in args)
        )


logging.getLogger("httpx").addFilter(_TelegramRequestLogFilter())


class TelegramError(Exception):
    """A Bot API request failed without exposing provider data or bot credentials."""


async def telegram_api(
    token: str,
    method: str,
    payload: dict | None = None,
    *,
    client: httpx.AsyncClient | None = None,
):
    try:
        url = f"https://api.telegram.org/bot{token}/{method}"
        if client is None:
            async with httpx.AsyncClient(timeout=10.0) as owned_client:
                response = await owned_client.post(url, json=payload)
        else:
            response = await client.post(url, json=payload, timeout=10.0)
        body = response.json()
        if not response.is_success or body.get("ok") is not True:
            raise TelegramError("Telegram rejected the request")
        return body["result"]
    except (httpx.HTTPError, ValueError, AttributeError, KeyError):
        raise TelegramError(
            "Telegram could not be reached or returned an invalid response"
        ) from None


@dataclass(slots=True)
class TelegramDraftItem:
    comment_id: int | None
    tone: str
    rank_score: int
    text: str


def get_telegram_chat_ids(raw_chat_id: str | None = None) -> list[str]:
    """Parse comma-separated TELEGRAM_CHAT_ID values into unique non-empty chat IDs."""
    raw = raw_chat_id if raw_chat_id is not None else get_settings().telegram_chat_id
    return list(dict.fromkeys(cid.strip() for cid in raw.split(",") if cid and cid.strip()))


async def _send_message_to_chats(
    chat_ids: list[str],
    text: str,
    *,
    reply_markup: dict | None = None,
    client: httpx.AsyncClient | None = None,
) -> bool:
    """Send a Telegram message to all configured chat IDs; return True if any succeeded."""
    token = get_settings().telegram_bot_token.strip()
    if not token or not chat_ids:
        return False

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    any_sent = False

    async def _post(http_client: httpx.AsyncClient, cid: str) -> bool:
        payload: dict = {
            "chat_id": cid,
            "text": text[:4000],
            "disable_web_page_preview": True,
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        try:
            resp = await http_client.post(url, json=payload, timeout=10.0)
            if resp.status_code >= 400:
                logger.warning("Telegram sendMessage failed for %s: HTTP %s", cid, resp.status_code)
                return False
            return True
        except httpx.HTTPError:
            logger.warning("Legacy Telegram sendMessage network error")
            return False

    if client is not None:
        for cid in chat_ids:
            if await _post(client, cid):
                any_sent = True
    else:
        async with httpx.AsyncClient(timeout=10.0) as owned_client:
            for cid in chat_ids:
                if await _post(owned_client, cid):
                    any_sent = True

    return any_sent


async def send_drafts_alert(
    channel_name: str,
    video_title: str,
    youtube_video_id: str,
    drafts: list[TelegramDraftItem],
    client: httpx.AsyncClient | None = None,
) -> bool:
    """Send a best-effort Telegram alert with ranked drafts and Approve/Reject buttons."""
    chat_ids = get_telegram_chat_ids()
    if not chat_ids or not drafts:
        return False

    settings = get_settings()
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

    reply_markup = {"inline_keyboard": keyboard_rows} if keyboard_rows else None
    return await _send_message_to_chats(
        chat_ids,
        "\n".join(lines),
        reply_markup=reply_markup,
        client=client,
    )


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
    chat_ids = get_telegram_chat_ids()
    if not chat_ids:
        return False

    settings = get_settings()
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
    return await _send_message_to_chats(chat_ids, "\n".join(lines), client=client)
