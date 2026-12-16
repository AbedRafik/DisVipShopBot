"""Serialization helpers for durable purchase-ticket state."""

from __future__ import annotations

import json
from typing import Any

TICKET_TOPIC_PREFIX = "disvip-ticket:"


def serialize_ticket_metadata(
    *, user_id: int, role_name: str, message_id: int | None, status: str = "pending"
) -> str:
    """Encode ticket state in the channel topic so it survives restarts."""
    if isinstance(user_id, bool) or int(user_id) <= 0:
        raise ValueError("user_id must be a positive Discord ID")
    if not isinstance(role_name, str) or not role_name:
        raise ValueError("role_name must be a non-empty string")
    if message_id is not None and (isinstance(message_id, bool) or int(message_id) <= 0):
        raise ValueError("message_id must be a positive Discord ID or None")
    if status not in {"pending", "approved", "rejected"}:
        raise ValueError("status must be pending, approved, or rejected")

    payload = {
        "user_id": int(user_id),
        "role_name": role_name,
        "message_id": int(message_id) if message_id is not None else None,
        "status": status,
    }
    return TICKET_TOPIC_PREFIX + json.dumps(payload, separators=(",", ":"), ensure_ascii=False)


def parse_ticket_metadata(topic: str | None) -> dict[str, Any] | None:
    """Parse and validate metadata without trusting arbitrary channel topics."""
    if not topic or not topic.startswith(TICKET_TOPIC_PREFIX):
        return None
    try:
        payload = json.loads(topic[len(TICKET_TOPIC_PREFIX) :])
        user_id = payload.get("user_id")
        role_name = payload.get("role_name")
        message_id = payload.get("message_id")
        status = payload.get("status")
        if isinstance(user_id, bool) or not isinstance(user_id, int) or user_id <= 0:
            return None
        if not isinstance(role_name, str) or not role_name:
            return None
        if message_id is not None and (
            isinstance(message_id, bool) or not isinstance(message_id, int) or message_id <= 0
        ):
            return None
        if not isinstance(status, str) or status not in {"pending", "approved", "rejected"}:
            return None
        return {
            "user_id": user_id,
            "role_name": role_name,
            "message_id": message_id,
            "status": status,
        }
    except (json.JSONDecodeError, TypeError, AttributeError):
        return None
