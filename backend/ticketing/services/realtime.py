"""WebSocket broadcasting helpers for <1s live seat updates."""

from __future__ import annotations

import logging
from typing import Any

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer

logger = logging.getLogger(__name__)


def event_group_name(event_id: int) -> str:
    return f"event_seats_{event_id}"


def organizer_group_name(event_id: int) -> str:
    return f"organizer_event_{event_id}"


def broadcast_seat_update(
    event_id: int,
    version: int,
    seats: list[dict[str, Any]],
    reason: str = "update",
) -> None:
    """Publish a seat state delta to all subscribers of event_id.

    Each item in `seats` contains:
      {"seat_id": int, "label": str, "state": "available"|"held"|"sold", "expires_at": iso|None, "holder_id": int|None}
    """
    layer = get_channel_layer()
    if layer is None:
        return
    payload = {
        "type": "seat_update",
        "event_id": event_id,
        "version": version,
        "reason": reason,
        "seats": seats,
    }
    try:
        async_to_sync(layer.group_send)(event_group_name(event_id), payload)
    except Exception as exc:
        logger.warning("Failed to broadcast seat update for event %s: %s", event_id, exc)


def broadcast_organizer_alert(event_id: int, alert: dict[str, Any]) -> None:
    """Publish an alert (mismatch, late payment, booking paid/cancelled) to the organizer channel."""
    layer = get_channel_layer()
    if layer is None:
        return
    payload = {
        "type": "organizer_alert",
        "event_id": event_id,
        "alert": alert,
    }
    try:
        async_to_sync(layer.group_send)(organizer_group_name(event_id), payload)
    except Exception as exc:
        logger.warning("Failed to broadcast organizer alert for event %s: %s", event_id, exc)
