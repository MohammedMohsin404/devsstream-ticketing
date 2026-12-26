"""Booking creation (pending_payment only!), coupon re-pricing on active hold, and cancellations."""

from __future__ import annotations

import secrets
from typing import Any

from django.db import transaction
from django.db.models import F

from common.clock import get_now
from pricing.engine import calculate_seat_refunds, price_booking
from ticketing.models import (
    Booking,
    BookingSeat,
    Event,
    Hold,
    HoldSeat,
    Payment,
    Seat,
    Ticket,
)
from ticketing.services.holds import serialize_hold, serialize_quote
from ticketing.services.pricing_loader import (
    build_fee_config,
    build_seat_inputs,
    load_coupon_rule,
    load_promotion_rules,
    load_refund_tiers,
)
from ticketing.services.realtime import broadcast_organizer_alert, broadcast_seat_update


class BookingError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def apply_coupon_to_hold(*, user, hold_id: str, coupon_code: str | None) -> dict[str, Any]:
    """Re-price an active hold with an updated coupon code using the hold's ORIGINAL created_at timestamp."""
    now = get_now()
    clean_coupon = (coupon_code or "").strip().upper() or None

    with transaction.atomic():
        hold = (
            Hold.objects.select_for_update()
            .select_related("event")
            .filter(id=hold_id, user=user)
            .first()
        )
        if hold is None:
            raise BookingError(404, "Hold not found.")
        if hold.status != Hold.Status.ACTIVE or hold.expires_at <= now:
            if hold.status == Hold.Status.ACTIVE and hold.expires_at <= now:
                hold.status = Hold.Status.EXPIRED
                hold.save(update_fields=["status"])
                HoldSeat.objects.filter(hold=hold, is_active=True).update(is_active=False)
            raise BookingError(410, "This hold has expired. Please select your seats again.")

        # If a pending_payment booking already exists for this hold, block silent price drift
        if Booking.objects.filter(hold=hold).exists():
            raise BookingError(409, "Checkout already initiated for this hold; coupon cannot be changed.")

        hold_seats = list(
            HoldSeat.objects.select_related("seat__row", "seat__section")
            .filter(hold=hold, is_active=True)
            .order_by("seat__row__sort_order", "seat__seat_number")
        )
        seats = [hs.seat for hs in hold_seats]
        promotions = load_promotion_rules(hold.event)
        coupon = load_coupon_rule(hold.event, clean_coupon)
        fee_config = build_fee_config(hold.event)

        # IMPORTANT: prices remain locked to hold.created_at!
        quote = price_booking(
            build_seat_inputs(seats),
            promotions,
            coupon,
            hold.created_at,
            fee_config=fee_config,
        )

        hold.coupon_code = clean_coupon
        hold.gross_poisha = quote.gross_poisha
        hold.early_bird_poisha = quote.early_bird_poisha
        hold.subtotal_poisha = quote.subtotal_poisha
        hold.discount_poisha = quote.discount_poisha
        hold.discount_source = quote.discount_source
        hold.service_fee_poisha = quote.service_fee_poisha
        hold.vat_poisha = quote.vat_poisha
        hold.payable_raw_poisha = quote.payable_raw_poisha
        hold.payable_poisha = quote.payable_poisha
        hold.payable_bdt = quote.payable_bdt
        hold.save()

        by_seat_id = {sb.seat_id: sb for sb in quote.seat_breakdowns}
        for hs in hold_seats:
            sb = by_seat_id[hs.seat_id]
            hs.base_price_poisha = sb.base_price_poisha
            hs.early_bird_discount_poisha = sb.early_bird_discount_poisha
            hs.allocated_booking_discount_poisha = sb.allocated_booking_discount_poisha
            hs.net_price_poisha = sb.net_price_poisha
            hs.save()

        return serialize_hold(hold, serialize_quote(quote), now)


