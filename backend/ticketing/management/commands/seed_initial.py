"""Idempotent seed command for Appendix A (Dhaka Winter Concert) and test accounts."""

from __future__ import annotations

import os
from datetime import datetime

from django.core.management.base import BaseCommand
from django.db import transaction

from common.clock import DHAKA_TZ
from ticketing.models import (
    Coupon,
    Event,
    Promotion,
    RefundTier,
    Row,
    Seat,
    Section,
    User,
)


def seed_dhaka_winter_concert(organizer: User) -> Event:
    """Create/update Dhaka Winter Concert matching Appendix A exactly (all rules in PostgreSQL)."""
    starts_at = datetime(2027, 1, 15, 19, 0, 0, tzinfo=DHAKA_TZ)
    event, _ = Event.objects.update_or_create(
        slug="dhaka-winter-concert",
        defaults={
            "title": "Dhaka Winter Concert",
            "subtitle": "Live Arena Night — Contiguous Seating, Dynamic Pricing & Instant Tickets",
            "venue_name": "Bangladesh Army Stadium Pavilion, Dhaka",
            "starts_at": starts_at,
            "timezone_name": "Asia/Dhaka",
            "organizer": organizer,
            "max_seats_per_booking": 6,
            "hold_duration_seconds": 480,  # 8 minutes
            "service_fee_bps": 250,  # 2.5%
            "service_fee_min_poisha": 4_000,  # 40 BDT
            "service_fee_max_poisha": 15_000,  # 150 BDT
            "vat_bps": 500,  # 5%
            "is_published": True,
            "is_benchmark": False,
        },
    )

    section_specs = [
        ("VIP", "VIP Front Arena", 1, 350_000, "#7c3aed", ["A", "B"], 10),
        ("GOLD", "Gold Center Bowl", 2, 225_000, "#b45309", ["C", "D", "E", "F"], 12),
        ("SILVER", "Silver Grandstand", 3, 127_500, "#0f766e", ["G", "H", "J", "K", "L", "M"], 15),
    ]

    row_sort = 1
    for code, name, sort_order, price_poisha, accent_color, row_codes, seats_per_row in section_specs:
        section, _ = Section.objects.update_or_create(
            event=event,
            code=code,
            defaults={
                "name": name,
                "sort_order": sort_order,
                "base_price_poisha": price_poisha,
                "accent_color": accent_color,
            },
        )
        for row_code in row_codes:
            row, _ = Row.objects.update_or_create(
                event=event,
                code=row_code,
                defaults={
                    "section": section,
                    "sort_order": row_sort,
                    "seat_count": seats_per_row,
                },
            )
            row_sort += 1
            existing_nums = set(Seat.objects.filter(row=row).values_list("seat_number", flat=True))
            to_create = [
                Seat(
                    event=event,
                    section=section,
                    row=row,
                    seat_number=num,
                    label=f"{row_code}-{num}",
                )
                for num in range(1, seats_per_row + 1)
                if num not in existing_nums
            ]
            if to_create:
                Seat.objects.bulk_create(to_create)

    # P1 Early Bird: 12% off GOLD and SILVER before 2027-01-01 00:00:00+06:00
    Promotion.objects.update_or_create(
        event=event,
        code="P1_EARLY_BIRD",
        defaults={
            "name": "Early Bird (12% off GOLD & SILVER)",
            "kind": Promotion.Kind.EARLY_BIRD_SEAT,
            "discount_bps": 1200,
            "eligible_section_codes": ["GOLD", "SILVER"],
            "min_seats": 1,
            "max_discount_poisha": None,
            "starts_at": None,
            "ends_at": datetime(2027, 1, 1, 0, 0, 0, tzinfo=DHAKA_TZ),
            "is_active": True,
        },
    )

    # P2 Group Booking: >= 4 seats -> 8% off subtotal
    Promotion.objects.update_or_create(
        event=event,
        code="P2_GROUP",
        defaults={
            "name": "Group Discount (8% off 4+ seats)",
            "kind": Promotion.Kind.GROUP_BOOKING,
            "discount_bps": 800,
            "eligible_section_codes": [],
            "min_seats": 4,
            "max_discount_poisha": None,
            "starts_at": None,
            "ends_at": None,
            "is_active": True,
        },
    )

    # P3 Coupon STAGE15: 15% off subtotal, capped at 600 BDT, min subtotal 5,000 BDT, before 2027-01-10
    Coupon.objects.update_or_create(
        event=event,
        code="STAGE15",
        defaults={
            "description": "15% off orders of 5,000 BDT+ (max 600 BDT) before 10 Jan 2027",
            "discount_bps": 1500,
            "min_subtotal_poisha": 500_000,
            "max_discount_poisha": 60_000,
            "starts_at": None,
            "ends_at": datetime(2027, 1, 10, 0, 0, 0, tzinfo=DHAKA_TZ),
            "is_active": True,
        },
    )

    # Refund tiers
    for min_hours, bps, label in [
        (72, 9000, "72+ hours before event: 90% of seat net price"),
        (24, 5000, "24–71h59m before event: 50% of seat net price"),
        (0, 0, "Less than 24 hours before event: 0% refundable"),
    ]:
        RefundTier.objects.update_or_create(
            event=event,
            min_hours_before_event=min_hours,
            defaults={"refund_bps": bps, "label": label},
        )

    return event


class Command(BaseCommand):
    help = "Seed Appendix A (Dhaka Winter Concert) and default test customer/organizer accounts."

    @transaction.atomic
    def handle(self, *args, **options):
        org_email = os.environ.get("SEED_ORGANIZER_EMAIL", "organizer@example.com").lower()
        org_password = os.environ.get("SEED_ORGANIZER_PASSWORD", "Organizer123!")
        cust1_email = os.environ.get("SEED_CUSTOMER_EMAIL", "customer@example.com").lower()
        cust1_password = os.environ.get("SEED_CUSTOMER_PASSWORD", "Customer123!")
        cust2_email = os.environ.get("SEED_CUSTOMER2_EMAIL", "customer2@example.com").lower()
        cust2_password = os.environ.get("SEED_CUSTOMER2_PASSWORD", "Customer123!")

        organizer, created = User.objects.get_or_create(
            email=org_email,
            defaults={
                "username": org_email,
                "role": User.Role.ORGANIZER,
                "full_name": "Dhaka Live Organizer",
                "is_staff": True,
            },
        )
        if created or not organizer.check_password(org_password):
            organizer.set_password(org_password)
            organizer.role = User.Role.ORGANIZER
            organizer.save()

        for email, pwd, name in [
            (cust1_email, cust1_password, "Rafiq Ahmed"),
            (cust2_email, cust2_password, "Nadia Islam"),
        ]:
            user, u_created = User.objects.get_or_create(
                email=email,
                defaults={"username": email, "role": User.Role.CUSTOMER, "full_name": name},
            )
            if u_created or not user.check_password(pwd):
                user.set_password(pwd)
                user.role = User.Role.CUSTOMER
                user.save()

        event = seed_dhaka_winter_concert(organizer)
        self.stdout.write(
            self.style.SUCCESS(
                f"Seeded event '{event.title}' (id={event.id}, {event.seats.count()} seats) "
                f"+ organizer ({org_email}) & customers ({cust1_email}, {cust2_email})."
            )
        )
