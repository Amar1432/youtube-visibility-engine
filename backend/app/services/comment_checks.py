import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any

VALID_TONES: tuple[str, ...] = ("funny", "curious", "insightful", "contrarian", "discussion")
DEFAULT_TONE_DEFINITIONS: tuple[dict[str, str], ...] = (
    {"name": "funny", "description": "light joke specific to the topic"},
    {"name": "curious", "description": "one concrete follow-up question"},
    {"name": "insightful", "description": "thoughtful implication from the source material"},
    {"name": "contrarian", "description": "respectful tradeoff or alternative explanation"},
    {
        "name": "discussion",
        "description": "invite others to share a relevant experience or perspective",
    },
)

_TONE_NAME_RE = re.compile(r"[a-z0-9][a-z0-9 _-]{0,31}")
_SCHEMA_FIELD_NAMES = frozenset(
    {
        "context",
        "topic",
        "content_style",
        "key_points",
        "comments",
        "type",
        "text",
        "relevance",
        "originality",
        "engagement",
        "naturalness",
    }
)
_TYPE_ONE_OF_RE = re.compile(
    r'["\']?type["\']?\s*:\s*(?:one\s+of\s+)?([^\n.]+)',
    re.I,
)
_QUOTED_TOKEN_RE = re.compile(r'["\']([a-zA-Z0-9][a-zA-Z0-9 _-]{0,31})["\']')
_BULLET_TONE_RE = re.compile(
    r'^\s*[-*•]\s*["\']([a-zA-Z0-9][a-zA-Z0-9 _-]{0,31})["\']\s*:',
    re.M,
)


def normalize_tone_name(raw: str) -> str:
    """Normalize a tone label for storage and matching."""
    return re.sub(r"\s+", " ", raw.strip()).lower()


def is_valid_tone_name(tone: str) -> bool:
    """Return True when normalized tone fits Comment.tone (1-32 safe chars)."""
    return bool(_TONE_NAME_RE.fullmatch(tone))


def normalize_custom_tones(raw_tones: Sequence[Any] | None) -> list[dict[str, str]] | None:
    """Validate and normalize custom tone definitions; None/empty resets to inheritance."""
    if not raw_tones:
        return None
    normalized: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in raw_tones:
        if isinstance(item, dict):
            raw_name = item.get("name", "")
            raw_desc = item.get("description", "")
        else:
            raw_name = getattr(item, "name", "")
            raw_desc = getattr(item, "description", "")
        name = normalize_tone_name(str(raw_name))
        if not is_valid_tone_name(name):
            raise ValueError(
                f"Invalid tone name '{raw_name}'. Use 1–32 letters, numbers, "
                "spaces, hyphens, or underscores."
            )
        if name in seen:
            raise ValueError(f"Duplicate tone name '{name}'. Each tone must be unique.")
        seen.add(name)
        desc = " ".join(str(raw_desc or "").split())[:300]
        normalized.append({"name": name, "description": desc})
    if len(normalized) > 10:
        raise ValueError("You can configure up to 10 custom tones.")
    return normalized


def extract_prompt_tones(prompt: str | None) -> list[str]:
    """Extract explicitly declared tone names from a custom generation prompt."""
    text = (prompt or "").strip()
    if not text:
        return []
    found: list[str] = []
    seen: set[str] = set()

    def _add(candidate: str) -> None:
        tone = normalize_tone_name(candidate)
        if tone in _SCHEMA_FIELD_NAMES or not is_valid_tone_name(tone) or tone in seen:
            return
        seen.add(tone)
        found.append(tone)

    for match in _TYPE_ONE_OF_RE.finditer(text):
        for token in _QUOTED_TOKEN_RE.findall(match.group(1)):
            _add(token)

    for match in _BULLET_TONE_RE.finditer(text):
        _add(match.group(1))

    return found


def resolve_tone_validation(
    custom_tones: Sequence[dict[str, str]] | None,
    custom_prompt: str | None = None,
) -> tuple[set[str] | None, bool]:
    """Resolve (allowed_tones, allow_custom_tones) for draft validation."""
    if custom_tones:
        names = {
            normalize_tone_name(t["name"])
            for t in custom_tones
            if isinstance(t, dict) and t.get("name")
        }
        names = {n for n in names if is_valid_tone_name(n)}
        if names:
            return names, False

    if custom_prompt and custom_prompt.strip():
        prompt_tones = extract_prompt_tones(custom_prompt)
        if prompt_tones:
            return set(prompt_tones), False
        return None, True

    return set(VALID_TONES), False

