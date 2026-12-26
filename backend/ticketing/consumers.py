"""WebSocket consumers with server-side RBAC enforcement and monotonic version tracking."""

from __future__ import annotations

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer

from ticketing.models import Event
from ticketing.services.realtime import event_group_name, organizer_group_name


@database_sync_to_async
def _get_event_info(event_id: int) -> dict | None:
    row = Event.objects.filter(pk=event_id).values("id", "organizer_id", "seat_state_version", "is_published").first()
    return row


class SeatMapConsumer(AsyncJsonWebsocketConsumer):
    """Live seat state stream for an event.

    Masks holder identity for other users so private customer info is never leaked.
    Sends current `version` on connect so clients detect missed messages on reconnect (D6).
    """

    async def connect(self):
        self.event_id = int(self.scope["url_route"]["kwargs"]["event_id"])
        info = await _get_event_info(self.event_id)
        if info is None:
            await self.close(code=4404)
            return

        user = self.scope.get("user")
        self.user_id = user.id if (user and user.is_authenticated) else None
        self.is_event_organizer = bool(
            user and user.is_authenticated and user.role == "organizer" and user.id == info["organizer_id"]
        )

        # Unpublished events require the owning organizer
        if not info["is_published"] and not self.is_event_organizer:
            await self.close(code=4403)
            return

        self.group = event_group_name(self.event_id)
        await self.channel_layer.group_add(self.group, self.channel_name)
        await self.accept()
        await self.send_json(
            {
                "type": "connected",
                "event_id": self.event_id,
                "version": info["seat_state_version"],
            }
        )

    async def disconnect(self, close_code):
        if hasattr(self, "group"):
            await self.channel_layer.group_discard(self.group, self.channel_name)

    async def receive_json(self, content, **kwargs):
        if content.get("type") == "ping":
            await self.send_json({"type": "pong"})

    async def seat_update(self, event):
        sanitized_seats = []
        for s in event.get("seats", []):
            is_mine = self.user_id is not None and s.get("holder_id") == self.user_id
            sanitized_seats.append(
                {
                    "seat_id": s["seat_id"],
                    "label": s["label"],
                    "state": s["state"],
                    "expires_at": s.get("expires_at"),
                    "is_mine": is_mine,
                }
            )
        await self.send_json(
            {
                "type": "seat_update",
                "event_id": event["event_id"],
                "version": event["version"],
                "reason": event.get("reason", "update"),
                "seats": sanitized_seats,
            }
        )


class OrganizerEventConsumer(AsyncJsonWebsocketConsumer):
    """Organizer-only real-time alerts stream with strict server-side RBAC."""

    async def connect(self):
        self.event_id = int(self.scope["url_route"]["kwargs"]["event_id"])
        user = self.scope.get("user")
        if not user or not user.is_authenticated:
            await self.close(code=4401)
            return
        if user.role != "organizer":
            await self.close(code=4403)
            return
        info = await _get_event_info(self.event_id)
        if info is None:
            await self.close(code=4404)
            return
        if info["organizer_id"] != user.id:
            await self.close(code=4403)
            return

        self.group = organizer_group_name(self.event_id)
        await self.channel_layer.group_add(self.group, self.channel_name)
        await self.accept()
        await self.send_json({"type": "connected", "event_id": self.event_id})

    async def disconnect(self, close_code):
        if hasattr(self, "group"):
            await self.channel_layer.group_discard(self.group, self.channel_name)

    async def organizer_alert(self, event):
        await self.send_json(
            {
                "type": "organizer_alert",
                "event_id": event["event_id"],
                "alert": event["alert"],
            }
        )
