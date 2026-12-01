"""Meta WhatsApp Cloud API service.

Responsibilities:
- Validate Meta webhook signatures (HMAC-SHA256)
- Parse incoming Meta webhook payloads (text, audio, image, document)
- Send replies via the Meta Cloud API
- Download media attachments for voice/image processing

Security contract
-----------------
validate_meta_signature() has three distinct states:

1. META_APP_SECRET not configured AND APP_ENV == "development"
   → returns True (dev-only bypass, explicit environment gate)

2. META_APP_SECRET not configured AND APP_ENV != "development"
   → returns False (production must have credentials)

3. META_APP_SECRET configured
   → validates HMAC-SHA256 of raw body bytes
     returns True only if signature matches

Callers must treat False as a hard rejection, not a soft warning.
"""

import hashlib
import hmac
import logging
from dataclasses import dataclass
from typing import Optional

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

GRAPH_API_BASE = "https://graph.facebook.com/v19.0"


# ── Message dataclass ─────────────────────────────────────────────────────────

@dataclass
class MetaMessage:
    """Normalised representation of an incoming Meta WhatsApp message."""
    from_number: str
    body: str
    msg_type: str           # "text" | "audio" | "image" | "document"
    media_id: Optional[str]
    media_mime_type: Optional[str]
    wamid: str              # WhatsApp message ID
    profile_name: str

    def __repr__(self) -> str:
        return (
            f"<MetaMessage from={self.from_number!r} "
            f"type={self.msg_type!r} body={self.body[:40]!r}>"
        )


# ── Signature validation ──────────────────────────────────────────────────────

def validate_meta_signature(payload_bytes: bytes, signature_header: str) -> bool:
    """
    Validate that a webhook request genuinely came from Meta.

    Meta sends: X-Hub-Signature-256: sha256=<hexdigest>

    Returns True  → request is authenticated
    Returns False → reject the request

    See: https://developers.facebook.com/docs/graph-api/webhooks/getting-started#verification-requests
    """
    if not settings.META_APP_SECRET:
        if settings.APP_ENV != "development":
            logger.error(
                "META_APP_SECRET is not set in a non-development environment. "
                "Rejecting all Meta webhook requests."
            )
            return False

        logger.warning(
            "META_APP_SECRET not set — skipping signature validation "
            "(APP_ENV=development only). This MUST NOT happen in production."
        )
        return True

    if not signature_header:
        logger.warning("Meta webhook request has no X-Hub-Signature-256 header — rejecting.")
        return False

    # Header format: "sha256=<hexdigest>"
    if not signature_header.startswith("sha256="):
        logger.warning(
            f"X-Hub-Signature-256 has unexpected format: {signature_header[:30]!r}"
        )
        return False

    expected_hex = signature_header[len("sha256="):]
    computed = hmac.new(
        settings.META_APP_SECRET.encode("utf-8"),
        payload_bytes,
        hashlib.sha256,
    ).hexdigest()

    valid = hmac.compare_digest(computed, expected_hex)
    if not valid:
        logger.warning("Meta HMAC-SHA256 validation failed.")
    return valid


# ── Payload parsing ───────────────────────────────────────────────────────────

