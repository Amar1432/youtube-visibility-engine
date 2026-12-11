import re
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlparse

import httpx

from app.config import get_settings


class YouTubeAPIError(Exception):
    """Base error for YouTube Data API failures."""


class YouTubeTransientError(YouTubeAPIError):
    """Retryable YouTube Data API error (network, timeout, 429, 5xx)."""


class YouTubeChannelNotFoundError(YouTubeAPIError):
    """Raised when a YouTube channel ID does not exist."""


class YouTubePublishError(YouTubeAPIError):
    """Definitive non-delivery failure from commentThreads.insert."""

    def __init__(self, category: str, message: str) -> None:
        super().__init__(message)
        self.category = category


class YouTubeUncertainError(YouTubeAPIError):
    """Timeout/5xx during commentThreads.insert where delivery is uncertain."""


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
    duration_seconds: int | None = None
    is_short: bool = False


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


def parse_channel_identifier(raw_input: str) -> tuple[str, str]:
    """Parse a UC... channel ID, @handle, or YouTube channel URL into ('id'|'forHandle', value)."""
    cleaned = raw_input.strip()
    if cleaned.startswith(("http://", "https://")):
        parsed = urlparse(cleaned)
        parts = [p for p in parsed.path.split("/") if p]
        if len(parts) >= 2 and parts[0] == "channel" and parts[1].startswith("UC"):
            return "id", parts[1]
        if parts and parts[0].startswith("@"):
            return "forHandle", parts[0].lstrip("@")

    if cleaned.startswith("@"):
        return "forHandle", cleaned.lstrip("@")
    if cleaned.startswith("UC") and len(cleaned) >= 12 and " " not in cleaned:
        return "id", cleaned
    return "forHandle", cleaned


async def fetch_channel_info(
    channel_identifier: str,
    client: httpx.AsyncClient | None = None,
) -> YouTubeChannelInfo:
    """Validate a public YouTube channel by ID, @handle, or URL and resolve its title."""
    param_key, param_val = parse_channel_identifier(channel_identifier)
    data = await _get_json(
        "channels",
        {"part": "snippet", param_key: param_val},
        client=client,
    )
    items = data.get("items") or []
    if not items:
        raise YouTubeChannelNotFoundError(f"YouTube channel '{channel_identifier}' not found")

    item = items[0]
    title = (item.get("snippet") or {}).get("title") or channel_identifier
    return YouTubeChannelInfo(
        youtube_channel_id=item.get("id") or param_val,
        title=title,
    )


