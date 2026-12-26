"""Part E (RBAC) & Part F (Report correctness + constant SQL query count) tests."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from common.clock import override_now
from ticketing.models import Booking
from ticketing.services.bookings import create_booking_from_hold
from ticketing.services.gateway import trigger_fake_gateway_action
from ticketing.services.holds import create_hold
from tests.conftest import auth_client


@pytest.mark.django_db
def test_tc20_rbac_booking_404_and_reports_403(concert_event, customer, customer2, organizer, other_organizer):
    h = create_hold(user=customer, event_id=concert_event.id, raw_seats=["C-1", "C-2"])
    b = create_booking_from_hold(user=customer, hold_id=h.body["hold_id"])

    c2_client = auth_client(customer2)
    # Customer B opening Customer A's booking -> 404 (not 403!)
    assert c2_client.get(f"/api/bookings/{b.id}/").status_code == 404
    # Customer B opening Customer A's hold -> 404
    assert c2_client.get(f"/api/holds/{h.body['hold_id']}/").status_code == 404

    # Customer calling organizer report endpoints -> 403
    assert c2_client.get(f"/api/organizer/events/{concert_event.id}/reports/daily/").status_code == 403
    assert c2_client.get(f"/api/organizer/events/{concert_event.id}/reports/sections/").status_code == 403
    assert c2_client.get(f"/api/organizer/events/{concert_event.id}/reports/bookings/").status_code == 403

    # Other organizer calling organizer report for someone else's event -> 403
    other_org_client = auth_client(other_organizer)
    assert other_org_client.get(f"/api/organizer/events/{concert_event.id}/reports/daily/").status_code == 403

    # Owning organizer succeeds -> 200
    org_client = auth_client(organizer)
    assert org_client.get(f"/api/organizer/events/{concert_event.id}/reports/daily/").status_code == 200


@pytest.mark.django_db
def test_daily_report_dhaka_timezone_and_zero_sale_days(concert_event, customer, organizer):
    # B1 at 2026-12-30T17:45:00Z -> 2026-12-30 23:45:00+06:00 (Dhaka Dec 30)
    # B2 at 2026-12-30T18:15:00Z -> 2026-12-31 00:15:00+06:00 (Dhaka Dec 31 — wrong day in UTC!)
    t1 = datetime(2026, 12, 30, 17, 45, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 12, 30, 18, 15, 0, tzinfo=timezone.utc)

    with override_now(t1):
        h1 = create_hold(user=customer, event_id=concert_event.id, raw_seats=["A-1", "A-2"])
        b1 = create_booking_from_hold(user=customer, hold_id=h1.body["hold_id"])
        trigger_fake_gateway_action(booking=b1, action="succeed")

    with override_now(t2):
        h2 = create_hold(
            user=customer,
            event_id=concert_event.id,
            raw_seats=["C-1", "C-2", "C-3", "C-4"],
            coupon_code="STAGE15",
        )
        b2 = create_booking_from_hold(user=customer, hold_id=h2.body["hold_id"])
        trigger_fake_gateway_action(booking=b2, action="succeed")

    org_client = auth_client(organizer)
    resp = org_client.get(
        f"/api/organizer/events/{concert_event.id}/reports/daily/?start_date=2026-12-29&end_date=2027-01-01"
    )
    assert resp.status_code == 200
    by_day = {d["date"]: d for d in resp.data["days"]}
    assert list(by_day.keys()) == ["2026-12-29", "2026-12-30", "2026-12-31", "2027-01-01"]
    assert by_day["2026-12-29"]["booking_count"] == 0
    assert by_day["2026-12-30"]["booking_count"] == 1
    assert by_day["2026-12-31"]["booking_count"] == 1
    assert by_day["2027-01-01"]["booking_count"] == 0


@pytest.mark.django_db
def test_tc22_constant_sql_query_count_10_vs_100(concert_event, customer, organizer):
    # Create 105 lightweight paid bookings for query-count invariance check
    rows = []
    base_ts = datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc)
    for i in range(105):
        rows.append(
            Booking(
                booking_code=f"QC-{i:04d}",
                event=concert_event,
                user=customer,
                status=Booking.Status.PAID,
                payment_ref=f"QCPAY-{i:04d}",
                gross_poisha=100_000,
                subtotal_poisha=100_000,
                payable_raw_poisha=100_000,
                payable_poisha=100_000,
                payable_bdt=1_000,
                created_at=base_ts,
                paid_at=base_ts,
            )
        )
    Booking.objects.bulk_create(rows)

    org_client = auth_client(organizer)
    with CaptureQueriesContext(connection) as ctx10:
        r10 = org_client.get(f"/api/organizer/events/{concert_event.id}/reports/bookings/?limit=10")
    with CaptureQueriesContext(connection) as ctx100:
        r100 = org_client.get(f"/api/organizer/events/{concert_event.id}/reports/bookings/?limit=100")

    assert r10.status_code == 200 and len(r10.data["results"]) == 10
    assert r100.status_code == 200 and len(r100.data["results"]) == 100
    assert len(ctx10.captured_queries) == len(ctx100.captured_queries), (
        f"Query count grew with row count: 10 rows={len(ctx10.captured_queries)}, 100 rows={len(ctx100.captured_queries)}"
    )
