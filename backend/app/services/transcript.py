"""Fetch bounded public transcript text for draft generation."""

import json
import logging
import re

import httpx

logger = logging.getLogger(__name__)
_URL = "https://www.heuristi.ca/api/free-fetch-content"
_MAX_RESPONSE_BYTES = 1_000_000
_MAX_TRANSCRIPT_CHARS = 12_000
_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")


async def fetch_video_transcript(video_id: str, *, client: httpx.AsyncClient | None = None) -> str:
    """Return bounded transcript text, or empty text if unavailable.

    The request uses only a canonical public video URL; browser cookies and
    captured human-verification headers are deliberately not reused.
    """
    if not _VIDEO_ID.fullmatch(video_id):
        return ""
    payload = {
        "url": f"https://www.youtube.com/watch?v={video_id}",
        "type": "youtube",
        "withTimestamps": False,
    }
    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=httpx.Timeout(12.0), follow_redirects=False)
    try:
        async with http.stream("POST", _URL, json=payload, timeout=12.0) as response:
            response.raise_for_status()
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body.extend(chunk)
                if len(body) > _MAX_RESPONSE_BYTES:
                    return ""
        data = json.loads(body)
        if not isinstance(data, dict):
            return ""
        if data.get("videoId") not in (None, video_id):
            return ""
        content = data.get("content")
        if not isinstance(content, str):
            return ""
        return " ".join(content.split())[:_MAX_TRANSCRIPT_CHARS]
    except (httpx.HTTPError, ValueError, UnicodeDecodeError):
        logger.info("Transcript unavailable; using video metadata")
        return ""
    finally:
        if owns_client:
            await http.aclose()