def create_booking_from_hold(*, user, hold_id: str, coupon_code: str | None = None) -> Booking:
    """Create (or return existing) pending_payment Booking from an active Hold.

    NOTE: This NEVER marks a booking `paid`. Only verified webhooks can confirm payment!
    """
    now = get_now()

    with transaction.atomic():
        hold = (
            Hold.objects.select_for_update()
            .select_related("event")
            .filter(id=hold_id, user=user)
            .first()
        )
        if hold is None:
            raise BookingError(404, "Hold not found.")

        existing = Booking.objects.filter(hold=hold).first()
        if existing is not None:
            return existing

        if hold.status != Hold.Status.ACTIVE or hold.expires_at <= now:
            if hold.status == Hold.Status.ACTIVE and hold.expires_at <= now:
                hold.status = Hold.Status.EXPIRED
                hold.save(update_fields=["status"])
                HoldSeat.objects.filter(hold=hold, is_active=True).update(is_active=False)
            raise BookingError(410, "This hold has expired. Please return to the seat map and try again.")

        hold_seats = list(
            HoldSeat.objects.select_related("seat__row", "seat__section")
            .filter(hold=hold, is_active=True)
            .order_by("seat__row__sort_order", "seat__seat_number")
        )
        if not hold_seats:
            raise BookingError(400, "No active seats found on this hold.")

        # Apply coupon if explicitly passed and different from hold.coupon_code
        if coupon_code is not None:
            clean_coupon = coupon_code.strip().upper() or None
            if clean_coupon != hold.coupon_code:
                promotions = load_promotion_rules(hold.event)
                coupon = load_coupon_rule(hold.event, clean_coupon)
                fee_config = build_fee_config(hold.event)
                quote = price_booking(
                    build_seat_inputs([hs.seat for hs in hold_seats]),
                    promotions,
                    coupon,
                    hold.created_at,
                    fee_config=fee_config,
                )
                hold.coupon_code = clean_coupon
                hold.gross_poisha = quote.gross_poisha
                hold.early_bird_poisha = quote.early_bird_poisha
                hold.subtotal_poisha = quote.subtotal_poisha
                hold.discount_poisha = quote.discount_poisha
                hold.discount_source = quote.discount_source
                hold.service_fee_poisha = quote.service_fee_poisha
                hold.vat_poisha = quote.vat_poisha
                hold.payable_raw_poisha = quote.payable_raw_poisha
                hold.payable_poisha = quote.payable_poisha
                hold.payable_bdt = quote.payable_bdt
                hold.save()
                by_seat_id = {sb.seat_id: sb for sb in quote.seat_breakdowns}
                for hs in hold_seats:
                    sb = by_seat_id[hs.seat_id]
                    hs.base_price_poisha = sb.base_price_poisha
                    hs.early_bird_discount_poisha = sb.early_bird_discount_poisha
                    hs.allocated_booking_discount_poisha = sb.allocated_booking_discount_poisha
                    hs.net_price_poisha = sb.net_price_poisha
                    hs.save()

        token = secrets.token_hex(4).upper()
        booking_code = f"BKG-{token}"
        payment_ref = f"PAY-{token}"

        booking = Booking.objects.create(
            booking_code=booking_code,
            event=hold.event,
            user=user,
            hold=hold,
            status=Booking.Status.PENDING_PAYMENT,
            payment_ref=payment_ref,
            coupon_code=hold.coupon_code,
            gross_poisha=hold.gross_poisha,
            early_bird_poisha=hold.early_bird_poisha,
            subtotal_poisha=hold.subtotal_poisha,
            discount_poisha=hold.discount_poisha,
            discount_source=hold.discount_source,
            service_fee_poisha=hold.service_fee_poisha,
            vat_poisha=hold.vat_poisha,
            payable_raw_poisha=hold.payable_raw_poisha,
            payable_poisha=hold.payable_poisha,
            payable_bdt=hold.payable_bdt,
            created_at=now,
        )

        BookingSeat.objects.bulk_create(
            [
                BookingSeat(
                    booking=booking,
                    event=hold.event,
                    section_id=hs.seat.section_id,
                    seat_id=hs.seat_id,
                    status=BookingSeat.Status.PENDING,
                    base_price_poisha=hs.base_price_poisha,
                    early_bird_discount_poisha=hs.early_bird_discount_poisha,
                    allocated_booking_discount_poisha=hs.allocated_booking_discount_poisha,
                    net_price_poisha=hs.net_price_poisha,
                )
                for hs in hold_seats
            ]
        )

        Payment.objects.create(
            booking=booking,
            payment_ref=payment_ref,
            status=Payment.Status.INITIATED,
            amount_bdt=booking.payable_bdt,
            expected_bdt=booking.payable_bdt,
            created_at=now,
            updated_at=now,
        )
        return booking


def preview_cancel_refund(*, user, booking_id: str, seat_labels: list[str] | None = None) -> dict[str, Any]:
    now = get_now()
    booking = (
        Booking.objects.select_related("event")
        .filter(id=booking_id, user=user)
        .first()
    )
    if booking is None:
        raise BookingError(404, "Booking not found.")
    if booking.status not in (Booking.Status.PAID, Booking.Status.PARTIALLY_CANCELLED):
        raise BookingError(400, "Only paid bookings can be cancelled for refund preview.")

    active_seats = list(
        BookingSeat.objects.select_related("seat")
        .filter(booking=booking, status=BookingSeat.Status.ACTIVE)
        .order_by("seat__row__sort_order", "seat__seat_number")
    )
    if seat_labels:
        wanted = {lbl.strip().upper() for lbl in seat_labels}
        selected = [bs for bs in active_seats if bs.seat.label.upper() in wanted]
    else:
        selected = active_seats

    tiers = load_refund_tiers(booking.event)
    tier, quotes, total_refund = calculate_seat_refunds(
        [(bs.seat_id, bs.seat.label, bs.net_price_poisha) for bs in selected],
        booking.event.starts_at,
        now,
        tiers,
    )
    return {
        "booking_id": str(booking.id),
        "booking_code": booking.booking_code,
        "cancel_at": now.isoformat(),
        "event_starts_at": booking.event.starts_at.isoformat(),
        "refund_bps": tier.refund_bps,
        "refund_percent": tier.refund_bps // 100,
        "tier_min_hours": tier.min_hours_before_event,
        "total_refund_poisha": total_refund,
        "seats": [
            {
                "seat_id": q.seat_id,
                "label": q.seat_label,
                "net_price_poisha": q.net_price_poisha,
                "refund_bps": q.refund_bps,
                "refund_poisha": q.refund_poisha,
            }
            for q in quotes
        ],
    }


