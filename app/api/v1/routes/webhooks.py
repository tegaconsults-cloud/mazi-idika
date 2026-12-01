"""Webhook receivers — WhatsApp Cloud API and Paystack."""

import asyncio
import logging

from fastapi import APIRouter, Query, Request, HTTPException, status
from fastapi.responses import Response

from app.core.config import settings
from app.services.meta_whatsapp import (
    validate_meta_signature,
    parse_meta_webhook,
    send_text_reply,
)
from app.services.agent import handle_message

logger = logging.getLogger(__name__)
router = APIRouter()

AGENT_TIMEOUT_SECONDS = 25


# ── WhatsApp Cloud API ──────────────────────────────────────────────────────

@router.get("/whatsapp")
async def whatsapp_verify(
    request: Request,
    hub_mode: str = Query(None, alias="hub.mode"),
    hub_challenge: str = Query(None, alias="hub.challenge"),
    hub_verify_token: str = Query(None, alias="hub.verify_token"),
):
    """Meta webhook verification handshake."""
    if hub_mode == "subscribe" and hub_verify_token == settings.META_WEBHOOK_VERIFY_TOKEN:
        return int(hub_challenge)
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Verification failed.")


@router.post("/whatsapp", status_code=status.HTTP_200_OK)
async def whatsapp_incoming(request: Request) -> Response:
    """
    Receive incoming WhatsApp messages from Meta Cloud API.

    Flow:
    1. Read raw body bytes (required for HMAC signature verification)
    2. Validate X-Hub-Signature-256 header
    3. Parse the JSON payload to extract messages
    4. Skip status updates (delivery receipts) — return 200 immediately
    5. Run agent with timeout
    6. Send reply via Meta Cloud API
    7. Always return HTTP 200 (Meta retries on non-200)
    """
    # ── 1. Read raw body bytes ─────────────────────────────────────────────
    try:
        body_bytes = await request.body()
    except Exception as exc:
        logger.error(f"Meta webhook: failed to read request body: {exc}")
        return Response(status_code=200)

    # ── 2. Validate signature ─────────────────────────────────────────────
    signature_header = request.headers.get("X-Hub-Signature-256", "")
    if not validate_meta_signature(body_bytes, signature_header):
        logger.warning("Meta webhook: signature validation failed — dropping request.")
        return Response(status_code=200)

    # ── 3. Parse JSON payload ─────────────────────────────────────────────
    try:
        import json
        payload = json.loads(body_bytes)
    except Exception as exc:
        logger.error(f"Meta webhook: failed to parse JSON body: {exc}")
        return Response(status_code=200)

    # ── 4. Skip status updates ─────────────────────────────────────────────
    # Status updates (delivery receipts) have no "messages" key — parse returns None
    msg = parse_meta_webhook(payload)
    if msg is None:
        return Response(status_code=200)

    logger.info(
        f"Meta WA in: from={msg.from_number!r} "
        f"type={msg.msg_type!r} body={msg.body[:60]!r}"
    )

    # ── 5. Run agent with hard timeout ─────────────────────────────────────
    try:
        reply = await asyncio.wait_for(
            handle_message(msg),
            timeout=AGENT_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError:
        logger.error(f"Agent timed out for {msg.from_number}")
        reply = (
            "⏳ That took too long. Please try again.\n"
            "If this keeps happening, try a simpler message."
        )
    except Exception as exc:
        logger.exception(f"Agent unhandled error for {msg.from_number}: {exc}")
        reply = "⚠️ Something went wrong on my end. Please try again."

    # ── 6. Send reply ──────────────────────────────────────────────────────
    if reply:
        sent = await send_text_reply(msg.from_number, reply)
        if not sent:
            logger.error(f"Failed to send Meta reply to {msg.from_number}")

    # ── 7. Always return 200 ───────────────────────────────────────────────
    return Response(status_code=200)


# ── Paystack ────────────────────────────────────────────────────────────────

@router.post("/paystack", status_code=status.HTTP_200_OK)
async def paystack_webhook(request: Request):
    """Receive Paystack payment events.

    Handles:
    - charge.success  → activate or extend subscription
    - subscription.disable → downgrade plan
    - invoice.payment_failed → notify user
    """
    # TODO: verify Paystack HMAC signature using PAYSTACK_SECRET_KEY
    # TODO: handle charge.success → update business.plan in DB
    payload = await request.json()
    event = payload.get("event")
    return {"status": "received", "event": event}
