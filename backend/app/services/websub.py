import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta
from typing import Literal
from xml.etree.ElementTree import ParseError

import httpx
from defusedxml import ElementTree as DefusedET
from defusedxml.common import DefusedXmlException

from app.config import get_settings

ATOM_NS = "http://www.w3.org/2005/Atom"
YT_NS = "http://www.youtube.com/xml/schemas/2015"

_SUPPORTED_HASHES = {
    "sha1": hashlib.sha1,
    "sha256": hashlib.sha256,
    "sha512": hashlib.sha512,
}


class WebSubError(Exception):
    """Raised when a WebSub hub request or payload fails."""


def build_topic_url(youtube_channel_id: str) -> str:
    """Return the YouTube Atom feed topic URL for a channel."""
    return f"https://www.youtube.com/xml/feeds/videos.xml?channel_id={youtube_channel_id}"


def build_callback_url() -> str:
    """Return the public HTTPS callback URL for WebSub deliveries."""
    settings = get_settings()
    return f"{settings.public_base_url.rstrip('/')}/webhook"


def generate_hub_secret() -> str:
    """Generate a random per-subscription WebSub HMAC secret."""
    return secrets.token_hex(32)


def compute_renewal_times(
    lease_seconds: int,
    now: datetime | None = None,
) -> tuple[datetime, datetime]:
    """Compute (lease_expires_at, next_renewal_at) scheduling earlier renewal for short leases."""
    current = now or datetime.now(UTC)
    bounded_lease = max(1, lease_seconds)
    expires_at = current + timedelta(seconds=bounded_lease)
    lead_seconds = min(12 * 3600, max(1, int(bounded_lease * 0.2)))
    renewal_at = expires_at - timedelta(seconds=lead_seconds)
    if renewal_at <= current:
        renewal_at = current + timedelta(seconds=max(1, bounded_lease // 2))
    return expires_at, renewal_at


async def request_hub_subscription(
    topic_url: str,
    mode: Literal["subscribe", "unsubscribe"],
    hub_secret: str | None = None,
    lease_seconds: int | None = None,
    client: httpx.AsyncClient | None = None,
) -> None:
    """Send a WebSub subscribe or unsubscribe request to the hub."""
    settings = get_settings()
    form_data: dict[str, str] = {
        "hub.callback": build_callback_url(),
        "hub.topic": topic_url,
        "hub.mode": mode,
        "hub.verify": "async",
    }
    if mode == "subscribe":
        form_data["hub.lease_seconds"] = str(lease_seconds or settings.websub_lease_seconds)
        if hub_secret:
            form_data["hub.secret"] = hub_secret

    try:
        if client is not None:
            response = await client.post(settings.websub_hub_url, data=form_data, timeout=15.0)
        else:
            async with httpx.AsyncClient(timeout=15.0) as owned_client:
                response = await owned_client.post(settings.websub_hub_url, data=form_data)
    except httpx.HTTPError as exc:
        raise WebSubError("WebSub hub network error") from exc

    if response.status_code >= 300:
        raise WebSubError(f"WebSub hub rejected {mode}: HTTP {response.status_code}")


def verify_hub_signature(body: bytes, signature_header: str | None, secret: str) -> bool:
    """Verify X-Hub-Signature against raw request body using constant-time comparison."""
    if not signature_header or "=" not in signature_header:
        return False

    algo, digest = signature_header.split("=", 1)
    hash_fn = _SUPPORTED_HASHES.get(algo.strip().lower())
    if hash_fn is None:
        return False

    expected = hmac.new(secret.encode("utf-8"), body, hash_fn).hexdigest()
    return hmac.compare_digest(expected, digest.strip().lower())


def parse_atom_delivery(xml_bytes: bytes) -> tuple[str | None, list[tuple[str, str]]]:
    """Extract the optional self topic and unique (channel_id, video_id) pairs."""
    try:
        root = DefusedET.fromstring(xml_bytes)
    except (DefusedXmlException, ParseError, ValueError) as exc:
        raise WebSubError(f"Invalid Atom XML payload: {exc}") from exc

    if root.tag != f"{{{ATOM_NS}}}feed":
        raise WebSubError("Unexpected XML root element; expected Atom feed")

    topics = [
        link.get("href") for link in root.findall(f"{{{ATOM_NS}}}link") if link.get("rel") == "self"
    ]
    if len(topics) > 1 or topics == [None]:
        raise WebSubError("Invalid Atom self topic")

    entries: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for entry in root.findall(f"{{{ATOM_NS}}}entry"):
        channel_el = entry.find(f"{{{YT_NS}}}channelId")
        video_el = entry.find(f"{{{YT_NS}}}videoId")
        if channel_el is None or video_el is None:
            continue
        channel_id = (channel_el.text or "").strip()
        video_id = (video_el.text or "").strip()
        if not (0 < len(channel_id) <= 64 and 0 < len(video_id) <= 32):
            continue
        pair = (channel_id, video_id)
        if pair not in seen:
            seen.add(pair)
            entries.append(pair)

    return topics[0] if topics else None, entries