_URL_RE = re.compile(r"(https?://|www\.|\b[a-z0-9-]+\.(?:com|org|net|io|co|ai|tv|me|ly)\b)", re.I)
_HASHTAG_RE = re.compile(r"#\w+")
_TIMESTAMP_RE = re.compile(r"\b\d{1,2}:\d{2}\b")
_EMOJI_RE = re.compile(
    "["
    "\U0001f300-\U0001f5ff"
    "\U0001f600-\U0001f64f"
    "\U0001f680-\U0001f6ff"
    "\U0001f900-\U0001f9ff"
    "\U0001fa70-\U0001faff"
    "\u2600-\u26ff"
    "\u2700-\u27bf"
    "]"
)
_NON_ALNUM_RE = re.compile(r"[^a-z0-9\u0900-\u097f\s]+")

_GENERIC_PRAISE_PHRASES = (
    "great video",
    "awesome video",
    "nice video",
    "good video",
    "love this video",
    "loved this video",
    "thanks for sharing",
    "thank you for sharing",
    "keep up the good work",
    "amazing content",
    "great content",
    "super helpful",
)

_PROMO_PHRASES = (
    "check out my",
    "subscribe to my",
    "link in bio",
    "dm me",
    "buy now",
    "promo code",
    "discount code",
    "use my code",
)

_WATCH_CLAIM_PHRASES = (
    "watched the whole",
    "watching this video",
    "at the end of the video",
    "loved the part where",
    "when you said",
    "favorite part was",
)


@dataclass(slots=True)
class ValidatedContext:
    topic: str
    content_style: str
    key_points: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "topic": self.topic,
            "content_style": self.content_style,
            "key_points": self.key_points,
        }


@dataclass(slots=True)
class ValidatedDraft:
    tone: str
    text: str
    relevance: int
    originality: int
    engagement: int
    naturalness: int
    rank_score: int


def compute_rank_score(relevance: int, originality: int, engagement: int, naturalness: int) -> int:
    """Compute the rounded arithmetic mean of the four component scores."""
    return round((relevance + originality + engagement + naturalness) / 4)


def normalize_text(text: str) -> str:
    """Normalize case, punctuation, and whitespace for repetition checks."""
    lowered = text.lower().strip()
    cleaned = _NON_ALNUM_RE.sub(" ", lowered)
    return " ".join(cleaned.split())


def opening_phrase(normalized: str, word_count: int = 4) -> str:
    """Extract normalized opening phrase."""
    words = normalized.split()
    return " ".join(words[:word_count]) if len(words) >= word_count else normalized


def extract_questions(text: str) -> list[str]:
    """Extract normalized question clauses from text."""
    parts = re.split(r"(?<=[?!.])\s+", text.strip())
    questions = []
    for part in parts:
        if "?" in part:
            norm = normalize_text(part)
            if norm:
                questions.append(norm)
    return questions


def validate_context(raw_context: Any) -> ValidatedContext | None:
    """Validate or coerce the PRD §5 context object (topic, content_style, key_points)."""
    if isinstance(raw_context, str):
        summary = " ".join(raw_context.split())
        if not summary:
            return None
        return ValidatedContext(
            topic=summary[:200],
            content_style="Video",
            key_points=[summary[:300]],
        )

    if not isinstance(raw_context, dict):
        return None
    raw_topic = (
        raw_context.get("topic") or raw_context.get("summary") or raw_context.get("subject")
    )
    if not isinstance(raw_topic, str) or not raw_topic.strip():
        return None
    topic = " ".join(raw_topic.split())

    raw_style = (
        raw_context.get("content_style")
        or raw_context.get("style")
        or raw_context.get("format")
    )
    content_style = (
        " ".join(raw_style.split()) if isinstance(raw_style, str) and raw_style.strip() else "Video"
    )

    raw_points = raw_context.get("key_points")
    clean_points: list[str] = []
    if isinstance(raw_points, list):
        clean_points = [
            " ".join(p.split()) for p in raw_points if isinstance(p, str) and p.strip()
        ]
    elif isinstance(raw_points, str) and raw_points.strip():
        clean_points = [" ".join(raw_points.split())]

    if not clean_points:
        clean_points = [topic]

    return ValidatedContext(
        topic=topic,
        content_style=content_style,
        key_points=clean_points,
    )


