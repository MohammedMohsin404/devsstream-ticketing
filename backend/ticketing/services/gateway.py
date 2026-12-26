"""Fake payment gateway webhook dispatcher (Appendix C).

Supports the 4 UI scenarios:
1. succeed
2. fail
3. succeed_twice (sends identical webhook event_id twice)
4. succeed_late (sends webhook pretending 9 minutes elapsed, or shifts clock in test hook)
"""

from __future__ import annotations

import json
import secrets
from datetime import timedelta
from typing import Any

from django.conf import settings

from common.clock import get_unix_timestamp, override_now
from ticketing.models import Booking
from ticketing.services.webhooks import compute_webhook_signature, process_payment_webhook


def build_signed_webhook_payload(
    *,
    event_id: str,
    event_type: str,
    payment_ref: str,
    amount_bdt: int,
    timestamp: int | None = None,
    secret: str | None = None,
) -> tuple[bytes, str, str]:
    """Build exact single-line JSON body + X-Timestamp + X-Signature matching Appendix C."""
    raw_body = json.dumps(
        {
            "event_id": event_id,
            "type": event_type,
            "payment_ref": payment_ref,
            "amount": amount_bdt,
        },
        separators=(",", ":"),
    ).encode("utf-8")
    ts = str(timestamp if timestamp is not None else get_unix_timestamp())
    sig = compute_webhook_signature(secret or settings.WEBHOOK_SECRET, ts, raw_body)
    return raw_body, ts, sig


def trigger_fake_gateway_action(
    *,
    booking: Booking,
    action: str,
    amount_override_bdt: int | None = None,
) -> dict[str, Any]:
    """Execute one of the 4 fake payment gateway buttons directly through the real HMAC webhook handler."""
    amount = amount_override_bdt if amount_override_bdt is not None else booking.payable_bdt
    event_id = f"evt_{secrets.token_hex(6)}"

    if action == "succeed":
        raw_body, ts, sig = build_signed_webhook_payload(
            event_id=event_id,
            event_type="payment.succeeded",
            payment_ref=booking.payment_ref,
            amount_bdt=amount,
        )
        res = process_payment_webhook(raw_body=raw_body, timestamp_header=ts, signature_header=sig)
        return {"action": action, "deliveries": [res.body], "http_status": res.status_code}

    if action == "fail":
        raw_body, ts, sig = build_signed_webhook_payload(
            event_id=event_id,
            event_type="payment.failed",
            payment_ref=booking.payment_ref,
            amount_bdt=amount,
        )
        res = process_payment_webhook(raw_body=raw_body, timestamp_header=ts, signature_header=sig)
        return {"action": action, "deliveries": [res.body], "http_status": res.status_code}

    if action == "succeed_twice":
        raw_body, ts, sig = build_signed_webhook_payload(
            event_id=event_id,
            event_type="payment.succeeded",
            payment_ref=booking.payment_ref,
            amount_bdt=amount,
        )
        res1 = process_payment_webhook(raw_body=raw_body, timestamp_header=ts, signature_header=sig)
        res2 = process_payment_webhook(raw_body=raw_body, timestamp_header=ts, signature_header=sig)
        return {
            "action": action,
            "deliveries": [res1.body, res2.body],
            "http_status": res1.status_code,
        }

    if action == "succeed_late":
        # Fast-forward server clock by 9 minutes from hold creation (or current time)
        # so the webhook arrives genuinely AFTER hold expiry while still freshly signed.
        from common.clock import get_now

        base_time = booking.hold.created_at if booking.hold else get_now()
        late_time = base_time + timedelta(minutes=9)
        if late_time < get_now():
            late_time = get_now() + timedelta(minutes=9)
        with override_now(late_time):
            raw_body, ts, sig = build_signed_webhook_payload(
                event_id=event_id,
                event_type="payment.succeeded",
                payment_ref=booking.payment_ref,
                amount_bdt=amount,
            )
            res = process_payment_webhook(raw_body=raw_body, timestamp_header=ts, signature_header=sig)
        return {
            "action": action,
            "simulated_arrival_at": late_time.isoformat(),
            "deliveries": [res.body],
            "http_status": res.status_code,
        }

    raise ValueError(f"Unknown gateway action: {action}")
