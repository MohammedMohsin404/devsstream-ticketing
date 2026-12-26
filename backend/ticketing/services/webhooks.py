"""HMAC-SHA256 webhook verification, append-only logging, and strict state machine (Part C).

Guarantees:
- Verifies X-Signature over exact raw bytes: f"{X-Timestamp}.{raw_body_bytes}".
- Uses constant-time `hmac.compare_digest`.
- Rejects invalid signatures or |server_now - X-Timestamp| > 300s with zero booking state change (TC-19).
- Logs every event in append-only `WebhookEvent`.
- Enforces strict booking state transitions (`paid` never reverts to `failed` — TC-17).
- Validates exact whole-BDT amount equality (`amount == booking.payable_bdt`).
- Safely handles late `payment.succeeded` after hold expiry (TC-18):
  - If all seats are still available -> atomically claims seats & confirms `paid`.
  - If any seat was already sold/held by someone else -> new owner keeps seat; late payment marked `needs_refund`.
- Idempotent under concurrent duplicate delivery (TC-16): locks `Booking` + affected `Row`s,
  writes outbox `TicketJob`, enqueues Redis job on commit.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
from dataclasses import dataclass
from typing import Any

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import F

from common.clock import get_now, get_unix_timestamp
from ticketing.models import (
    Booking,
    BookingSeat,
    Event,
    Hold,
    HoldSeat,
    Payment,
    Row,
    TicketJob,
    WebhookEvent,
)
from ticketing.services.holds import get_occupied_seat_ids_for_rows
from ticketing.services.realtime import broadcast_organizer_alert, broadcast_seat_update
from ticketing.services.tickets import enqueue_ticket_job

logger = logging.getLogger(__name__)


def compute_webhook_signature(secret: str, timestamp: str | int, raw_body: bytes) -> str:
    """Compute hex HMAC-SHA256 signature per Appendix C spec.

    Formula: HMAC-SHA256(secret, f"{timestamp}.{raw_body}").hexdigest()
    """
    prefix = f"{timestamp}.".encode("utf-8")
    message = prefix + raw_body
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


@dataclass(frozen=True)
class WebhookResult:
    status_code: int
    body: dict[str, Any]


MAX_WEBHOOK_BODY_BYTES = 65_536


def process_payment_webhook(
    *,
    raw_body: bytes,
    timestamp_header: str | None,
    signature_header: str | None,
    secret: str | None = None,
    tolerance_seconds: int | None = None,
) -> WebhookResult:
    """Verify and process an incoming payment webhook."""
    if len(raw_body) > MAX_WEBHOOK_BODY_BYTES:
        return WebhookResult(413, {"error": "Webhook payload exceeds maximum allowed size."})

    now = get_now()
    now_ts = get_unix_timestamp()
    signing_secret = secret if secret is not None else settings.WEBHOOK_SECRET
    max_skew = tolerance_seconds if tolerance_seconds is not None else settings.WEBHOOK_TOLERANCE_SECONDS

    ts_header = (timestamp_header or "").strip()
    sig_header = (signature_header or "").strip().lower()
    raw_text = raw_body.decode("utf-8", errors="replace")

    # Parse JSON safely for logging metadata (verification STILL uses raw_body bytes!)
    payload: dict[str, Any] = {}
    json_valid = True
    try:
        parsed = json.loads(raw_body)
        if isinstance(parsed, dict):
            payload = parsed
        else:
            json_valid = False
    except Exception:
        json_valid = False

    event_id = str(payload.get("event_id")).strip() if payload.get("event_id") else None
    event_type = str(payload.get("type", "")).strip()
    payment_ref = str(payload.get("payment_ref", "")).strip()
    raw_amount = payload.get("amount")
    amount_bdt: int | None = None
    if isinstance(raw_amount, int) and not isinstance(raw_amount, bool):
        amount_bdt = raw_amount

    # Validate timestamp freshness (<= 300s skew)
    timestamp_valid = False
    ts_int: int | None = None
    try:
        ts_int = int(ts_header)
        timestamp_valid = abs(now_ts - ts_int) <= max_skew
    except (TypeError, ValueError):
        timestamp_valid = False

    # Validate HMAC signature over EXACT raw_body bytes
    signature_valid = False
    if ts_header and sig_header:
        expected_sig = compute_webhook_signature(signing_secret, ts_header, raw_body)
        signature_valid = hmac.compare_digest(expected_sig.lower(), sig_header)

    def _log_unverified(status: str, note: str) -> None:
        # Never overwrite an existing verified event_id row with a spoofed/invalid attempt!
        safe_event_id = None
        if event_id and not WebhookEvent.objects.filter(event_id=event_id).exists():
            safe_event_id = event_id if status != WebhookEvent.ProcessingStatus.REJECTED else None
        try:
            WebhookEvent.objects.create(
                event_id=safe_event_id,
                event_type=event_type[:64],
                payment_ref=payment_ref[:64],
                amount_bdt=amount_bdt,
                timestamp_header=ts_header[:64],
                signature_header=sig_header[:256],
                signature_valid=signature_valid,
                timestamp_valid=timestamp_valid,
                raw_body=raw_text,
                processing_status=status,
                processing_note=note,
                received_at=now,
            )
        except Exception:
            logger.exception("Failed to append rejected WebhookEvent audit record.")

    if not signature_valid:
        _log_unverified(WebhookEvent.ProcessingStatus.REJECTED, "Invalid HMAC-SHA256 signature.")
        return WebhookResult(401, {"error": "Invalid webhook signature."})

    if not timestamp_valid:
        _log_unverified(
            WebhookEvent.ProcessingStatus.REJECTED,
            f"Timestamp skew exceeds {max_skew}s tolerance.",
        )
        return WebhookResult(401, {"error": "Webhook timestamp outside allowed tolerance."})

    if not json_valid or not event_id or not event_type or not payment_ref:
        _log_unverified(WebhookEvent.ProcessingStatus.ERROR, "Malformed webhook payload.")
        return WebhookResult(400, {"error": "Malformed webhook payload."})

    if event_type in ("payment.succeeded", "payment.failed") and amount_bdt is None:
        _log_unverified(WebhookEvent.ProcessingStatus.ERROR, "Amount must be an integer (whole BDT).")
        return WebhookResult(400, {"error": "Webhook amount must be an integer (whole BDT)."})

    try:
        with transaction.atomic():
            # Append-only unique event_id check FIRST (handles parallel retries cleanly — TC-16)
            try:
                webhook_log = WebhookEvent.objects.create(
                    event_id=event_id,
                    event_type=event_type[:64],
                    payment_ref=payment_ref[:64],
                    amount_bdt=amount_bdt,
                    timestamp_header=ts_header[:64],
                    signature_header=sig_header[:256],
                    signature_valid=True,
                    timestamp_valid=True,
                    raw_body=raw_text,
                    processing_status=WebhookEvent.ProcessingStatus.PROCESSED,
                    processing_note="",
                    received_at=now,
                )
            except IntegrityError:
                # Duplicate event_id already persisted and processed (or in-flight)
                return WebhookResult(
                    200,
                    {"status": "duplicate", "event_id": event_id, "message": "Event already processed."},
                )

            booking_lookup = (
                Booking.objects.select_related("event", "hold")
                .filter(payment_ref=payment_ref)
                .first()
            )
            if booking_lookup is None:
                webhook_log.processing_status = WebhookEvent.ProcessingStatus.ERROR
                webhook_log.processing_note = f"No booking found for payment_ref={payment_ref}"
                webhook_log.save(update_fields=["processing_status", "processing_note"])
                return WebhookResult(200, {"status": "ignored", "reason": "booking_not_found"})

            # Lock affected rows deterministically FIRST (same lock order as create_hold to prevent deadlocks)
            booking_seat_rows = list(
                BookingSeat.objects.select_related("seat")
                .filter(booking_id=booking_lookup.id)
                .order_by("seat_id")
            )
            row_ids = sorted({bs.seat.row_id for bs in booking_seat_rows})
            if row_ids:
                list(
                    Row.objects.select_for_update()
                    .filter(event_id=booking_lookup.event_id, id__in=row_ids)
                    .order_by("id")
                )

            booking = (
                Booking.objects.select_for_update(of=("self",))
                .select_related("event", "hold")
                .get(pk=booking_lookup.id)
            )
            hold = (
                Hold.objects.select_for_update().get(pk=booking.hold_id)
                if booking.hold_id
                else None
            )

            now = get_now()

            # Check payment.failed
            if event_type == "payment.failed":
                if booking.status in (
                    Booking.Status.PAID,
                    Booking.Status.PARTIALLY_CANCELLED,
                    Booking.Status.CANCELLED,
                ):
                    # Strict state machine guard (TC-17): paid NEVER reverts to failed!
                    Payment.objects.create(
                        booking=booking,
                        payment_ref=payment_ref,
                        status=Payment.Status.FAILED,
                        amount_bdt=amount_bdt or 0,
                        expected_bdt=booking.payable_bdt,
                        failure_reason="Out-of-order payment.failed ignored after booking already paid.",
                        created_at=now,
                        updated_at=now,
                    )
                    webhook_log.processing_status = WebhookEvent.ProcessingStatus.IGNORED_OUT_OF_ORDER
                    webhook_log.processing_note = "Booking already paid; ignoring late payment.failed."
                    webhook_log.save(update_fields=["processing_status", "processing_note"])
                    return WebhookResult(200, {"status": "ignored_out_of_order", "booking_status": booking.status})

                if booking.status == Booking.Status.PENDING_PAYMENT:
                    booking.status = Booking.Status.FAILED
                    booking.save(update_fields=["status"])
                    BookingSeat.objects.filter(booking=booking, status=BookingSeat.Status.PENDING).update(
                        status=BookingSeat.Status.RELEASED
                    )
                    if hold is not None and hold.status == Hold.Status.ACTIVE:
                        hold.status = Hold.Status.RELEASED
                        hold.save(update_fields=["status"])
                        HoldSeat.objects.filter(hold=hold, is_active=True).update(is_active=False)
                        Event.objects.filter(pk=booking.event_id).update(
                            seat_state_version=F("seat_state_version") + 1
                        )
                        new_ver = Event.objects.values_list("seat_state_version", flat=True).get(
                            pk=booking.event_id
                        )
                        delta = [
                            {
                                "seat_id": bs.seat_id,
                                "label": bs.seat.label,
                                "state": "available",
                                "expires_at": None,
                                "holder_id": None,
                            }
                            for bs in booking_seat_rows
                        ]
                        transaction.on_commit(
                            lambda: broadcast_seat_update(
                                booking.event_id, new_ver, delta, reason="payment_failed"
                            )
                        )

                Payment.objects.create(
                    booking=booking,
                    payment_ref=payment_ref,
                    status=Payment.Status.FAILED,
                    amount_bdt=amount_bdt or 0,
                    expected_bdt=booking.payable_bdt,
                    failure_reason="Gateway reported payment failure.",
                    created_at=now,
                    updated_at=now,
                )
                webhook_log.processing_note = "Booking marked failed."
                webhook_log.save(update_fields=["processing_note"])
                return WebhookResult(200, {"status": "processed", "booking_status": booking.status})

            # Handle payment.succeeded
            if event_type != "payment.succeeded":
                webhook_log.processing_status = WebhookEvent.ProcessingStatus.IGNORED_OUT_OF_ORDER
                webhook_log.processing_note = f"Unsupported event type: {event_type}"
                webhook_log.save(update_fields=["processing_status", "processing_note"])
                return WebhookResult(200, {"status": "ignored", "event_type": event_type})

            # Strict already-paid guard (TC-16 even if different event_id arrives for same payment_ref)
            if booking.status in (
                Booking.Status.PAID,
                Booking.Status.PARTIALLY_CANCELLED,
                Booking.Status.CANCELLED,
            ):
                webhook_log.processing_status = WebhookEvent.ProcessingStatus.DUPLICATE
                webhook_log.processing_note = "Booking already paid; duplicate confirmation ignored."
                webhook_log.save(update_fields=["processing_status", "processing_note"])
                # Ensure outbox job exists just in case (C3)
                TicketJob.objects.get_or_create(booking=booking, defaults={"created_at": now})
                return WebhookResult(200, {"status": "already_paid", "booking_status": booking.status})

            # Amount verification: webhook amount (whole BDT) MUST equal booking.payable_bdt
            if amount_bdt != booking.payable_bdt:
                reason = (
                    f"Amount mismatch: received {amount_bdt} BDT, "
                    f"expected {booking.payable_bdt} BDT (payment_ref={payment_ref})."
                )
                booking.alert_reason = reason
                booking.save(update_fields=["alert_reason"])
                Payment.objects.create(
                    booking=booking,
                    payment_ref=payment_ref,
                    status=Payment.Status.MISMATCH,
                    amount_bdt=amount_bdt or 0,
                    expected_bdt=booking.payable_bdt,
                    failure_reason=reason,
                    created_at=now,
                    updated_at=now,
                )
                webhook_log.processing_status = WebhookEvent.ProcessingStatus.MISMATCH
                webhook_log.processing_note = reason
                webhook_log.save(update_fields=["processing_status", "processing_note"])
                transaction.on_commit(
                    lambda: broadcast_organizer_alert(
                        booking.event_id,
                        {
                            "kind": "amount_mismatch",
                            "booking_code": booking.booking_code,
                            "payment_ref": payment_ref,
                            "message": reason,
                        },
                    )
                )
                return WebhookResult(200, {"status": "mismatch", "booking_status": booking.status, "reason": reason})

            # Check if hold is still active OR whether seats are still free after expiry (TC-18 / D3)
            hold_still_active = hold is not None and hold.status == Hold.Status.ACTIVE and hold.expires_at > now

            if not hold_still_active:
                sold_ids, held_ids = get_occupied_seat_ids_for_rows(booking.event_id, row_ids, now)
                my_seat_ids = {bs.seat_id for bs in booking_seat_rows}
                # Exclude this booking's own hold if it wasn't released yet
                other_held_ids = set()
                if held_ids & my_seat_ids:
                    other_held_ids = set(
                        HoldSeat.objects.filter(
                            event_id=booking.event_id,
                            seat_id__in=my_seat_ids,
                            is_active=True,
                            hold__status=Hold.Status.ACTIVE,
                            hold__expires_at__gt=now,
                        )
                        .exclude(hold_id=booking.hold_id)
                        .values_list("seat_id", flat=True)
                    )
                conflicts = sorted((sold_ids & my_seat_ids) | other_held_ids)
                if conflicts:
                    # Late payment arrived AFTER another customer claimed/bought the seat!
                    conflict_labels = [bs.seat.label for bs in booking_seat_rows if bs.seat_id in conflicts]
                    reason = (
                        f"Late payment received after hold expiry; seat(s) {', '.join(conflict_labels)} "
                        f"were already taken by another customer. Full refund required ({amount_bdt} BDT)."
                    )
                    booking.status = Booking.Status.NEEDS_REFUND
                    booking.alert_reason = reason
                    booking.save(update_fields=["status", "alert_reason"])
                    BookingSeat.objects.filter(booking=booking).update(status=BookingSeat.Status.RELEASED)
                    if hold is not None and hold.status == Hold.Status.ACTIVE:
                        hold.status = Hold.Status.EXPIRED
                        hold.save(update_fields=["status"])
                        HoldSeat.objects.filter(hold=hold, is_active=True).update(is_active=False)

                    Payment.objects.create(
                        booking=booking,
                        payment_ref=payment_ref,
                        status=Payment.Status.NEEDS_REFUND,
                        amount_bdt=amount_bdt,
                        expected_bdt=booking.payable_bdt,
                        failure_reason=reason,
                        created_at=now,
                        updated_at=now,
                    )
                    webhook_log.processing_status = WebhookEvent.ProcessingStatus.LATE_REFUND
                    webhook_log.processing_note = reason
                    webhook_log.save(update_fields=["processing_status", "processing_note"])
                    transaction.on_commit(
                        lambda: broadcast_organizer_alert(
                            booking.event_id,
                            {
                                "kind": "late_payment_needs_refund",
                                "booking_code": booking.booking_code,
                                "payment_ref": payment_ref,
                                "message": reason,
                            },
                        )
                    )
                    return WebhookResult(
                        200,
                        {"status": "needs_refund", "booking_status": booking.status, "reason": reason},
                    )

            # Confirm booking atomically -> PAID!
            booking.status = Booking.Status.PAID
            booking.paid_at = now
            if not hold_still_active:
                booking.alert_reason = (
                    "Confirmed from late payment after hold expiry (all seats were still available)."
                )
            booking.save(update_fields=["status", "paid_at", "alert_reason"])

            BookingSeat.objects.filter(booking=booking).update(status=BookingSeat.Status.ACTIVE)

            if hold is not None:
                hold.status = Hold.Status.CONVERTED
                hold.save(update_fields=["status"])
                HoldSeat.objects.filter(hold=hold, is_active=True).update(is_active=False)

            Payment.objects.create(
                booking=booking,
                payment_ref=payment_ref,
                status=Payment.Status.SUCCEEDED,
                amount_bdt=amount_bdt,
                expected_bdt=booking.payable_bdt,
                created_at=now,
                updated_at=now,
            )

            # Transactional outbox row (guarantees C3 recovery even if server crashes before enqueue!)
            TicketJob.objects.get_or_create(
                booking=booking,
                defaults={"status": TicketJob.Status.PENDING, "created_at": now},
            )

            Event.objects.filter(pk=booking.event_id).update(seat_state_version=F("seat_state_version") + 1)
            new_ver = Event.objects.values_list("seat_state_version", flat=True).get(pk=booking.event_id)

            webhook_log.processing_note = (
                "Confirmed paid." if hold_still_active else "Confirmed paid (late, seats still free)."
            )
            webhook_log.save(update_fields=["processing_note"])

            delta = [
                {
                    "seat_id": bs.seat_id,
                    "label": bs.seat.label,
                    "state": "sold",
                    "expires_at": None,
                    "holder_id": booking.user_id,
                }
                for bs in booking_seat_rows
            ]

            booking_id = str(booking.id)
            transaction.on_commit(lambda: enqueue_ticket_job(booking_id))
            transaction.on_commit(
                lambda: broadcast_seat_update(booking.event_id, new_ver, delta, reason="booking_paid")
            )
            transaction.on_commit(
                lambda: broadcast_organizer_alert(
                    booking.event_id,
                    {
                        "kind": "booking_paid",
                        "booking_code": booking.booking_code,
                        "payment_ref": payment_ref,
                        "payable_bdt": booking.payable_bdt,
                    },
                )
            )

            return WebhookResult(
                200,
                {
                    "status": "paid",
                    "booking_id": booking_id,
                    "booking_code": booking.booking_code,
                    "booking_status": booking.status,
                },
            )

    except IntegrityError as exc:
        logger.exception("IntegrityError processing webhook %s: %s", event_id, exc)
        return WebhookResult(500, {"error": "Database conflict while processing webhook."})