def _is_valid_score(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 100


def check_draft_text(
    text: str,
    existing_texts: list[str],
    source_metadata_text: str = "",
) -> list[str]:
    """Run word, content, and repetition checks on draft text. Returns list of failure reasons."""
    reasons: list[str] = []
    clean = " ".join(text.split())
    words = clean.split()
    if len(words) < 15 or len(words) > 30:
        reasons.append(f"word count {len(words)} outside 15-30")

    if _URL_RE.search(clean):
        reasons.append("contains URL or link")

    if _HASHTAG_RE.search(clean):
        reasons.append("contains hashtag")

    if len(_EMOJI_RE.findall(clean)) > 1:
        reasons.append("contains emoji spam")

    lowered = clean.lower()
    if any(phrase in lowered for phrase in _GENERIC_PRAISE_PHRASES):
        reasons.append("contains generic praise")

    if any(phrase in lowered for phrase in _PROMO_PHRASES):
        reasons.append("contains promotional phrasing")

    if any(phrase in lowered for phrase in _WATCH_CLAIM_PHRASES):
        reasons.append("claims watching or quotes absent from metadata")

    for ts in _TIMESTAMP_RE.findall(clean):
        if ts not in source_metadata_text:
            reasons.append("contains ungrounded timestamp")
            break

    norm = normalize_text(clean)
    opening = opening_phrase(norm)
    questions = extract_questions(clean)

    for other in existing_texts:
        other_norm = normalize_text(other)
        if not other_norm:
            continue
        if norm == other_norm:
            reasons.append("exact duplicate")
            break
        if opening and opening == opening_phrase(other_norm):
            reasons.append("repeated opening phrase")
            break
        if SequenceMatcher(None, norm, other_norm).ratio() > 0.80:
            reasons.append("near-duplicate (>80% similarity)")
            break
        other_questions = extract_questions(other)
        if questions and other_questions:
            if any(
                q == oq or SequenceMatcher(None, q, oq).ratio() > 0.80
                for q in questions
                for oq in other_questions
            ):
                reasons.append("repeated question")
                break

    return reasons


def validate_candidate(
    raw_item: Any,
    existing_texts: list[str],
    source_metadata_text: str = "",
    allowed_tones: Collection[str] | None = None,
    allow_custom_tones: bool = False,
) -> tuple[ValidatedDraft | None, list[str]]:
    """Validate schema, tone, scores, and draft text for one candidate comment."""
    if not isinstance(raw_item, dict):
        return None, ["candidate is not an object"]

    raw_tone = raw_item.get("type")
    if not isinstance(raw_tone, str) or not raw_tone.strip():
        raw_tone = raw_item.get("tone")
    if not isinstance(raw_tone, str):
        return None, ["missing tone"]
    tone = normalize_tone_name(raw_tone)
    if not is_valid_tone_name(tone):
        return None, [f"invalid tone '{tone}'"]
    if allowed_tones is not None:
        normalized_allowed = {normalize_tone_name(t) for t in allowed_tones}
        if tone not in normalized_allowed:
            return None, [f"invalid tone '{tone}'"]
    elif not allow_custom_tones and tone not in VALID_TONES:
        return None, [f"invalid tone '{tone}'"]

    raw_text = raw_item.get("text")
    if not isinstance(raw_text, str) or not raw_text.strip():
        return None, ["missing text"]
    text = " ".join(raw_text.split())

    scores: dict[str, int] = {}
    for field in ("relevance", "originality", "engagement", "naturalness"):
        val = raw_item.get(field)
        if not _is_valid_score(val):
            return None, [f"invalid {field} score"]
        scores[field] = val

    reasons = check_draft_text(
        text,
        existing_texts=existing_texts,
        source_metadata_text=source_metadata_text,
    )
    if reasons:
        return None, reasons

    rank_score = compute_rank_score(
        scores["relevance"],
        scores["originality"],
        scores["engagement"],
        scores["naturalness"],
    )
    return (
        ValidatedDraft(
            tone=tone,
            text=text,
            relevance=scores["relevance"],
            originality=scores["originality"],
            engagement=scores["engagement"],
            naturalness=scores["naturalness"],
            rank_score=rank_score,
        ),
        [],
    )