def cancel_booking_seats(*, user, booking_id: str, seat_labels: list[str] | None = None) -> dict[str, Any]:
    """Cancel some or all active seats of a paid booking and immediately free them for sale."""
    now = get_now()
    with transaction.atomic():
        booking = (
            Booking.objects.select_for_update()
            .select_related("event")
            .filter(id=booking_id, user=user)
            .first()
        )
        if booking is None:
            raise BookingError(404, "Booking not found.")
        if booking.status not in (Booking.Status.PAID, Booking.Status.PARTIALLY_CANCELLED):
            raise BookingError(400, f"Cannot cancel seats on a booking in status '{booking.status}'.")

        active_seats = list(
            BookingSeat.objects.select_for_update(of=("self",))
            .select_related("seat")
            .filter(booking=booking, status=BookingSeat.Status.ACTIVE)
            .order_by("seat__row__sort_order", "seat__seat_number")
        )
        if not active_seats:
            raise BookingError(400, "No active seats remaining to cancel.")

        if seat_labels:
            wanted = {lbl.strip().upper() for lbl in seat_labels}
            to_cancel = [bs for bs in active_seats if bs.seat.label.upper() in wanted]
            if len(to_cancel) != len(wanted):
                raise BookingError(400, "One or more requested seats are not active on this booking.")
        else:
            to_cancel = active_seats

        tiers = load_refund_tiers(booking.event)
        tier, quotes, total_refund = calculate_seat_refunds(
            [(bs.seat_id, bs.seat.label, bs.net_price_poisha) for bs in to_cancel],
            booking.event.starts_at,
            now,
            tiers,
        )
        quote_by_seat_id = {q.seat_id: q for q in quotes}

        for bs in to_cancel:
            q = quote_by_seat_id[bs.seat_id]
            bs.status = BookingSeat.Status.CANCELLED
            bs.refund_bps = q.refund_bps
            bs.refund_poisha = q.refund_poisha
            bs.cancelled_at = now
            bs.save(update_fields=["status", "refund_bps", "refund_poisha", "cancelled_at"])
            Ticket.objects.filter(booking_seat=bs).update(status=Ticket.Status.CANCELLED)

        remaining_active = len(active_seats) - len(to_cancel)
        booking.total_refunded_poisha += total_refund
        booking.status = (
            Booking.Status.CANCELLED if remaining_active == 0 else Booking.Status.PARTIALLY_CANCELLED
        )
        booking.cancelled_at = now
        booking.save(update_fields=["total_refunded_poisha", "status", "cancelled_at"])

        Event.objects.filter(pk=booking.event_id).update(seat_state_version=F("seat_state_version") + 1)
        new_ver = Event.objects.values_list("seat_state_version", flat=True).get(pk=booking.event_id)

        delta = [
            {
                "seat_id": bs.seat_id,
                "label": bs.seat.label,
                "state": "available",
                "expires_at": None,
                "holder_id": None,
            }
            for bs in to_cancel
        ]
        transaction.on_commit(
            lambda: broadcast_seat_update(booking.event_id, new_ver, delta, reason="seats_cancelled")
        )
        transaction.on_commit(
            lambda: broadcast_organizer_alert(
                booking.event_id,
                {
                    "kind": "seats_cancelled",
                    "booking_code": booking.booking_code,
                    "refund_poisha": total_refund,
                    "seats": [bs.seat.label for bs in to_cancel],
                },
            )
        )

        return {
            "booking_id": str(booking.id),
            "booking_code": booking.booking_code,
            "booking_status": booking.status,
            "refund_bps": tier.refund_bps,
            "refund_percent": tier.refund_bps // 100,
            "cancelled_seats": [bs.seat.label for bs in to_cancel],
            "refund_poisha": total_refund,
            "total_refunded_poisha": booking.total_refunded_poisha,
            "cancelled_at": now.isoformat(),
        }
