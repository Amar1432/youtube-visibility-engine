from dataclasses import dataclass
from datetime import UTC, datetime

import httpx

from app.config import get_settings


class YouTubeAPIError(Exception):
    """Base error for YouTube Data API failures."""


class YouTubeTransientError(YouTubeAPIError):
    """Retryable YouTube Data API error (network, timeout, 429, 5xx)."""


class YouTubeChannelNotFoundError(YouTubeAPIError):
    """Raised when a YouTube channel ID does not exist."""


@dataclass(slots=True)
class YouTubeChannelInfo:
    youtube_channel_id: str
    title: str


@dataclass(slots=True)
class YouTubeVideoMetadata:
    youtube_video_id: str
    youtube_channel_id: str
    channel_title: str
    title: str
    description: str
    published_at: datetime
    view_count: int | None
    privacy_status: str


def _parse_iso_datetime(value: str) -> datetime:
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


async def _get_json(
    path: str,
    params: dict[str, str],
    client: httpx.AsyncClient | None = None,
) -> dict:
    settings = get_settings()
    if not settings.youtube_api_key:
        raise YouTubeAPIError("YOUTUBE_API_KEY is not configured")

    url = f"{settings.youtube_api_base_url.rstrip('/')}/{path.lstrip('/')}"
    query = {**params, "key": settings.youtube_api_key}

    try:
        if client is not None:
            response = await client.get(url, params=query, timeout=15.0)
        else:
            async with httpx.AsyncClient(timeout=15.0) as owned_client:
                response = await owned_client.get(url, params=query)
    except httpx.HTTPError as exc:
        raise YouTubeTransientError(f"YouTube API network error: {exc}") from exc

    if response.status_code == 429 or response.status_code >= 500:
        raise YouTubeTransientError(f"YouTube API temporary error: HTTP {response.status_code}")
    if response.status_code >= 400:
        raise YouTubeAPIError(f"YouTube API rejected request: HTTP {response.status_code}")

    return response.json()


async def fetch_channel_info(
    youtube_channel_id: str,
    client: httpx.AsyncClient | None = None,
) -> YouTubeChannelInfo:
    """Validate a public YouTube channel ID and resolve its title."""
    data = await _get_json(
        "channels",
        {"part": "snippet", "id": youtube_channel_id},
        client=client,
    )
    items = data.get("items") or []
    if not items:
        raise YouTubeChannelNotFoundError(f"YouTube channel '{youtube_channel_id}' not found")

    item = items[0]
    title = (item.get("snippet") or {}).get("title") or youtube_channel_id
    return YouTubeChannelInfo(
        youtube_channel_id=item.get("id") or youtube_channel_id,
        title=title,
    )


async def fetch_video_metadata(
    youtube_video_id: str,
    client: httpx.AsyncClient | None = None,
) -> YouTubeVideoMetadata | None:
    """Fetch snippet, statistics, and status for a YouTube video, or None if unavailable."""
    data = await _get_json(
        "videos",
        {"part": "snippet,statistics,status", "id": youtube_video_id},
        client=client,
    )
    items = data.get("items") or []
    if not items:
        return None

    item = items[0]
    snippet = item.get("snippet") or {}
    statistics = item.get("statistics") or {}
    status_obj = item.get("status") or {}

    raw_view_count = statistics.get("viewCount")
    view_count = int(raw_view_count) if raw_view_count is not None else None

    published_raw = snippet.get("publishedAt")
    if not published_raw:
        raise YouTubeAPIError(f"Video '{youtube_video_id}' missing publishedAt")

    return YouTubeVideoMetadata(
        youtube_video_id=item.get("id") or youtube_video_id,
        youtube_channel_id=snippet.get("channelId") or "",
        channel_title=snippet.get("channelTitle") or "",
        title=snippet.get("title") or "",
        description=snippet.get("description") or "",
        published_at=_parse_iso_datetime(published_raw),
        view_count=view_count,
        privacy_status=status_obj.get("privacyStatus") or "",
    )