async def check_is_youtube_short(
    youtube_video_id: str,
    *,
    title: str = "",
    description: str = "",
    duration_seconds: int | None = None,
    live_broadcast_content: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> bool:
    """Return True when the video is a YouTube Short rather than a standard upload or livestream."""
    if (live_broadcast_content or "none") in ("live", "upcoming"):
        return False
    if duration_seconds is not None and (duration_seconds <= 0 or duration_seconds > 180):
        return False

    if (
        duration_seconds is not None
        and 0 < duration_seconds <= 180
        and _VALID_VIDEO_ID_RE.fullmatch(youtube_video_id)
    ):
        settings = get_settings()
        is_prod_api = settings.youtube_api_base_url.rstrip("/").startswith(
            "https://www.googleapis.com"
        )
        if client is not None or is_prod_api:
            url = f"https://www.youtube.com/shorts/{youtube_video_id}"
            headers = {"User-Agent": "Mozilla/5.0"}
            try:
                if client is not None:
                    resp = await client.head(
                        url, headers=headers, follow_redirects=False, timeout=5.0
                    )
                else:
                    async with httpx.AsyncClient(timeout=5.0) as owned_client:
                        resp = await owned_client.head(
                            url, headers=headers, follow_redirects=False
                        )
                if resp.status_code == 200:
                    return True
                if resp.status_code in (301, 302, 303, 307, 308):
                    location = resp.headers.get("location", "").lower()
                    return "/shorts/" in location
            except httpx.HTTPError:
                pass

    return has_shorts_hashtag(title, description)


async def fetch_video_metadata(
    youtube_video_id: str,
    client: httpx.AsyncClient | None = None,
) -> YouTubeVideoMetadata | None:
    """Fetch snippet, statistics, status, and contentDetails for a YouTube video."""
    data = await _get_json(
        "videos",
        {"part": "snippet,statistics,status,contentDetails", "id": youtube_video_id},
        client=client,
    )
    items = data.get("items") or []
    if not items:
        return None

    item = items[0]
    snippet = item.get("snippet") or {}
    statistics = item.get("statistics") or {}
    status_obj = item.get("status") or {}
    content_details = item.get("contentDetails") or {}

    raw_view_count = statistics.get("viewCount")
    view_count = int(raw_view_count) if raw_view_count is not None else None

    published_raw = snippet.get("publishedAt")
    if not published_raw:
        raise YouTubeAPIError(f"Video '{youtube_video_id}' missing publishedAt")

    resolved_id = item.get("id") or youtube_video_id
    title = snippet.get("title") or ""
    description = snippet.get("description") or ""
    duration_seconds = parse_iso8601_duration_seconds(content_details.get("duration"))
    is_short = await check_is_youtube_short(
        resolved_id,
        title=title,
        description=description,
        duration_seconds=duration_seconds,
        live_broadcast_content=snippet.get("liveBroadcastContent"),
        client=client,
    )

    return YouTubeVideoMetadata(
        youtube_video_id=resolved_id,
        youtube_channel_id=snippet.get("channelId") or "",
        channel_title=snippet.get("channelTitle") or "",
        title=title,
        description=description,
        published_at=_parse_iso_datetime(published_raw),
        view_count=view_count,
        privacy_status=status_obj.get("privacyStatus") or "",
        duration_seconds=duration_seconds,
        is_short=is_short,
    )


async def _post_youtube_request(
    endpoint: str,
    access_token: str,
    body: dict,
    *,
    client: httpx.AsyncClient | None = None,
) -> dict:
    """Execute a YouTube comment write POST request and normalize API error states."""
    settings = get_settings()
    url = f"{settings.youtube_api_base_url.rstrip('/')}/{endpoint.lstrip('/')}"
    headers = {"Authorization": f"Bearer {access_token}"}
    params = {"part": "snippet"}

    try:
        if client is not None:
            response = await client.post(
                url, headers=headers, params=params, json=body, timeout=20.0
            )
        else:
            async with httpx.AsyncClient(timeout=20.0) as owned_client:
                response = await owned_client.post(url, headers=headers, params=params, json=body)
    except httpx.HTTPError as exc:
        raise YouTubeUncertainError(f"Network/timeout error during publish: {exc}") from exc

    if response.status_code >= 500:
        raise YouTubeUncertainError(
            f"YouTube server error during publish: HTTP {response.status_code}"
        )

    if response.status_code == 401:
        raise YouTubePublishError("auth_expired", "YouTube authorization expired or revoked")

    if response.status_code == 403:
        raw_text = response.text.lower()
        if "commentsdisabled" in raw_text or "disabled" in raw_text:
            raise YouTubePublishError("disabled_comments", "Comments are disabled on this video")
        if "quotaexceeded" in raw_text or "dailylimitexceeded" in raw_text:
            raise YouTubePublishError("quota_exceeded", "YouTube API quota exhausted")
        raise YouTubePublishError("forbidden", "YouTube rejected comment publish (403)")

    if response.status_code == 404:
        raise YouTubePublishError("not_found", "Comment thread was not found on YouTube")

    if response.status_code >= 400:
        raise YouTubePublishError(
            "bad_request", f"YouTube rejected comment publish: HTTP {response.status_code}"
        )

    try:
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError("Invalid JSON object")
        return data
    except (ValueError, TypeError) as exc:
        raise YouTubeUncertainError("YouTube returned an unreadable response") from exc


async def post_top_level_comment(
    access_token: str,
    youtube_video_id: str,
    text: str,
    client: httpx.AsyncClient | None = None,
) -> str:
    """Publish a top-level comment via commentThreads.insert and return its YouTube comment ID."""
    body = {
        "snippet": {
            "videoId": youtube_video_id,
            "topLevelComment": {"snippet": {"textOriginal": text}},
        }
    }
    data = await _post_youtube_request("commentThreads", access_token, body, client=client)

    try:
        comment_id = data["snippet"]["topLevelComment"]["id"]
        if not isinstance(comment_id, str) or not 0 < len(comment_id) <= 128:
            raise ValueError("Invalid comment ID")
    except (ValueError, KeyError, TypeError) as exc:
        raise YouTubeUncertainError(
            "YouTube response missing a valid top-level comment ID"
        ) from exc
    return comment_id


async def rate_video(
    access_token: str,
    youtube_video_id: str,
    rating: str = "like",
    client: httpx.AsyncClient | None = None,
) -> None:
    """Rate a YouTube video (e.g. 'like') using the connected OAuth account."""
    settings = get_settings()
    url = f"{settings.youtube_api_base_url.rstrip('/')}/videos/rate"
    headers = {"Authorization": f"Bearer {access_token}"}
    params = {"id": youtube_video_id, "rating": rating}

    try:
        if client is not None:
            response = await client.post(url, headers=headers, params=params, timeout=15.0)
        else:
            async with httpx.AsyncClient(timeout=15.0) as owned_client:
                response = await owned_client.post(url, headers=headers, params=params)
    except httpx.HTTPError as exc:
        raise YouTubeAPIError(f"Network error rating video: {exc}") from exc

    if response.status_code == 401:
        raise YouTubePublishError("auth_expired", "YouTube authorization expired or revoked")
    if response.status_code >= 400:
        raise YouTubePublishError(
            "rate_failed", f"YouTube rejected video rating: HTTP {response.status_code}"
        )


@dataclass(slots=True)
class CommentReplyInfo:
    """Normalized reply metadata from YouTube Data API."""

    youtube_reply_id: str
    author_display_name: str
    author_channel_id: str | None
    text: str
    published_at: datetime | None


def _parse_reply_item(item: dict) -> CommentReplyInfo | None:
    reply_id = str(item.get("id") or "").strip()
    snippet = item.get("snippet") or {}
    text = (snippet.get("textOriginal") or snippet.get("textDisplay") or "").strip()
    if not reply_id or not text:
        return None
    author_channel = snippet.get("authorChannelId") or {}
    return CommentReplyInfo(
        youtube_reply_id=reply_id,
        author_display_name=str(snippet.get("authorDisplayName") or "YouTube user"),
        author_channel_id=author_channel.get("value") if isinstance(author_channel, dict) else None,
        text=text,
        published_at=_parse_iso_datetime(snippet.get("publishedAt")),
    )


async def post_comment_reply(
    access_token: str,
    parent_youtube_comment_id: str,
    text: str,
    client: httpx.AsyncClient | None = None,
) -> CommentReplyInfo:
    """Publish a reply under an existing YouTube comment thread via comments.insert."""
    body = {
        "snippet": {
            "parentId": parent_youtube_comment_id,
            "textOriginal": text,
        }
    }
    data = await _post_youtube_request("comments", access_token, body, client=client)
    parsed = _parse_reply_item(data)
    if parsed is None or len(parsed.youtube_reply_id) > 128:
        raise YouTubeUncertainError("YouTube response missing a valid reply ID")
    return parsed


async def fetch_comment_replies(
    youtube_comment_ids: list[str],
    client: httpx.AsyncClient | None = None,
) -> dict[str, list[CommentReplyInfo]]:
    """Fetch replies for top-level YouTube comment IDs via commentThreads.list."""
    settings = get_settings()
    api_key = settings.youtube_api_key.strip()
    unique_ids = list(
        dict.fromkeys(cid.strip() for cid in youtube_comment_ids if cid and cid.strip())
    )
    if not api_key or not unique_ids:
        return {}

    base = settings.youtube_api_base_url.rstrip("/")
    results: dict[str, list[CommentReplyInfo]] = {}

    async def _get(url: str, params: dict[str, str | int]) -> httpx.Response:
        if client is not None:
            return await client.get(url, params=params, timeout=15.0)
        async with httpx.AsyncClient(timeout=15.0) as owned_client:
            return await owned_client.get(url, params=params)

    for i in range(0, len(unique_ids), 50):
        batch = unique_ids[i : i + 50]
        try:
            resp = await _get(
                f"{base}/commentThreads",
                {
                    "part": "snippet,replies",
                    "id": ",".join(batch),
                    "textFormat": "plainText",
                    "key": api_key,
                },
            )
        except httpx.HTTPError as exc:
            raise YouTubeTransientError(f"Network error fetching comment replies: {exc}") from exc

        if resp.status_code in (429, 500, 502, 503, 504):
            raise YouTubeTransientError(
                f"YouTube transient error fetching replies: HTTP {resp.status_code}"
            )
        if resp.status_code >= 400:
            continue

        for thread in resp.json().get("items") or []:
            thread_id = str(thread.get("id") or "").strip()
            if not thread_id:
                continue
            total_count = int(((thread.get("snippet") or {}).get("totalReplyCount")) or 0)
            raw_replies = (thread.get("replies") or {}).get("comments") or []

            # commentThreads.list caps inline replies at 5; fetch full list if needed.
            if total_count > len(raw_replies):
                try:
                    full_resp = await _get(
                        f"{base}/comments",
                        {
                            "part": "snippet",
                            "parentId": thread_id,
                            "textFormat": "plainText",
                            "maxResults": 50,
                            "key": api_key,
                        },
                    )
                    if full_resp.status_code == 200:
                        raw_replies = full_resp.json().get("items") or raw_replies
                except httpx.HTTPError:
                    pass

            parsed = [p for item in raw_replies if (p := _parse_reply_item(item)) is not None]
            if parsed:
                results[thread_id] = parsed

    return results


@dataclass(slots=True)
class InboxThreadInfo:
    """Normalized top-level viewer comment thread for a creator's own channel."""

    youtube_comment_id: str
    youtube_video_id: str
    author_display_name: str
    author_channel_id: str | None
    text: str
    like_count: int
    total_reply_count: int
    published_at: datetime | None
    replies: list[CommentReplyInfo]


@dataclass(slots=True)
class InboxVideoInfo:
    """Normalized metadata for a creator's own video shown in Comment Inbox."""

    youtube_video_id: str
    title: str
    published_at: datetime | None
    view_count: int | None
    comment_count: int | None
    duration: str | None


_ISO_DURATION_RE = re.compile(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$")
_VALID_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_SHORTS_TAG_RE = re.compile(r"(?i)(?:^|\s)#shorts?\b")


def parse_iso8601_duration_seconds(value: str | None) -> int | None:
    """Parse an ISO 8601 YouTube duration (e.g. 'PT11M42S') into total seconds."""
    if not value:
        return None
    match = _ISO_DURATION_RE.match(value.strip().upper())
    if not match:
        return None
    hours = int(match.group(1) or 0)
    minutes = int(match.group(2) or 0)
    seconds = int(match.group(3) or 0)
    return hours * 3600 + minutes * 60 + seconds


def parse_iso8601_duration(value: str | None) -> str | None:
    """Format an ISO 8601 YouTube duration (e.g. 'PT11M42S') into '11:42' or '1:02:05'."""
    total_seconds = parse_iso8601_duration_seconds(value)
    if total_seconds is None:
        return None
    hours, rem = divmod(total_seconds, 3600)
    minutes, seconds = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes}:{seconds:02d}"


def has_shorts_hashtag(title: str, description: str) -> bool:
    """Return True when title or description explicitly tags #short or #shorts."""
    return bool(_SHORTS_TAG_RE.search(f"{title}\n{description}"))


async def _youtube_authorized_get(
    path: str,
    params: dict[str, str | int],
    *,
    access_token: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> httpx.Response:
    settings = get_settings()
    base = settings.youtube_api_base_url.rstrip("/")
    headers: dict[str, str] = {}
    query = dict(params)
    if access_token:
        headers["Authorization"] = f"Bearer {access_token}"
    else:
        api_key = settings.youtube_api_key.strip()
        if not api_key:
            raise YouTubeAPIError("YOUTUBE_API_KEY is not configured")
        query["key"] = api_key

    url = f"{base}/{path.lstrip('/')}"
    try:
        if client is not None:
            resp = await client.get(url, headers=headers, params=query, timeout=15.0)
        else:
            async with httpx.AsyncClient(timeout=15.0) as owned_client:
                resp = await owned_client.get(url, headers=headers, params=query)
    except httpx.HTTPError as exc:
        raise YouTubeTransientError(f"YouTube API network error: {exc}") from exc

    if resp.status_code == 401 and access_token:
        raise YouTubePublishError("auth_expired", "YouTube authorization expired or revoked")
    if resp.status_code == 429 or resp.status_code >= 500:
        raise YouTubeTransientError(f"YouTube API temporary error: HTTP {resp.status_code}")
    if resp.status_code >= 400:
        raise YouTubeAPIError(f"YouTube API rejected request: HTTP {resp.status_code}")
    return resp


async def fetch_channel_comment_threads(
    channel_id: str,
    *,
    access_token: str | None = None,
    max_results: int = 50,
    client: httpx.AsyncClient | None = None,
) -> list[InboxThreadInfo]:
    """Fetch recent comment threads across a channel's own videos."""
    resp = await _youtube_authorized_get(
        "commentThreads",
        {
            "part": "snippet,replies",
            "allThreadsRelatedToChannelId": channel_id,
            "order": "time",
            "textFormat": "plainText",
            "maxResults": max(1, min(100, max_results)),
        },
        access_token=access_token,
        client=client,
    )

    items = resp.json().get("items") or []
    threads: list[InboxThreadInfo] = []
    for thread in items:
        snippet = thread.get("snippet") or {}
        top_comment = snippet.get("topLevelComment") or {}
        top_snippet = top_comment.get("snippet") or {}
        youtube_comment_id = str(top_comment.get("id") or thread.get("id") or "").strip()
        youtube_video_id = str(snippet.get("videoId") or top_snippet.get("videoId") or "").strip()
        text = str(top_snippet.get("textOriginal") or top_snippet.get("textDisplay") or "").strip()
        if not youtube_comment_id or not youtube_video_id or not text:
            continue

        author_channel_obj = top_snippet.get("authorChannelId") or {}
        author_channel_id = (
            author_channel_obj.get("value") if isinstance(author_channel_obj, dict) else None
        )
        # Skip the creator's own top-level comments on their own videos.
        if author_channel_id and author_channel_id == channel_id:
            continue

        published_raw = top_snippet.get("publishedAt")
        total_count = int(snippet.get("totalReplyCount") or 0)
        raw_replies = (thread.get("replies") or {}).get("comments") or []

        if total_count > len(raw_replies):
            try:
                full_resp = await _youtube_authorized_get(
                    "comments",
                    {
                        "part": "snippet",
                        "parentId": youtube_comment_id,
                        "textFormat": "plainText",
                        "maxResults": 50,
                    },
                    access_token=access_token,
                    client=client,
                )
                raw_replies = full_resp.json().get("items") or raw_replies
            except YouTubeAPIError:
                pass

        parsed_replies = [
            parsed
            for reply_item in raw_replies
            if (parsed := _parse_reply_item(reply_item)) is not None
        ]
        threads.append(
            InboxThreadInfo(
                youtube_comment_id=youtube_comment_id,
                youtube_video_id=youtube_video_id,
                author_display_name=str(top_snippet.get("authorDisplayName") or "YouTube viewer"),
                author_channel_id=author_channel_id,
                text=text,
                like_count=max(0, int(top_snippet.get("likeCount") or 0)),
                total_reply_count=max(total_count, len(parsed_replies)),
                published_at=_parse_iso_datetime(published_raw) if published_raw else None,
                replies=parsed_replies,
            )
        )
    return threads


async def fetch_videos_metadata_batch(
    youtube_video_ids: list[str],
    *,
    access_token: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> dict[str, InboxVideoInfo]:
    """Batch-fetch snippet, statistics, and duration metadata for video IDs."""
    unique_ids = list(
        dict.fromkeys(vid.strip() for vid in youtube_video_ids if vid and vid.strip())
    )
    if not unique_ids:
        return {}

    results: dict[str, InboxVideoInfo] = {}
    for i in range(0, len(unique_ids), 50):
        batch = unique_ids[i : i + 50]
        resp = await _youtube_authorized_get(
            "videos",
            {
                "part": "snippet,statistics,contentDetails",
                "id": ",".join(batch),
            },
            access_token=access_token,
            client=client,
        )
        for item in resp.json().get("items") or []:
            vid = str(item.get("id") or "").strip()
            if not vid:
                continue
            snippet = item.get("snippet") or {}
            stats = item.get("statistics") or {}
            details = item.get("contentDetails") or {}
            published_raw = snippet.get("publishedAt")
            raw_views = stats.get("viewCount")
            raw_comments = stats.get("commentCount")
            results[vid] = InboxVideoInfo(
                youtube_video_id=vid,
                title=str(snippet.get("title") or vid),
                published_at=_parse_iso_datetime(published_raw) if published_raw else None,
                view_count=int(raw_views) if raw_views is not None else None,
                comment_count=int(raw_comments) if raw_comments is not None else None,
                duration=parse_iso8601_duration(details.get("duration")),
            )
    return results
