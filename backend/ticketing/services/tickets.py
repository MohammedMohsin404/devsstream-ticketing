"""Idempotent ticket issuance & Redis background queue with transactional outbox (C3)."""

from __future__ import annotations

import logging
import secrets
import uuid

import redis
from django.conf import settings
from django.db import transaction

from common.clock import get_now
from ticketing.models import Booking, BookingSeat, Ticket, TicketJob

logger = logging.getLogger(__name__)


def enqueue_ticket_job(booking_id: str | uuid.UUID) -> bool:
    """Push a ticket-issuance job ID to the Redis queue.

    Safe to fail if Redis is briefly down: the transactional outbox row in
    `ticketing_ticket_job` ensures the worker reconciler picks it up anyway (C3).
    """
    bid = str(booking_id)
    try:
        client = redis.Redis.from_url(settings.REDIS_URL, socket_connect_timeout=1.0, socket_timeout=1.0)
        client.rpush(settings.TICKET_QUEUE_NAME, bid)
        return True
    except Exception as exc:
        logger.warning("Failed to push ticket job %s to Redis (%s); outbox will reconcile.", bid, exc)
        return False


def issue_tickets_for_booking(booking_id: str | uuid.UUID) -> int:
    """Idempotently issue exactly 1 Ticket per active BookingSeat of a paid booking.

    Safe to execute concurrently or repeatedly (TC-16):
    - Locks the Booking row.
    - Uses `get_or_create` backed by the OneToOne unique constraint on `Ticket.booking_seat`.
    - Marks the TicketJob outbox row `completed`.
    Returns the number of newly created tickets.
    """
    now = get_now()
    created_count = 0

    with transaction.atomic():
        booking = Booking.objects.select_for_update().filter(pk=booking_id).first()
        if booking is None:
            return 0

        if booking.status not in (
            Booking.Status.PAID,
            Booking.Status.PARTIALLY_CANCELLED,
            Booking.Status.CANCELLED,
        ):
            return 0

        active_seats = (
            BookingSeat.objects.select_related("seat", "section")
            .filter(booking=booking, status=BookingSeat.Status.ACTIVE)
            .order_by("seat_id")
        )

        for bs in active_seats:
            existing = Ticket.objects.filter(booking_seat=bs).first()
            if existing is not None:
                continue
            code = f"TKT-{booking.booking_code}-{bs.seat.label}-{secrets.token_hex(2).upper()}"
            qr_payload = f"DTK|{booking.event_id}|{booking.booking_code}|{bs.seat.label}|{code}"
            _, created = Ticket.objects.get_or_create(
                booking_seat=bs,
                defaults={
                    "booking": booking,
                    "ticket_code": code,
                    "qr_payload": qr_payload,
                    "status": Ticket.Status.VALID,
                    "issued_at": now,
                },
            )
            if created:
                created_count += 1

        job, _ = TicketJob.objects.select_for_update().get_or_create(
            booking=booking,
            defaults={"status": TicketJob.Status.PENDING, "created_at": now},
        )
        job.attempts += 1
        job.status = TicketJob.Status.COMPLETED
        job.completed_at = now
        job.last_error = ""
        job.save(update_fields=["attempts", "status", "completed_at", "last_error"])

    return created_count


def reconcile_pending_ticket_jobs(batch_size: int = 50) -> int:
    """Process any pending outbox TicketJobs left behind by crashes or Redis blips (C3)."""
    pending_ids = list(
        TicketJob.objects.filter(status=TicketJob.Status.PENDING)
        .order_by("created_at")
        .values_list("booking_id", flat=True)[:batch_size]
    )
    processed = 0
    for bid in pending_ids:
        try:
            issue_tickets_for_booking(bid)
            processed += 1
        except Exception as exc:
            logger.exception("Ticket job reconciliation failed for booking %s: %s", bid, exc)
            TicketJob.objects.filter(booking_id=bid).update(last_error=str(exc))
    return processed
