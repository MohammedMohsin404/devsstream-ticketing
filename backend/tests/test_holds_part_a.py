"""Part A tests: Seat holds, lonely-seat rule, idempotency, expiry, and real PostgreSQL concurrency."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import timedelta

import pytest
from django.db import close_old_connections, connection

from common.clock import DHAKA_TZ, override_now
from ticketing.models import Booking, BookingSeat, Event, Hold, Seat, User
from ticketing.services.holds import HoldError, create_hold
from tests.conftest import auth_client


def _mark_sold(event: Event, user: User, labels: list[str]) -> Booking:
    seats = list(Seat.objects.select_related("section").filter(event=event, label__in=labels))
    booking = Booking.objects.create(
        booking_code=f"SOL-{Booking.objects.count() + 1}",
        event=event,
        user=user,
        status=Booking.Status.PAID,
        payment_ref=f"SOLPAY-{Booking.objects.count() + 1}",
        gross_poisha=100_000,
        subtotal_poisha=100_000,
        payable_raw_poisha=100_000,
        payable_poisha=100_000,
        payable_bdt=1_000,
    )
    BookingSeat.objects.bulk_create(
        [
            BookingSeat(
                booking=booking,
                event=event,
                section=s.section,
                seat=s,
                status=BookingSeat.Status.ACTIVE,
                base_price_poisha=s.section.base_price_poisha,
                net_price_poisha=s.section.base_price_poisha,
            )
            for s in seats
        ]
    )
    return booking


@pytest.mark.django_db
def test_tc01_hold_7_seats_blocked(concert_event, customer):
    client = auth_client(customer)
    resp = client.post(
        f"/api/events/{concert_event.id}/holds/",
        {"seats": ["C-1", "C-2", "C-3", "C-4", "C-5", "C-6", "C-7"]},
        format="json",
    )
    assert resp.status_code == 400
    assert any(v["rule_id"] == "MAX_SEATS_EXCEEDED" for v in resp.data["violations"])
    assert Hold.objects.count() == 0


@pytest.mark.django_db
def test_tc02_lonely_seat_rule(concert_event, customer, customer2):
    _mark_sold(concert_event, customer2, ["C-1", "C-2", "C-3", "C-4"])

    # First: C-6, C-7 leaves C-5 lonely -> blocked
    with pytest.raises(HoldError) as exc_info:
        create_hold(user=customer, event_id=concert_event.id, raw_seats=["C-6", "C-7"])
    assert exc_info.value.status_code == 400
    assert any(v["seat"] == "C-5" and v["rule_id"] == "NO_LONELY_SEAT" for v in exc_info.value.violations)

    # Second: C-5, C-6 -> allowed
    res = create_hold(user=customer, event_id=concert_event.id, raw_seats=["C-5", "C-6"])
    assert res.status_code == 201


@pytest.mark.django_db
def test_tc03_multiple_lonely_violations_reported_together(concert_event, customer):
    with pytest.raises(HoldError) as exc_info:
        create_hold(user=customer, event_id=concert_event.id, raw_seats=["D-2", "D-3", "D-5"])
    assert exc_info.value.status_code == 400
    lonely_seats = {v["seat"] for v in exc_info.value.violations if v["rule_id"] == "NO_LONELY_SEAT"}
    assert lonely_seats == {"D-1", "D-4"}
    for v in exc_info.value.violations:
        assert "rule_id" in v and "seat" in v and "message" in v


@pytest.mark.django_db
def test_tc04_preexisting_lonely_seat_allowed(concert_event, customer, customer2):
    _mark_sold(concert_event, customer2, ["F-1", "F-3"])
    res = create_hold(user=customer, event_id=concert_event.id, raw_seats=["F-2"])
    assert res.status_code == 201


@pytest.mark.django_db
def test_tc14_immediate_expiry_without_worker(concert_event, customer, customer2, dhaka_dt):
    t0 = dhaka_dt(2026, 12, 20, 12, 0, 0)
    with override_now(t0):
        res1 = create_hold(user=customer, event_id=concert_event.id, raw_seats=["J-1", "J-2"])
        assert res1.status_code == 201

    # Exactly 8:00 later — hold is expired immediately without running any cleanup worker
    t1 = t0 + timedelta(minutes=8)
    with override_now(t1):
        res2 = create_hold(user=customer2, event_id=concert_event.id, raw_seats=["J-1", "J-2"])
        assert res2.status_code == 201
        assert res2.body["hold_id"] != res1.body["hold_id"]


@pytest.mark.django_db
def test_tc15_idempotency_key_returns_identical_hold(concert_event, customer):
    client = auth_client(customer)
    idem = "idem-tc15-key-001"
    r1 = client.post(
        f"/api/events/{concert_event.id}/holds/",
        {"seats": ["K-1", "K-2"]},
        format="json",
        HTTP_IDEMPOTENCY_KEY=idem,
    )
    r2 = client.post(
        f"/api/events/{concert_event.id}/holds/",
        {"seats": ["K-1", "K-2"]},
        format="json",
        HTTP_IDEMPOTENCY_KEY=idem,
    )
    assert r1.status_code == 201
    assert r2.status_code == 201
    assert r1.data["hold_id"] == r2.data["hold_id"]
    assert Hold.objects.count() == 1


@pytest.mark.django_db
def test_rate_limit_on_holds(concert_event, customer, settings):
    settings.HOLD_RATE_LIMIT_PER_MINUTE = 2
    client = auth_client(customer)
    r1 = client.post(f"/api/events/{concert_event.id}/holds/", {"seats": ["L-1", "L-2"]}, format="json")
    r2 = client.post(f"/api/events/{concert_event.id}/holds/", {"seats": ["L-3", "L-4"]}, format="json")
    r3 = client.post(f"/api/events/{concert_event.id}/holds/", {"seats": ["L-5", "L-6"]}, format="json")
    assert r1.status_code == 201
    assert r2.status_code == 201
    assert r3.status_code == 429
    assert "Retry-After" in r3


# ---------------------------------------------------------------------------
# REAL POSTGRESQL PARALLEL CONNECTION CONCURRENCY TESTS (TC-05, TC-06, TC-07)
# ---------------------------------------------------------------------------
@pytest.mark.postgres_concurrency
@pytest.mark.django_db(transaction=True)
def test_tc05_50_parallel_requests_same_seats(concert_event):
    assert connection.vendor == "postgresql", "TC-05 must run against real PostgreSQL"
    users = [
        User.objects.create_user(email=f"race_{i}@test.local", password="Password123!", role="customer")
        for i in range(50)
    ]

    def worker(u: User):
        close_old_connections()
        try:
            res = create_hold(user=u, event_id=concert_event.id, raw_seats=["C-1", "C-2"])
            return ("ok", res.status_code, res.body["hold_id"])
        except HoldError as exc:
            return ("err", exc.status_code, exc.taken_seats)
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=25) as pool:
        futures = [pool.submit(worker, u) for u in users]
        results = [f.result() for f in as_completed(futures)]

    successes = [r for r in results if r[0] == "ok"]
    conflicts = [r for r in results if r[0] == "err"]
    assert len(successes) == 1
    assert len(conflicts) == 49
    for _, code, taken in conflicts:
        assert code == 409
        assert set(taken) == {"C-1", "C-2"}
    assert Hold.objects.filter(event=concert_event, status=Hold.Status.ACTIVE).count() == 1


@pytest.mark.postgres_concurrency
@pytest.mark.django_db(transaction=True)
def test_tc06_parallel_lonely_seat_race_20_rounds(concert_event, customer, customer2):
    assert connection.vendor == "postgresql", "TC-06 must run against real PostgreSQL"

    def attempt(u: User, seat_list: list[str]):
        close_old_connections()
        try:
            res = create_hold(user=u, event_id=concert_event.id, raw_seats=seat_list)
            return ("ok", res.status_code, None)
        except HoldError as exc:
            return ("err", exc.status_code, [v["seat"] for v in exc.violations])
        finally:
            close_old_connections()

    for _round in range(20):
        Hold.objects.filter(event=concert_event).delete()
        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(attempt, customer, ["E-1", "E-2"])
            f2 = pool.submit(attempt, customer2, ["E-4", "E-5"])
            r1, r2 = f1.result(), f2.result()

        outcomes = [r1, r2]
        ok_count = sum(1 for o in outcomes if o[0] == "ok")
        assert ok_count == 1, f"Round {_round}: expected exactly 1 winner, got {outcomes}"
        loser = [o for o in outcomes if o[0] == "err"][0]
        assert loser[1] == 400
        assert "E-3" in loser[2]


@pytest.mark.postgres_concurrency
@pytest.mark.django_db(transaction=True)
def test_tc07_reverse_order_zero_deadlocks_20_rounds(concert_event, customer, customer2):
    assert connection.vendor == "postgresql", "TC-07 must run against real PostgreSQL"

    def attempt(u: User, seat_list: list[str]):
        close_old_connections()
        try:
            res = create_hold(user=u, event_id=concert_event.id, raw_seats=seat_list)
            return ("ok", res.status_code)
        except HoldError as exc:
            return ("err", exc.status_code)
        finally:
            close_old_connections()

    for _round in range(20):
        Hold.objects.filter(event=concert_event).delete()
        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(attempt, customer, ["C-1", "C-2", "C-3"])
            f2 = pool.submit(attempt, customer2, ["C-3", "C-2", "C-1"])
            r1, r2 = f1.result(), f2.result()

        outcomes = [r1, r2]
        assert sum(1 for o in outcomes if o == ("ok", 201)) == 1
        assert sum(1 for o in outcomes if o == ("err", 409)) == 1