def parse_meta_webhook(payload: dict) -> Optional[MetaMessage]:
    """
    Extract the first message from a Meta Cloud API webhook payload.

    Meta webhook shape:
    {
      "entry": [{
        "changes": [{
          "value": {
            "messages": [{ "from": "234...", "type": "text", "text": {"body": "..."}, ... }],
            "contacts": [{ "profile": { "name": "Oga" } }]
          }
        }]
      }]
    }

    Returns None for status updates (delivery receipts) or malformed payloads.
    """
    try:
        entry = payload.get("entry", [])
        if not entry:
            return None

        changes = entry[0].get("changes", [])
        if not changes:
            return None

        value = changes[0].get("value", {})
        messages = value.get("messages", [])
        if not messages:
            # Could be a status update — caller decides what to do
            return None

        raw_msg = messages[0]
        contacts = value.get("contacts", [])
        profile_name = ""
        if contacts:
            profile_name = contacts[0].get("profile", {}).get("name", "")

        from_number = raw_msg.get("from", "")
        wamid = raw_msg.get("id", "")
        msg_type = raw_msg.get("type", "text")

        body = ""
        media_id = None
        media_mime_type = None

        if msg_type == "text":
            body = raw_msg.get("text", {}).get("body", "").strip()

        elif msg_type == "audio":
            audio = raw_msg.get("audio", {})
            media_id = audio.get("id")
            media_mime_type = audio.get("mime_type", "audio/ogg")

        elif msg_type == "image":
            image = raw_msg.get("image", {})
            media_id = image.get("id")
            media_mime_type = image.get("mime_type", "image/jpeg")
            body = image.get("caption", "").strip()

        elif msg_type == "document":
            doc = raw_msg.get("document", {})
            media_id = doc.get("id")
            media_mime_type = doc.get("mime_type", "application/pdf")
            body = doc.get("caption", "").strip()

        else:
            # Unsupported type — treat as text with empty body
            msg_type = "text"

        return MetaMessage(
            from_number=from_number,
            body=body,
            msg_type=msg_type,
            media_id=media_id,
            media_mime_type=media_mime_type,
            wamid=wamid,
            profile_name=profile_name,
        )

    except Exception as exc:
        logger.exception(f"Failed to parse Meta webhook payload: {exc}")
        return None


# ── Send helpers ──────────────────────────────────────────────────────────────

async def send_text_reply(to: str, body: str) -> bool:
    """
    Send a plain-text WhatsApp message via Meta Cloud API.

    POST https://graph.facebook.com/v19.0/{META_PHONE_NUMBER_ID}/messages

    Returns True on success, False on failure.
    Never raises — the agent must continue regardless.
    Truncates body to 4096 chars (Meta hard limit for text messages).
    """
    if not settings.META_ACCESS_TOKEN:
        logger.error("Cannot send reply — META_ACCESS_TOKEN not configured.")
        return False

    if not settings.META_PHONE_NUMBER_ID:
        logger.error("Cannot send reply — META_PHONE_NUMBER_ID not configured.")
        return False

    url = f"{GRAPH_API_BASE}/{settings.META_PHONE_NUMBER_ID}/messages"
    headers = {
        "Authorization": f"Bearer {settings.META_ACCESS_TOKEN}",
        "Content-Type": "application/json",
    }
    data = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": to,
        "type": "text",
        "text": {"body": body[:4096]},
    }

    try:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(url, json=data, headers=headers)
            if resp.status_code not in (200, 201):
                logger.error(
                    f"Meta send_text_reply to {to} failed: "
                    f"status={resp.status_code} body={resp.text[:200]}"
                )
                return False
            return True
    except Exception as exc:
        logger.exception(f"Meta send_text_reply failed to {to}: {exc}")
        return False


# ── Media download ────────────────────────────────────────────────────────────

async def download_media(media_id: str) -> Optional[tuple[bytes, str]]:
    """
    Download a media file from Meta Cloud API.

    Step 1: GET https://graph.facebook.com/v19.0/{media_id}
            → returns JSON with a "url" field
    Step 2: GET that URL with the same Authorization header
            → returns raw media bytes

    Returns (bytes, mime_type) on success, or None on failure.
    """
    if not settings.META_ACCESS_TOKEN:
        logger.error("META_ACCESS_TOKEN not set — cannot download media.")
        return None

    headers = {"Authorization": f"Bearer {settings.META_ACCESS_TOKEN}"}

    try:
        async with httpx.AsyncClient(timeout=30) as client:
            # Step 1: Resolve the media URL
            meta_url = f"{GRAPH_API_BASE}/{media_id}"
            resp = await client.get(meta_url, headers=headers)
            resp.raise_for_status()
            media_info = resp.json()
            download_url = media_info.get("url")
            mime_type = media_info.get("mime_type", "application/octet-stream")

            if not download_url:
                logger.error(f"Meta media API returned no URL for media_id={media_id}")
                return None

            # Step 2: Download the actual media bytes
            media_resp = await client.get(download_url, headers=headers)
            media_resp.raise_for_status()
            return media_resp.content, mime_type

    except Exception as exc:
        logger.exception(f"Failed to download Meta media {media_id}: {exc}")
        return None
