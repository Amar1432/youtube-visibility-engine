"""Helpers for previewing a channel prompt without creating drafts."""

import re
from urllib.parse import parse_qs, urlsplit

from fastapi import HTTPException

from app.services.comment_checks import validate_context
from app.services.draft_generation import _validate_batch

_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}\Z")


def parse_video_link(value: str) -> str:
    try:
        url = urlsplit(value.strip())
        host = (url.hostname or "").lower()
        if url.scheme != "https" or url.username or url.password or url.port not in (None, 443):
            raise ValueError
        parts = [part for part in url.path.split("/") if part]
        video_id = ""
        if host in {"youtube.com", "www.youtube.com", "m.youtube.com"}:
            if url.path == "/watch":
                values = parse_qs(url.query).get("v", [])
                video_id = values[0] if len(values) == 1 else ""
            elif len(parts) == 2 and parts[0] in {"shorts", "live"}:
                video_id = parts[1]
        elif host in {"youtu.be", "www.youtu.be"} and len(parts) == 1:
            video_id = parts[0]
        if not _VIDEO_ID.fullmatch(video_id):
            raise ValueError
        return video_id
    except ValueError as exc:
        raise HTTPException(
            status_code=422, detail="Enter a valid HTTPS YouTube video link."
        ) from exc


def preview_output(
    raw: dict,
    source_text: str,
    recent_texts: list[str],
    allowed_tones: set[str] | None = None,
    allow_custom_tones: bool = False,
) -> dict:
    comments = raw.get("comments")
    if not isinstance(comments, list):
        return {"comments": [], "issues": ['Invalid output: "comments" must be a list.']}
    if not comments:
        return {
            "comments": [],
            "issues": ["The model returned no comments (insufficient context)."],
        }
    validated_context = validate_context(raw.get("context"))
    accepted, failed = _validate_batch(
        comments,
        recent_texts,
        source_text,
        allowed_tones=allowed_tones,
        allow_custom_tones=allow_custom_tones,
    )
    if validated_context is None and not accepted:
        return {"comments": [], "issues": ['Invalid output: "context" is missing or malformed.']}
    issues = [f"{tone}: {', '.join(reasons)}" for tone, reasons in failed]
    if validated_context is None:
        issues.insert(
            0,
            'Note: model omitted "context" in its JSON output; preview comments are shown.',
        )
    return {
        "comments": [
            {"tone": draft.tone, "text": draft.text, "score": draft.rank_score}
            for draft in sorted(accepted, key=lambda item: item.rank_score, reverse=True)
        ],
        "issues": issues,
    }
