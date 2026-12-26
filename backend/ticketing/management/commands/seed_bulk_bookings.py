"""Fast PostgreSQL bulk seed generating 200,000 paid bookings on a large test event (Part F).

Uses native PostgreSQL INSERT ... SELECT generate_series(...) so all 200,000 real seats,
200,000 bookings, and 200,000 active booking_seats insert in seconds while keeping
every single unique/check constraint (including uniq_active_booking_seat_per_event) intact!
"""

from __future__ import annotations

import os
import time
from datetime import datetime

from django.core.management.base import BaseCommand
from django.db import connection, transaction

from common.clock import DHAKA_TZ
from ticketing.models import Event, RefundTier, Row, Section, User


class Command(BaseCommand):
    help = "Bulk-seed 200,000 paid bookings for Part F performance testing and EXPLAIN ANALYZE."

    def add_arguments(self, parser):
        parser.add_argument("--count", type=int, default=200_000, help="Number of paid bookings to generate.")
        parser.add_argument("--slug", type=str, default="mega-stadium-benchmark", help="Benchmark event slug.")
        parser.add_argument("--reset", action="store_true", help="Delete and recreate the benchmark event.")

    def handle(self, *args, **options):
        count: int = options["count"]
        slug: str = options["slug"]
        reset: bool = options["reset"]
        t0 = time.perf_counter()

        org_email = os.environ.get("SEED_ORGANIZER_EMAIL", "organizer@example.com").lower()
        organizer, _ = User.objects.get_or_create(
            email=org_email,
            defaults={
                "username": org_email,
                "role": User.Role.ORGANIZER,
                "full_name": "Dhaka Live Organizer",
                "is_staff": True,
            },
        )

        existing = Event.objects.filter(slug=slug).first()
        if existing and not reset:
            existing_count = existing.bookings.count()
            if existing_count >= count:
                self.stdout.write(
                    self.style.SUCCESS(
                        f"Benchmark event '{slug}' already has {existing_count:,} bookings (use --reset to rebuild)."
                    )
                )
                return

        if existing and reset:
            with connection.cursor() as cur:
                cur.execute("DELETE FROM ticketing_booking_seat WHERE event_id = %s", [existing.id])
                cur.execute("DELETE FROM ticketing_booking WHERE event_id = %s", [existing.id])
                cur.execute("DELETE FROM ticketing_seat WHERE event_id = %s", [existing.id])
                cur.execute("DELETE FROM ticketing_row WHERE event_id = %s", [existing.id])
                cur.execute("DELETE FROM ticketing_section WHERE event_id = %s", [existing.id])
                cur.execute("DELETE FROM ticketing_event WHERE id = %s", [existing.id])

        with transaction.atomic():
            event = Event.objects.create(
                slug=slug,
                title="Dhaka Mega Stadium Festival (200k Benchmark)",
                subtitle="High-volume reporting benchmark dataset",
                venue_name="National Stadium Arena, Dhaka",
                starts_at=datetime(2027, 3, 1, 19, 0, 0, tzinfo=DHAKA_TZ),
                timezone_name="Asia/Dhaka",
                organizer=organizer,
                max_seats_per_booking=6,
                hold_duration_seconds=480,
                is_published=True,
                is_benchmark=True,
            )

            for min_hours, bps, label in [
                (72, 9000, "72+ hours: 90%"),
                (24, 5000, "24-71h59m: 50%"),
                (0, 0, "<24 hours: 0%"),
            ]:
                RefundTier.objects.create(event=event, min_hours_before_event=min_hours, refund_bps=bps, label=label)

            # 4 sections totaling count seats (+ extra capacity so occupancy < 100%)
            seats_per_section = (count // 4) + 2_500
            rows_per_section = 100
            seats_per_row = (seats_per_section + rows_per_section - 1) // rows_per_section

            sec_specs = [
                ("VIP", "VIP Box", 1, 500_000, "#7c3aed"),
                ("GOLD", "Gold Stand", 2, 300_000, "#b45309"),
                ("SILVER", "Silver Bowl", 3, 180_000, "#0f766e"),
                ("GALLERY", "Upper Gallery", 4, 100_000, "#2563eb"),
            ]
            sections = []
            for code, name, sort_order, price, color in sec_specs:
                sec = Section.objects.create(
                    event=event,
                    code=code,
                    name=name,
                    sort_order=sort_order,
                    base_price_poisha=price,
                    accent_color=color,
                )
                sections.append(sec)

            # Seed 200 distinct synthetic customers for realistic email search
            with connection.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO ticketing_user (
                        password, is_superuser, username, first_name, last_name,
                        email, is_staff, is_active, date_joined, role, full_name
                    )
                    SELECT
                        '!', false,
                        'bench_user_' || g || '@example.com',
                        'Guest', g::text,
                        'bench_user_' || g || '@example.com',
                        false, true, NOW(), 'customer',
                        'Benchmark Guest ' || g
                    FROM generate_series(1, 200) AS g
                    ON CONFLICT (email) DO NOTHING
                    """
                )

                # Create rows (100 rows per section = 400 rows)
                row_sort = 1
                row_rows = []
                for sec in sections:
                    for r_idx in range(1, rows_per_section + 1):
                        row_rows.append(
                            Row(
                                event=event,
                                section=sec,
                                code=f"{sec.code[:2]}{r_idx}",
                                sort_order=row_sort,
                                seat_count=seats_per_row,
                            )
                        )
                        row_sort += 1
                Row.objects.bulk_create(row_rows)

                # Bulk-insert all seats via PostgreSQL generate_series (<1s!)
                cur.execute(
                    """
                    INSERT INTO ticketing_seat (event_id, section_id, row_id, seat_number, label)
                    SELECT
                        r.event_id,
                        r.section_id,
                        r.id,
                        g.n,
                        r.code || '-' || g.n
                    FROM ticketing_row r
                    CROSS JOIN generate_series(1, %s) AS g(n)
                    WHERE r.event_id = %s
                    """,
                    [seats_per_row, event.id],
                )

                # Step 1: Bulk-insert 200,000 bookings (no volatile self-join CTE!)
                cur.execute(
                    """
                    WITH bench_users AS (
                        SELECT id, row_number() OVER (ORDER BY id) AS rn
                        FROM ticketing_user
                        WHERE email LIKE 'bench_user_%%@example.com'
                    ),
                    user_cnt AS (SELECT COUNT(*)::int AS cnt FROM bench_users),
                    target_seats AS (
                        SELECT
                            s.id AS seat_id,
                            s.section_id,
                            sec.base_price_poisha,
                            row_number() OVER (ORDER BY s.id) AS seq
                        FROM ticketing_seat s
                        JOIN ticketing_section sec ON sec.id = s.section_id
                        WHERE s.event_id = %s
                        ORDER BY s.id
                        LIMIT %s
                    )
                    INSERT INTO ticketing_booking (
                        id, booking_code, event_id, user_id, hold_id, status, payment_ref,
                        coupon_code, gross_poisha, early_bird_poisha, subtotal_poisha,
                        discount_poisha, discount_source, service_fee_poisha, vat_poisha,
                        payable_raw_poisha, payable_poisha, payable_bdt, total_refunded_poisha,
                        alert_reason, created_at, paid_at, cancelled_at
                    )
                    SELECT
                        gen_random_uuid(),
                        'BMK-' || lpad(ts.seq::text, 7, '0'),
                        %s::bigint,
                        bu.id,
                        NULL,
                        CASE WHEN (ts.seq %% 50) = 0 THEN 'cancelled' ELSE 'paid' END,
                        'BMKPAY-' || lpad(ts.seq::text, 7, '0'),
                        NULL,
                        ts.base_price_poisha,
                        0,
                        ts.base_price_poisha,
                        0,
                        NULL,
                        4000,
                        ((ts.base_price_poisha + 4000) * 500 / 10000)::bigint,
                        (ts.base_price_poisha + 4000 + ((ts.base_price_poisha + 4000) * 500 / 10000))::bigint,
                        (((ts.base_price_poisha + 4000 + ((ts.base_price_poisha + 4000) * 500 / 10000)) + 50) / 100 * 100)::bigint,
                        (((ts.base_price_poisha + 4000 + ((ts.base_price_poisha + 4000) * 500 / 10000)) + 50) / 100)::bigint,
                        CASE WHEN (ts.seq %% 50) = 0 THEN (ts.base_price_poisha * 9000 / 10000)::bigint ELSE 0 END,
                        '',
                        ts_paid.val,
                        ts_paid.val,
                        CASE WHEN (ts.seq %% 50) = 0 THEN ts_paid.val + interval '2 hours' ELSE NULL END
                    FROM target_seats ts
                    CROSS JOIN user_cnt uc
                    JOIN bench_users bu ON bu.rn = ((ts.seq - 1) %% uc.cnt) + 1
                    CROSS JOIN LATERAL (
                        SELECT (
                            TIMESTAMPTZ '2026-10-01 00:00:00+06:00'
                            + (
                                CASE
                                    WHEN ((ts.seq %% 60) IN (12, 25, 38, 51)) THEN ((ts.seq %% 60) - 1)
                                    ELSE (ts.seq %% 60)
                                END
                            ) * interval '1 day'
                            + ((ts.seq * 37) %% 86400) * interval '1 second'
                        ) AS val
                    ) ts_paid
                    """,
                    [event.id, count, event.id],
                )

                # Step 2: Bulk-insert matching 200,000 booking_seats using booking_code ordinal
                cur.execute(
                    """
                    WITH target_seats AS (
                        SELECT
                            s.id AS seat_id,
                            s.section_id,
                            row_number() OVER (ORDER BY s.id) AS seq
                        FROM ticketing_seat s
                        WHERE s.event_id = %s
                        ORDER BY s.id
                        LIMIT %s
                    )
                    INSERT INTO ticketing_booking_seat (
                        booking_id, event_id, section_id, seat_id, status,
                        base_price_poisha, early_bird_discount_poisha,
                        allocated_booking_discount_poisha, net_price_poisha,
                        refund_bps, refund_poisha, cancelled_at
                    )
                    SELECT
                        b.id,
                        b.event_id,
                        ts.section_id,
                        ts.seat_id,
                        CASE WHEN b.status = 'cancelled' THEN 'cancelled' ELSE 'active' END,
                        b.gross_poisha,
                        0,
                        0,
                        b.gross_poisha,
                        CASE WHEN b.status = 'cancelled' THEN 9000 ELSE 0 END,
                        b.total_refunded_poisha,
                        b.cancelled_at
                    FROM target_seats ts
                    JOIN ticketing_booking b
                      ON b.booking_code = 'BMK-' || lpad(ts.seq::text, 7, '0')
                    WHERE b.event_id = %s
                    """,
                    [event.id, count, event.id],
                )

                cur.execute("ANALYZE ticketing_booking;")
                cur.execute("ANALYZE ticketing_booking_seat;")
                cur.execute("ANALYZE ticketing_seat;")

        elapsed = time.perf_counter() - t0
        self.stdout.write(
            self.style.SUCCESS(
                f"Seeded benchmark event '{slug}' (id={event.id}) with {count:,} bookings in {elapsed:.2f}s."
            )
        )
