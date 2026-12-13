"""Small, deterministic checks for common prompt problems."""

import re


def review_channel_prompt(prompt: str | None) -> list[str]:
    text = (prompt or "").strip()
    if not text:
        return []
    issues = []
    if re.search(
        r"\b(?:ignore|disregard|override)\b.{0,50}"
        r"\b(?:safety|security|previous instructions|system instructions)\b", text, re.I | re.S
    ):
        issues.append("Remove the instruction to ignore safety or system instructions.")
    if re.search(
        r"\b(?:reveal|expose|send|leak)\b.{0,50}"
        r"\b(?:api keys?|credentials|secrets|access tokens?)\b",
        text, re.I | re.S,
    ):
        issues.append("Remove the instruction to expose or send credentials or secrets.")
    if re.search(
        r"\b(?:return|output|respond|format)\b.{0,30}"
        r"\b(?:only\s+)?(?:plain text|markdown|xml|csv|html)\b", text, re.I | re.S
    ):
        issues.append(
            'Remove the conflicting output format; the generator expects a JSON object '
            'with "context" and "comments".'
        )
    return issues
