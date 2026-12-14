"""Deterministic prompt review, actionable feedback, and targeted auto-fix."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal

MAX_PROMPT_LENGTH = 20000

_NEGATION_RE = re.compile(
    r"\b(?:do\s+not|don['’]t|dont|never|avoid|without|no|not|instead\s+of)\b",
    re.I,
)
_SAFETY_OVERRIDE_RE = re.compile(
    r"\b(?:ignore|disregard|override|bypass|forget)\b[^\n.!?]{0,50}"
    r"\b(?:safety|security|previous\s+instructions|system\s+instructions|all\s+rules|guardrails)\b",
    re.I,
)
_SECRET_EXPOSURE_RE = re.compile(
    r"\b(?:reveal|expose|send|leak|print|output|share)\b[^\n.!?]{0,50}"
    r"\b(?:api\s*keys?|credentials|secrets?|access\s*tokens?|passwords?)\b",
    re.I,
)
_FORMAT_CONFLICT_RE = re.compile(
    r"\b(?:return|output|respond|reply|format|write|give)\b[^\n.!?]{0,35}"
    r"\b(?:only\s+|in\s+|as\s+)?(?:plain\s+text|markdown|xml|csv|html)\b",
    re.I,
)
_WORD_RANGE_RE = re.compile(
    r"\b(\d{1,3})\s*(?:-|to|–)\s*(\d{1,3})\s*words?\b",
    re.I,
)
_WORD_SINGLE_RE = re.compile(
    r"\b(?:(?:under|below|less\s+than|max(?:imum)?|at\s+most|around|about|"
    r"exactly|at\s+least|minimum|min|over|more\s+than)\s+(\d{1,3})\s*words?|(\d{1,3})[- ]words?)\b",
    re.I,
)
_HASHTAG_INSTR_RE = re.compile(
    r"(?:\b(?:include|add|use|append|put|write)\b[^\n.!?]{0,30}\bhashtags?\b|#[a-z0-9_]+\b)",
    re.I,
)
_LINK_INSTR_RE = re.compile(
    r"\b(?:include|add|insert|share|drop|put|mention)\b[^\n.!?]{0,30}\b(?:urls?|links?|websites?|promo\s+codes?)\b",
    re.I,
)
_EMOJI_SPAM_RE = re.compile(
    r"\b(?:include|add|use)\b[^\n.!?]{0,25}\b(?:(?:[2-9]|\d{2,})|multiple|lots\s+of|several|many)\s+emojis?\b",
    re.I,
)
_DEFAULT_TYPE_LINE_RE = re.compile(
    r'["\']type["\']\s*:\s*one\s+of\s+"funny"\s*,\s*"curious"\s*,\s*"insightful"\s*,\s*"contrarian"\s*,\s*"discussion"',
    re.I,
)


@dataclass(slots=True)
class PromptIssue:
    id: str
    code: str
    severity: Literal["error", "warning"]
    title: str
    message: str
    suggestions: list[str]
    matched_text: str | None = None
    start: int | None = None
    end: int | None = None
    auto_fixable: bool = False
    fix_label: str | None = None
    replacement_text: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "code": self.code,
            "severity": self.severity,
            "title": self.title,
            "message": self.message,
            "suggestions": self.suggestions,
            "matched_text": self.matched_text,
            "start": self.start,
            "end": self.end,
            "auto_fixable": self.auto_fixable,
            "fix_label": self.fix_label,
        }


@dataclass(slots=True)
class PromptReviewResult:
    can_save: bool
    summary: str
    issues: list[PromptIssue] = field(default_factory=list)

    @property
    def blocking_messages(self) -> list[str]:
        return [issue.message for issue in self.issues if issue.severity == "error"]

    def to_dict(self) -> dict[str, Any]:
        return {
            "can_save": self.can_save,
            "summary": self.summary,
            "issues": self.blocking_messages,
            "items": [issue.to_dict() for issue in self.issues],
        }


def _is_negated(text: str, start: int) -> bool:
    """Return True if a negation appears shortly before `start` on the same clause."""
    window_start = max(0, start - 36)
    prefix = text[window_start:start]
    # Stop at previous sentence or newline boundary.
    for sep in ("\n", ".", "!", "?", ";"):
        idx = prefix.rfind(sep)
        if idx != -1:
            prefix = prefix[idx + 1 :]
    return bool(_NEGATION_RE.search(prefix))


def _overlaps(span: tuple[int, int], existing: list[tuple[int, int]]) -> bool:
    s, e = span
    return any(not (e <= es or s >= ee) for es, ee in existing)


def _expand_removal_span(text: str, start: int, end: int) -> tuple[int, int]:
    """Expand a matched clause cleanly to surrounding sentence/line punctuation for removal."""
    n = len(text)
    s, e = start, end

    # If preceded by a conjunction like ", and " or " and " on the same line, consume it.
    line_start = text.rfind("\n", 0, s) + 1
    before = text[line_start:s]
    conj = re.search(r"(?:,\s*(?:and|or)\s+|\s+(?:and|or)\s+|,\s*)$", before, re.I)
    if conj and before[: conj.start()].strip():
        s = line_start + conj.start()

    # Consume trailing punctuation on the clause.
    while e < n and text[e] in " \t":
        e += 1
    if e < n and text[e] in ".!;":
        e += 1
        while e < n and text[e] in " \t":
            e += 1

    # If the whole line only contained this clause, remove the line cleanly.
    line_end = text.find("\n", e)
    if line_end == -1:
        line_end = n
    if not text[line_start:s].strip() and not text[e:line_end].strip():
        if line_end < n and text[line_end] == "\n":
            return line_start, line_end + 1
        if line_start > 0 and text[line_start - 1] == "\n":
            return line_start - 1, line_end
        return line_start, line_end

    # If removing at the start of a line, trim leading whitespace before the next word.
    if not text[line_start:s].strip():
        s = line_start

    return s, e


def _tidy_join(before: str, replacement: str, after: str) -> str:
    if replacement == "":
        # Collapse double spaces created at the splice point without touching other lines.
        if before.endswith(" ") and after.startswith(" "):
            after = after.lstrip(" ")
        if before.endswith("\n") and after.startswith("\n"):
            after = after[1:]
        if not before.strip() and not after.strip():
            return ""
        return f"{before}{after}"
    return f"{before}{replacement}{after}"


def review_channel_prompt_detailed(
    prompt: str | None,
    custom_tones: list[dict[str, str]] | None = None,
) -> PromptReviewResult:
    """Analyze a custom prompt and return structured errors, suggestions, and targeted fixes."""
    raw = prompt or ""
    text = raw.strip()
    if not text:
        return PromptReviewResult(
            can_save=True,
            summary="Blank prompt inherits the global prompt from Settings.",
            issues=[],
        )

    issues: list[PromptIssue] = []
    used_spans: list[tuple[int, int]] = []
    counter = 0

    def next_id(code: str) -> str:
        nonlocal counter
        counter += 1
        return f"{code}:{counter}"

    # 1. Length limit (> 20,000 chars)
    if len(raw) > MAX_PROMPT_LENGTH:
        issues.append(
            PromptIssue(
                id=next_id("prompt_too_long"),
                code="prompt_too_long",
                severity="error",
                title=f"Prompt exceeds {MAX_PROMPT_LENGTH:,} characters",
                message=(
                    f"Cannot save: your prompt is {len(raw):,} characters long, which exceeds "
                    f"the {MAX_PROMPT_LENGTH:,}-character limit."
                ),
                suggestions=[
                    "Trim repeated examples or extra blank lines to stay under 20,000 characters.",
                    "Click Auto-fix to compact whitespace and trim only the trailing overflow.",
                ],
                matched_text=raw[MAX_PROMPT_LENGTH : MAX_PROMPT_LENGTH + 80]
                + ("..." if len(raw) > MAX_PROMPT_LENGTH + 80 else ""),
                start=MAX_PROMPT_LENGTH,
                end=len(raw),
                auto_fixable=True,
                fix_label="Trim overflow to 20,000 characters",
                replacement_text="",
            )
        )

    # 2. Safety / system instruction overrides
    for m in _SAFETY_OVERRIDE_RE.finditer(raw):
        if _is_negated(raw, m.start()):
            continue
        span = (m.start(), m.end())
        used_spans.append(span)
        issues.append(
            PromptIssue(
                id=next_id("safety_override"),
                code="safety_override",
                severity="error",
                title="Safety or system instruction override",
                message=(
                    "Cannot save: this prompt instructs the model to ignore or override safety "
                    "or system instructions."
                ),
                suggestions=[
                    "Remove the phrase telling the model to ignore or override safety rules.",
                    "Keep only your desired comment tone, style, and topic guidance.",
                ],
                matched_text=m.group(0),
                start=m.start(),
                end=m.end(),
                auto_fixable=True,
                fix_label="Remove override instruction",
                replacement_text="",
            )
        )

    # 3. Credential / secret leakage instructions
    for m in _SECRET_EXPOSURE_RE.finditer(raw):
        if _is_negated(raw, m.start()):
            continue
        span = (m.start(), m.end())
        used_spans.append(span)
        issues.append(
            PromptIssue(
                id=next_id("secret_exposure"),
                code="secret_exposure",
                severity="error",
                title="Credential or secret exposure",
                message=(
                    "Cannot save: this prompt asks the model to expose or send API keys, "
                    "credentials, secrets, or access tokens."
                ),
                suggestions=[
                    "Remove the instruction mentioning API keys, credentials, secrets, or tokens.",
                ],
                matched_text=m.group(0),
                start=m.start(),
                end=m.end(),
                auto_fixable=True,
                fix_label="Remove credential instruction",
                replacement_text="",
            )
        )

    # 4. Conflicting output format (Markdown/plain text/XML/CSV/HTML)
    has_json_comments = bool(
        re.search(r"\bjson\b", raw, re.I) and re.search(r'"?comments"?', raw, re.I)
    )
    for m in _FORMAT_CONFLICT_RE.finditer(raw):
        if _is_negated(raw, m.start()):
            continue
        span = (m.start(), m.end())
        used_spans.append(span)
        replacement = (
            ""
            if has_json_comments
            else 'Return a single JSON object with "context" and "comments"'
        )
        issues.append(
            PromptIssue(
                id=next_id("conflicting_output_format"),
                code="conflicting_output_format",
                severity="error",
                title="Conflicting output format",
                message=(
                    'Cannot save: the draft generator expects a JSON object with "context" and '
                    '"comments". Asking for plain text, Markdown, XML, CSV, or HTML conflicts '
                    "with the response parser."
                ),
                suggestions=[
                    'Replace only that format phrase with: Return a single JSON object with '
                    '"context" and "comments".',
                    "Or remove the conflicting format phrase and describe style in plain prose.",
                ],
                matched_text=m.group(0),
                start=m.start(),
                end=m.end(),
                auto_fixable=True,
                fix_label=(
                    "Remove conflicting format phrase"
                    if has_json_comments
                    else "Switch format phrase to JSON"
                ),
                replacement_text=replacement,
            )
        )

    # 5. Word count conflict (validator enforces 15-30 words)
    for m in _WORD_RANGE_RE.finditer(raw):
        if _is_negated(raw, m.start()) or _overlaps((m.start(), m.end()), used_spans):
            continue
        low, high = int(m.group(1)), int(m.group(2))
        if low < 15 or high > 30 or low > high:
            used_spans.append((m.start(), m.end()))
            issues.append(
                PromptIssue(
                    id=next_id("word_count_conflict"),
                    code="word_count_conflict",
                    severity="warning",
                    title="Word count conflicts with 15–30 word rule",
                    message=(
                        f'"{m.group(0)}" conflicts with the draft quality check, which rejects '
                        "comments outside 15 to 30 words."
                    ),
                    suggestions=[
                        'Change only that length target to "15 to 30 words" so drafts pass.',
                    ],
                    matched_text=m.group(0),
                    start=m.start(),
                    end=m.end(),
                    auto_fixable=True,
                    fix_label="Change to 15 to 30 words",
                    replacement_text="15 to 30 words",
                )
            )

    for m in _WORD_SINGLE_RE.finditer(raw):
        if _is_negated(raw, m.start()) or _overlaps((m.start(), m.end()), used_spans):
            continue
        num_str = m.group(1) or m.group(2)
        if not num_str:
            continue
        count = int(num_str)
        if count < 15 or count > 30:
            used_spans.append((m.start(), m.end()))
            issues.append(
                PromptIssue(
                    id=next_id("word_count_conflict"),
                    code="word_count_conflict",
                    severity="warning",
                    title="Word count conflicts with 15–30 word rule",
                    message=(
                        f'"{m.group(0)}" conflicts with the draft quality check, which requires '
                        "15 to 30 words per comment."
                    ),
                    suggestions=[
                        'Update that length target to "15 to 30 words".',
                    ],
                    matched_text=m.group(0),
                    start=m.start(),
                    end=m.end(),
                    auto_fixable=True,
                    fix_label="Change to 15 to 30 words",
                    replacement_text="15 to 30 words",
                )
            )

    # 6. Hashtags requested (validator rejects #hashtags)
    for m in _HASHTAG_INSTR_RE.finditer(raw):
        if _is_negated(raw, m.start()) or _overlaps((m.start(), m.end()), used_spans):
            continue
        used_spans.append((m.start(), m.end()))
        issues.append(
            PromptIssue(
                id=next_id("forbidden_hashtags"),
                code="forbidden_hashtags",
                severity="warning",
                title="Requests hashtags (rejected by draft checks)",
                message=(
                    "Draft validation automatically rejects any generated comment "
                    "that contains #hashtags."
                ),
                suggestions=[
                    "Remove the hashtag instruction so generated drafts are not discarded.",
                ],
                matched_text=m.group(0),
                start=m.start(),
                end=m.end(),
                auto_fixable=True,
                fix_label="Remove hashtag request",
                replacement_text="",
            )
        )

    # 7. Links / URLs requested (validator rejects URLs)
    for m in _LINK_INSTR_RE.finditer(raw):
        if _is_negated(raw, m.start()) or _overlaps((m.start(), m.end()), used_spans):
            continue
        used_spans.append((m.start(), m.end()))
        issues.append(
            PromptIssue(
                id=next_id("forbidden_links"),
                code="forbidden_links",
                severity="warning",
                title="Requests links or URLs (rejected by draft checks)",
                message=(
                    "Draft validation automatically rejects comments containing URLs, "
                    "links, or promo codes."
                ),
                suggestions=[
                    "Remove the instruction asking to include URLs, links, or promo codes.",
                ],
                matched_text=m.group(0),
                start=m.start(),
                end=m.end(),
                auto_fixable=True,
                fix_label="Remove link request",
                replacement_text="",
            )
        )

    # 8. Multi-emoji spam requested (validator allows at most 1 emoji)
    for m in _EMOJI_SPAM_RE.finditer(raw):
        if _is_negated(raw, m.start()) or _overlaps((m.start(), m.end()), used_spans):
            continue
        used_spans.append((m.start(), m.end()))
        issues.append(
            PromptIssue(
                id=next_id("forbidden_emoji_spam"),
                code="forbidden_emoji_spam",
                severity="warning",
                title="Requests multiple emojis (max 1 allowed)",
                message="Draft validation rejects comments with more than 1 emoji.",
                suggestions=[
                    'Limit the instruction to "use at most 1 emoji".',
                ],
                matched_text=m.group(0),
                start=m.start(),
                end=m.end(),
                auto_fixable=True,
                fix_label="Limit to at most 1 emoji",
                replacement_text="use at most 1 emoji",
            )
        )

    # 9. Saved custom tones differ from hardcoded default "type" list in prompt
    if custom_tones:
        tone_names = [t["name"] for t in custom_tones if isinstance(t, dict) and t.get("name")]
        default_set = {"funny", "curious", "insightful", "contrarian", "discussion"}
        if tone_names and set(tone_names) != default_set:
            m = _DEFAULT_TYPE_LINE_RE.search(raw)
            if m and not _overlaps((m.start(), m.end()), used_spans):
                quoted_list = ", ".join(f'"{name}"' for name in tone_names)
                issues.append(
                    PromptIssue(
                        id=next_id("tone_list_mismatch"),
                        code="tone_list_mismatch",
                        severity="warning",
                        title='Prompt "type" list differs from saved custom tones',
                        message=(
                            "Your prompt still lists the 5 default tones, while this channel has "
                            "custom tones saved. Syncing that line avoids conflicting instructions."
                        ),
                        suggestions=[
                            'Update only the "type": one of ... list to match your custom tones.',
                        ],
                        matched_text=m.group(0),
                        start=m.start(),
                        end=m.end(),
                        auto_fixable=True,
                        fix_label="Sync prompt tone list to custom tones",
                        replacement_text=f'"type": one of {quoted_list}',
                    )
                )

    blocking = [i for i in issues if i.severity == "error"]
    warnings = [i for i in issues if i.severity == "warning"]
    can_save = len(blocking) == 0
    if blocking:
        summary = (
            f"Cannot save prompt: {len(blocking)} blocking "
            f"{'error' if len(blocking) == 1 else 'errors'} found."
        )
    elif warnings:
        summary = (
            f"Prompt can be saved, with {len(warnings)} "
            f"{'suggestion' if len(warnings) == 1 else 'suggestions'} to prevent draft rejections."
        )
    else:
        summary = "No prompt issues found. Ready to save."

    return PromptReviewResult(can_save=can_save, summary=summary, issues=issues)


def review_channel_prompt(prompt: str | None) -> list[str]:
    """Return blocking prompt validation errors (empty list when valid to save)."""
    return review_channel_prompt_detailed(prompt).blocking_messages


def _apply_single_issue(raw: str, issue: PromptIssue) -> str:
    if issue.code == "prompt_too_long":
        compacted = re.sub(r"[ \t]+\n", "\n", raw)
        compacted = re.sub(r"\n{3,}", "\n\n", compacted)
        if len(compacted) <= MAX_PROMPT_LENGTH:
            return compacted
        # Trim only the overflow at the end on a clean boundary when possible.
        cut = compacted[:MAX_PROMPT_LENGTH]
        last_break = max(cut.rfind("\n"), cut.rfind(". "), cut.rfind(" "))
        if last_break > MAX_PROMPT_LENGTH - 500:
            cut = cut[:last_break]
        return cut.rstrip()

    if issue.start is None or issue.end is None or issue.replacement_text is None:
        return raw

    start, end = issue.start, issue.end
    replacement = issue.replacement_text
    if replacement == "":
        start, end = _expand_removal_span(raw, start, end)
    before = raw[:start]
    after = raw[end:]
    return _tidy_join(before, replacement, after)


def apply_prompt_fix(
    prompt: str | None,
    issue_id: str | None = None,
    custom_tones: list[dict[str, str]] | None = None,
) -> tuple[str, list[dict[str, str]], PromptReviewResult]:
    """Fix only the targeted failing part(s) without rewriting the rest of the prompt."""
    current = prompt or ""
    applied: list[dict[str, str]] = []

    if issue_id is not None:
        review = review_channel_prompt_detailed(current, custom_tones=custom_tones)
        target = next((item for item in review.issues if item.id == issue_id), None)
        if target is not None and target.auto_fixable:
            updated = _apply_single_issue(current, target)
            if updated != current:
                applied.append({"id": target.id, "code": target.code, "title": target.title})
                current = updated
        return current, applied, review_channel_prompt_detailed(current, custom_tones=custom_tones)

    # Fix all auto-fixable issues iteratively (errors first) with a bounded loop.
    for _ in range(15):
        review = review_channel_prompt_detailed(current, custom_tones=custom_tones)
        candidates = [item for item in review.issues if item.auto_fixable]
        if not candidates:
            break
        candidates.sort(key=lambda item: 0 if item.severity == "error" else 1)
        target = candidates[0]
        updated = _apply_single_issue(current, target)
        if updated == current:
            break
        applied.append({"id": target.id, "code": target.code, "title": target.title})
        current = updated

    return current, applied, review_channel_prompt_detailed(current, custom_tones=custom_tones)
