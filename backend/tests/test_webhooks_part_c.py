"""Part C tests: HMAC webhooks, append-only log, parallel delivery, out-of-order, late expiry."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import timedelta

import pytest
from django.db import close_old_connections, connection

from common.clock import get_unix_timestamp, override_now
from ticketing.models import Booking, Hold, Payment, Ticket, WebhookEvent
from ticketing.services.bookings import create_booking_from_hold
from ticketing.services.gateway import build_signed_webhook_payload
from ticketing.services.holds import create_hold
from ticketing.services.tickets import issue_tickets_for_booking
from ticketing.services.webhooks import compute_webhook_signature, process_payment_webhook


def test_appendix_c_example_1_and_example_2_signatures():
    secret = "whsec_fullstack_test"
    ex1_body = b'{"event_id":"evt_1001","type":"payment.succeeded","payment_ref":"PAY-1001","amount":7220}'
    ex1_sig = compute_webhook_signature(secret, 1798700000, ex1_body)
    assert ex1_sig == "80b3d49b457bfe360e0575fcdb493bc3e406db312494266eddb9018c71d6d7d4"

    ex2_body = b'{"event_id":"evt_1002","type":"payment.failed","payment_ref":"PAY-1002","amount":4060}'
    ex2_sig = compute_webhook_signature(secret, 1798700300, ex2_body)
    assert len(ex2_sig) == 64


@pytest.mark.postgres_concurrency
@pytest.mark.django_db(transaction=True)
def test_tc16_parallel_triple_webhook_delivery_and_idempotent_tickets(concert_event, customer):
    assert connection.vendor == "postgresql", "TC-16 must run against real PostgreSQL"
    h = create_hold(user=customer, event_id=concert_event.id, raw_seats=["C-1", "C-2", "G-1", "G-2", "G-3"])
    booking = create_booking_from_hold(user=customer, hold_id=h.body["hold_id"])
    raw_body, ts, sig = build_signed_webhook_payload(
        event_id="evt_tc16_parallel",
        event_type="payment.succeeded",
        payment_ref=booking.payment_ref,
        amount_bdt=booking.payable_bdt,
    )

    def deliver():
        close_old_connections()
        try:
            res = process_payment_webhook(raw_body=raw_body, timestamp_header=ts, signature_header=sig)
            return res.status_code, res.body
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = [f.result() for f in as_completed([pool.submit(deliver) for _ in range(3)])]

    assert all(code == 200 for code, _ in results)
    booking.refresh_from_db()
    assert booking.status == Booking.Status.PAID
    assert Payment.objects.filter(booking=booking, status=Payment.Status.SUCCEEDED).count() == 1
    assert WebhookEvent.objects.filter(event_id="evt_tc16_parallel").count() == 1

    # Run idempotent ticket job concurrently 3 times too
    def run_job():
        close_old_connections()
        try:
            return issue_tickets_for_booking(booking.id)
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=3) as pool:
        [f.result() for f in as_completed([pool.submit(run_job) for _ in range(3)])]

    assert Ticket.objects.filter(booking=booking).count() == 5  # strictly 1 per seat


@pytest.mark.django_db
def test_tc17_failed_after_succeeded_keeps_paid(concert_event, customer):
    h = create_hold(user=customer, event_id=concert_event.id, raw_seats=["A-1", "A-2"])
    booking = create_booking_from_hold(user=customer, hold_id=h.body["hold_id"])

    raw_ok, ts_ok, sig_ok = build_signed_webhook_payload(
        event_id="evt_tc17_ok",
        event_type="payment.succeeded",
        payment_ref=booking.payment_ref,
        amount_bdt=booking.payable_bdt,
    )
    assert process_payment_webhook(raw_body=raw_ok, timestamp_header=ts_ok, signature_header=sig_ok).status_code == 200

    raw_fail, ts_fail, sig_fail = build_signed_webhook_payload(
        event_id="evt_tc17_fail",
        event_type="payment.failed",
        payment_ref=booking.payment_ref,
        amount_bdt=booking.payable_bdt,
    )
    res_fail = process_payment_webhook(raw_body=raw_fail, timestamp_header=ts_fail, signature_header=sig_fail)
    assert res_fail.status_code == 200
    assert res_fail.body["status"] == "ignored_out_of_order"

    booking.refresh_from_db()
    assert booking.status == Booking.Status.PAID


@pytest.mark.django_db
def test_tc18_late_webhook_after_seat_sold_to_other_marks_needs_refund(concert_event, customer, customer2, dhaka_dt):
    t0 = dhaka_dt(2026, 12, 20, 12, 0, 0)
    with override_now(t0):
        h1 = create_hold(user=customer, event_id=concert_event.id, raw_seats=["B-1", "B-2"])
        b1 = create_booking_from_hold(user=customer, hold_id=h1.body["hold_id"])

    # 9 minutes later: b1's hold expired; customer2 holds and buys B-1, B-2
    t1 = t0 + timedelta(minutes=9)
    with override_now(t1):
        h2 = create_hold(user=customer2, event_id=concert_event.id, raw_seats=["B-1", "B-2"])
        b2 = create_booking_from_hold(user=customer2, hold_id=h2.body["hold_id"])
        raw2, ts2, sig2 = build_signed_webhook_payload(
            event_id="evt_tc18_c2",
            event_type="payment.succeeded",
            payment_ref=b2.payment_ref,
            amount_bdt=b2.payable_bdt,
        )
        process_payment_webhook(raw_body=raw2, timestamp_header=ts2, signature_header=sig2)

        # Now customer1's late payment.succeeded arrives!
        raw1, ts1, sig1 = build_signed_webhook_payload(
            event_id="evt_tc18_c1_late",
            event_type="payment.succeeded",
            payment_ref=b1.payment_ref,
            amount_bdt=b1.payable_bdt,
        )
        res1 = process_payment_webhook(raw_body=raw1, timestamp_header=ts1, signature_header=sig1)
        assert res1.status_code == 200
        assert res1.body["status"] == "needs_refund"

    b1.refresh_from_db()
    b2.refresh_from_db()
    assert b2.status == Booking.Status.PAID
    assert b1.status == Booking.Status.NEEDS_REFUND
    assert "refund" in b1.alert_reason.lower()


@pytest.mark.django_db
def test_tc19_tampered_body_and_stale_timestamp_rejected(concert_event, customer):
    h = create_hold(user=customer, event_id=concert_event.id, raw_seats=["C-8", "C-9"])
    booking = create_booking_from_hold(user=customer, hold_id=h.body["hold_id"])

    raw, ts, sig = build_signed_webhook_payload(
        event_id="evt_tc19_tamper",
        event_type="payment.succeeded",
        payment_ref=booking.payment_ref,
        amount_bdt=booking.payable_bdt,
    )
    tampered = raw.replace(b"succeeded", b"succeedeD")
    r_tamper = process_payment_webhook(raw_body=tampered, timestamp_header=ts, signature_header=sig)
    assert r_tamper.status_code == 401

    stale_ts = get_unix_timestamp() - 360  # 6 minutes old
    raw_s, ts_s, sig_s = build_signed_webhook_payload(
        event_id="evt_tc19_stale",
        event_type="payment.succeeded",
        payment_ref=booking.payment_ref,
        amount_bdt=booking.payable_bdt,
        timestamp=stale_ts,
    )
    r_stale = process_payment_webhook(raw_body=raw_s, timestamp_header=ts_s, signature_header=sig_s)
    assert r_stale.status_code == 401

    booking.refresh_from_db()
    assert booking.status == Booking.Status.PENDING_PAYMENT

    # Append-only guard: deleting a WebhookEvent must raise PermissionError
    wh = WebhookEvent.objects.first()
    assert wh is not None
    with pytest.raises(PermissionError):
        wh.delete()


@pytest.mark.django_db
def test_amount_mismatch_recorded_not_confirmed(concert_event, customer):
    h = create_hold(user=customer, event_id=concert_event.id, raw_seats=["M-1", "M-2"])
    booking = create_booking_from_hold(user=customer, hold_id=h.body["hold_id"])
    raw, ts, sig = build_signed_webhook_payload(
        event_id="evt_mismatch",
        event_type="payment.succeeded",
        payment_ref=booking.payment_ref,
        amount_bdt=booking.payable_bdt - 10,
    )
    res = process_payment_webhook(raw_body=raw, timestamp_header=ts, signature_header=sig)
    assert res.status_code == 200
    assert res.body["status"] == "mismatch"
    booking.refresh_from_db()
    assert booking.status == Booking.Status.PENDING_PAYMENT
    assert "mismatch" in booking.alert_reason.lower()
