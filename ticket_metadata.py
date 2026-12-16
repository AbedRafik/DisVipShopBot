"""Serialization helpers for durable purchase-ticket state."""

from __future__ import annotations

import json
from typing import Any

TICKET_TOPIC_PREFIX = "disvip-ticket:"
MAX_ROLE_DURATION_DAYS = 36500


def serialize_ticket_metadata(
    *,
    user_id: int,
    role_name: str,
    message_id: int | None,
    status: str = "pending",
    duration_days: int | None = None,
) -> str:
    """Encode the purchase terms and ticket state in the channel topic."""
    if isinstance(user_id, bool) or not isinstance(user_id, int) or user_id <= 0:
        raise ValueError("user_id must be a positive Discord ID")
    if not isinstance(role_name, str) or not role_name or len(role_name) > 100:
        raise ValueError("role_name must be a non-empty string of at most 100 characters")
    if message_id is not None and (
        isinstance(message_id, bool) or not isinstance(message_id, int) or message_id <= 0
    ):
        raise ValueError("message_id must be a positive Discord ID or None")
    if status not in {"pending", "approved", "rejected"}:
        raise ValueError("status must be pending, approved, or rejected")
    if duration_days is not None and (
        isinstance(duration_days, bool)
        or not isinstance(duration_days, int)
        or not 1 <= duration_days <= MAX_ROLE_DURATION_DAYS
    ):
        raise ValueError("duration_days must be None or an integer between 1 and 36500")

    payload = {
        "user_id": user_id,
        "role_name": role_name,
        "message_id": message_id,
        "status": status,
        "duration_days": duration_days,
    }
    encoded = TICKET_TOPIC_PREFIX + json.dumps(
        payload, separators=(",", ":"), ensure_ascii=False
    )
    if len(encoded) > 1024:
        raise ValueError("Ticket metadata exceeds Discord's channel topic limit")
    return encoded


def parse_ticket_metadata(topic: str | None) -> dict[str, Any] | None:
    """Parse and validate metadata without trusting arbitrary channel topics."""
    if not topic or not topic.startswith(TICKET_TOPIC_PREFIX):
        return None
    try:
        payload = json.loads(topic[len(TICKET_TOPIC_PREFIX) :])
        if not isinstance(payload, dict):
            return None
        user_id = payload.get("user_id")
        role_name = payload.get("role_name")
        message_id = payload.get("message_id")
        status = payload.get("status")
        duration_configured = "duration_days" in payload
        duration_days = payload.get("duration_days")
        if isinstance(user_id, bool) or not isinstance(user_id, int) or user_id <= 0:
            return None
        if not isinstance(role_name, str) or not role_name or len(role_name) > 100:
            return None
        if message_id is not None and (
            isinstance(message_id, bool) or not isinstance(message_id, int) or message_id <= 0
        ):
            return None
        if not isinstance(status, str) or status not in {"pending", "approved", "rejected"}:
            return None
        if duration_days is not None and (
            isinstance(duration_days, bool)
            or not isinstance(duration_days, int)
            or not 1 <= duration_days <= MAX_ROLE_DURATION_DAYS
        ):
            return None
        return {
            "user_id": user_id,
            "role_name": role_name,
            "message_id": message_id,
            "status": status,
            "duration_days": duration_days,
            "duration_configured": duration_configured,
        }
    except (json.JSONDecodeError, TypeError, AttributeError):
        return None
