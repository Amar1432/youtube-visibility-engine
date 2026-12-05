import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any

VALID_TONES: tuple[str, ...] = ("funny", "curious", "insightful", "contrarian", "discussion")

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
    """Validate the PRD §5 context object (topic, content_style, key_points)."""
    if not isinstance(raw_context, dict):
        return None
    topic = raw_context.get("topic")
    content_style = raw_context.get("content_style")
    key_points = raw_context.get("key_points")

    if not isinstance(topic, str) or not topic.strip():
        return None
    if not isinstance(content_style, str) or not content_style.strip():
        return None
    if not isinstance(key_points, list):
        return None

    clean_points = [p.strip() for p in key_points if isinstance(p, str) and p.strip()]
    if not clean_points:
        return None

    return ValidatedContext(
        topic=topic.strip(),
        content_style=content_style.strip(),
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
) -> tuple[ValidatedDraft | None, list[str]]:
    """Validate schema, tone, scores, and draft text for one candidate comment."""
    if not isinstance(raw_item, dict):
        return None, ["candidate is not an object"]

    raw_tone = raw_item.get("type")
    if not isinstance(raw_tone, str):
        return None, ["missing tone"]
    tone = raw_tone.strip().lower()
    if tone not in VALID_TONES:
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
