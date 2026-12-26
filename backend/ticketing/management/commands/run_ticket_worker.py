"""Background ticket issuance worker consuming Redis queue + reconciling outbox rows (C3)."""

from __future__ import annotations

import logging
import time

import redis
from django.conf import settings
from django.core.management.base import BaseCommand

from ticketing.services.tickets import issue_tickets_for_booking, reconcile_pending_ticket_jobs

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Run the idempotent Redis ticket issuance worker with outbox reconciliation."

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS(f"Starting ticket worker on queue '{settings.TICKET_QUEUE_NAME}'..."))
        last_reconcile = 0.0

        while True:
            # Periodic outbox reconciliation ensures zero lost tickets even if Redis was down (C3)
            now_mono = time.monotonic()
            if now_mono - last_reconcile >= 5.0:
                last_reconcile = now_mono
                try:
                    reconcile_pending_ticket_jobs()
                except Exception as exc:
                    logger.exception("Outbox reconciliation error: %s", exc)

            try:
                client = redis.Redis.from_url(settings.REDIS_URL, socket_connect_timeout=2.0, socket_timeout=5.0)
                item = client.blpop(settings.TICKET_QUEUE_NAME, timeout=2)
                if item is None:
                    continue
                _, raw_booking_id = item
                booking_id = raw_booking_id.decode("utf-8") if isinstance(raw_booking_id, bytes) else str(raw_booking_id)
                created = issue_tickets_for_booking(booking_id)
                self.stdout.write(f"Processed ticket job for booking={booking_id} (created={created}).")
            except KeyboardInterrupt:
                self.stdout.write("Worker shutting down cleanly.")
                break
            except Exception as exc:
                logger.warning("Redis worker loop error (%s); retrying in 2s.", exc)
                time.sleep(2.0)
