"""Benchmark organizer report queries on 200k bookings and print EXPLAIN (ANALYZE, BUFFERS)."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django

django.setup()

from django.db import connection
from ticketing.models import Event
from ticketing.services.reports import (
    get_daily_revenue_report,
    get_organizer_bookings_list,
    get_section_occupancy_report,
)


def main() -> None:
    ev = Event.objects.get(slug="mega-stadium-benchmark")
    print(f"Benchmark Event: id={ev.id}, bookings={ev.bookings.count():,}")

    for name, fn in [
        ("daily_revenue", lambda: get_daily_revenue_report(ev.id)),
        ("section_occupancy", lambda: get_section_occupancy_report(ev.id)),
        ("bookings_page_1 (limit=20)", lambda: get_organizer_bookings_list(event_id=ev.id, limit=20)),
    ]:
        t0 = time.perf_counter()
        res = fn()
        ms = (time.perf_counter() - t0) * 1000
        print(f"  {name}: {ms:.2f} ms")
        if name == "bookings_page_1 (limit=20)":
            cur = res.get("next_cursor")
            t1 = time.perf_counter()
            get_organizer_bookings_list(event_id=ev.id, limit=20, cursor=cur)
            print(f"  bookings_page_2 (cursor): {(time.perf_counter() - t1) * 1000:.2f} ms")

    with connection.cursor() as cur:
        print("\n=== EXPLAIN ANALYZE: SLOW naive OFFSET 100000 (page 5000) ===")
        cur.execute(
            """
            EXPLAIN (ANALYZE, BUFFERS)
            SELECT b.id, b.booking_code, b.status, u.email, b.payable_bdt
            FROM ticketing_booking b
            JOIN ticketing_user u ON u.id = b.user_id
            WHERE b.event_id = %s
            ORDER BY b.created_at DESC, b.id DESC
            LIMIT 20 OFFSET 100000
            """,
            [ev.id],
        )
        for row in cur.fetchall():
            print(row[0])

        # Find row #100,000 keyset boundary
        cur.execute(
            """
            SELECT created_at, id::text
            FROM ticketing_booking
            WHERE event_id = %s
            ORDER BY created_at DESC, id DESC
            LIMIT 1 OFFSET 99999
            """,
            [ev.id],
        )
        ts_100k, id_100k = cur.fetchone()

        print("\n=== EXPLAIN ANALYZE: FAST keyset cursor at depth 100,000 (page 5000) ===")
        cur.execute(
            """
            EXPLAIN (ANALYZE, BUFFERS)
            SELECT b.id, b.booking_code, b.status, u.email, b.payable_bdt
            FROM ticketing_booking b
            JOIN ticketing_user u ON u.id = b.user_id
            WHERE b.event_id = %s
              AND (b.created_at, b.id) < (%s, %s::uuid)
            ORDER BY b.created_at DESC, b.id DESC
            LIMIT 20
            """,
            [ev.id, ts_100k, id_100k],
        )
        for row in cur.fetchall():
            print(row[0])

        print("\n=== EXPLAIN ANALYZE: FAST Daily revenue (rollup table + generate_series) ===")
        cur.execute(
            """
            EXPLAIN (ANALYZE, BUFFERS)
            WITH days AS (
                SELECT generate_series('2026-10-01'::date, '2026-11-30'::date, interval '1 day')::date AS business_day
            )
            SELECT d.business_day, COALESCE(ds.booking_count, 0), COALESCE(ds.revenue_poisha, 0)
            FROM days d
            LEFT JOIN ticketing_event_daily_stat ds
              ON ds.event_id = %s AND ds.business_day = d.business_day
            ORDER BY d.business_day ASC
            """,
            [ev.id],
        )
        for row in cur.fetchall():
            print(row[0])

        print("\n=== EXPLAIN ANALYZE: FAST Section occupancy (rollup table) ===")
        cur.execute(
            """
            EXPLAIN (ANALYZE, BUFFERS)
            SELECT s.code, COALESCE(r_cap.capacity, 0), COALESCE(ss.sold_seats, 0), COALESCE(ss.refund_poisha, 0)
            FROM ticketing_section s
            LEFT JOIN (
                SELECT section_id, SUM(seat_count)::bigint AS capacity
                FROM ticketing_row WHERE event_id = %s GROUP BY section_id
            ) r_cap ON r_cap.section_id = s.id
            LEFT JOIN ticketing_section_stat ss
              ON ss.event_id = s.event_id AND ss.section_id = s.id
            WHERE s.event_id = %s
            ORDER BY s.sort_order ASC
            """,
            [ev.id, ev.id],
        )
        for row in cur.fetchall():
            print(row[0])


if __name__ == "__main__":
    main()
