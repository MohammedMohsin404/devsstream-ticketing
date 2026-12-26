"""Pure pricing and refund engine.

Guarantees:
- Zero database calls.
- Zero global state reads.
- Zero system clock calls (`at` is explicitly passed in).
- Zero floating-point math (strictly integer poisha, 1 BDT = 100 poisha).
- Zero hardcoded venue/section/promotion/coupon names or prices.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Sequence

from common.money import (
    pct_of_poisha,
    poisha_to_bdt_int,
    round_poisha_to_whole_bdt_poisha,
)


@dataclass(frozen=True, slots=True)
class PricedSeatInput:
    """Immutable seat input passed into price_booking."""

    seat_id: int
    seat_label: str  # e.g. "C-1"
    row_code: str  # e.g. "C"
    row_sort_order: int  # deterministic ordering (e.g. A=1, B=2, C=3)
    seat_number: int  # e.g. 1
    section_code: str  # e.g. "GOLD"
    base_price_poisha: int  # integer poisha


@dataclass(frozen=True, slots=True)
class PromotionRule:
    """Data-driven promotion loaded from PostgreSQL.

    Supported kinds:
    - "early_bird_seat": per-seat percentage off eligible_section_codes when starts_at <= at < ends_at
    - "group_booking": percentage off subtotal when len(seats) >= min_seats and starts_at <= at < ends_at
    """

    code: str
    name: str
    kind: str  # "early_bird_seat" | "group_booking"
    discount_bps: int  # basis points (e.g. 1200 = 12%, 800 = 8%)
    eligible_section_codes: frozenset[str] = frozenset()
    min_seats: int = 1
    max_discount_poisha: int | None = None
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    is_active: bool = True

    def is_valid_at(self, at: datetime) -> bool:
        if not self.is_active:
            return False
        if self.starts_at is not None and at < self.starts_at:
            return False
        if self.ends_at is not None and at >= self.ends_at:
            return False
        return True


@dataclass(frozen=True, slots=True)
class CouponRule:
    """Data-driven coupon loaded from PostgreSQL."""

    code: str
    discount_bps: int  # basis points (e.g. 1500 = 15%)
    min_subtotal_poisha: int = 0
    max_discount_poisha: int | None = None
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    is_active: bool = True

    def is_valid(self, subtotal_poisha: int, at: datetime) -> bool:
        if not self.is_active:
            return False
        if self.starts_at is not None and at < self.starts_at:
            return False
        if self.ends_at is not None and at >= self.ends_at:
            return False
        if subtotal_poisha < self.min_subtotal_poisha:
            return False
        return True


@dataclass(frozen=True, slots=True)
class FeeConfig:
    """Data-driven service fee and VAT rules (stored on Event in PostgreSQL)."""

    service_fee_bps: int = 250  # 2.5%
    service_fee_min_poisha: int = 4_000  # 40 BDT
    service_fee_max_poisha: int = 15_000  # 150 BDT
    vat_bps: int = 500  # 5%


@dataclass(frozen=True, slots=True)
class RefundTierRule:
    """Data-driven refund tier stored in PostgreSQL."""

    min_hours_before_event: int
    refund_bps: int  # basis points (e.g. 9000 = 90%, 5000 = 50%, 0 = 0%)


@dataclass(frozen=True, slots=True)
class SeatPriceBreakdown:
    """Exact per-seat monetary breakdown after early bird and allocated booking discount."""

    seat_id: int
    seat_label: str
    row_code: str
    row_sort_order: int
    seat_number: int
    section_code: str
    base_price_poisha: int
    early_bird_discount_poisha: int
    post_early_bird_poisha: int
    allocated_booking_discount_poisha: int
    net_price_poisha: int


@dataclass(frozen=True, slots=True)
class PriceQuote:
    """Complete deterministic price calculation result in integer poisha."""

    gross_poisha: int
    early_bird_poisha: int
    subtotal_poisha: int
    discount_poisha: int
    discount_source: str | None  # promotion code, coupon code, or None
    discount_source_type: str | None  # "promotion" | "coupon" | None
    after_discount_poisha: int
    service_fee_poisha: int
    vat_poisha: int
    payable_raw_poisha: int
    payable_poisha: int  # rounded half-up to whole BDT (multiple of 100 poisha)
    payable_bdt: int  # integer whole BDT
    applied_coupon_code: str | None
    coupon_rejected_reason: str | None
    seat_breakdowns: tuple[SeatPriceBreakdown, ...]


@dataclass(frozen=True, slots=True)
class SeatRefundQuote:
    """Refund calculation for a single seat."""

    seat_id: int
    seat_label: str
    net_price_poisha: int
    refund_bps: int
    refund_poisha: int
    tier_min_hours: int


def _seat_sort_key(seat: PricedSeatInput) -> tuple[int, str, int, int]:
    """Deterministic tie-break key: earlier row, then lower seat number."""
    return (seat.row_sort_order, seat.row_code, seat.seat_number, seat.seat_id)


def _allocate_discount_largest_remainder(
    seats_with_post_eb: list[tuple[PricedSeatInput, int, int]],
    subtotal_poisha: int,
    total_discount_poisha: int,
) -> dict[int, int]:
    """Allocate total_discount_poisha proportionally across seats using largest remainder.

    Tie-break: earlier row (row_sort_order, row_code), then lower seat_number.
    Invariant: sum(allocations.values()) == total_discount_poisha.
    """
    if total_discount_poisha <= 0 or subtotal_poisha <= 0 or not seats_with_post_eb:
        return {seat.seat_id: 0 for seat, _, _ in seats_with_post_eb}

    # Exact share = total_discount_poisha * post_eb_poisha / subtotal_poisha
    entries: list[tuple[int, int, int, str, int, int]] = []
    allocated_sum = 0
    allocations: dict[int, int] = {}

    for seat, _eb, post_eb in seats_with_post_eb:
        numerator = total_discount_poisha * post_eb
        floor_share, remainder = divmod(numerator, subtotal_poisha)
        allocations[seat.seat_id] = floor_share
        allocated_sum += floor_share
        # Sort key: largest remainder DESC, then earlier row ASC, lower seat number ASC
        entries.append(
            (-remainder, seat.row_sort_order, seat.seat_number, seat.row_code, seat.seat_id, post_eb)
        )

    leftover = total_discount_poisha - allocated_sum
    entries.sort(key=lambda item: (item[0], item[1], item[3], item[2], item[4]))

    idx = 0
    while leftover > 0 and entries:
        _, _, _, _, seat_id, _ = entries[idx]
        allocations[seat_id] += 1
        leftover -= 1
        idx = (idx + 1) % len(entries)

    return allocations


def price_booking(
    seats: Sequence[PricedSeatInput],
    promotions: Sequence[PromotionRule],
    coupon: CouponRule | None,
    at: datetime,
    fee_config: FeeConfig | None = None,
) -> PriceQuote:
    """Pure pricing function computing exact booking price in integer poisha.

    Calculation order:
      1. Gross = sum(base_price_poisha)
      2. Early bird per seat (early_bird_seat promotion matching section & time window)
         subtotal = gross - early_bird
      3. Booking discount: pick the single largest valid candidate among group_booking
         promotions and the supplied coupon. On a tie, promotion beats coupon.
      4. Service fee = fee_bps of (subtotal - discount), clamped to [min, max].
      5. VAT = vat_bps of (subtotal - discount + service_fee).
      6. Payable = (subtotal - discount + service_fee + VAT), rounded half-up to whole BDT.
    """
    if at.tzinfo is None:
        raise ValueError("'at' timestamp must be timezone-aware")

    cfg = fee_config or FeeConfig()
    ordered_seats = sorted(seats, key=_seat_sort_key)

    if not ordered_seats:
        return PriceQuote(
            gross_poisha=0,
            early_bird_poisha=0,
            subtotal_poisha=0,
            discount_poisha=0,
            discount_source=None,
            discount_source_type=None,
            after_discount_poisha=0,
            service_fee_poisha=0,
            vat_poisha=0,
            payable_raw_poisha=0,
            payable_poisha=0,
            payable_bdt=0,
            applied_coupon_code=None,
            coupon_rejected_reason=None,
            seat_breakdowns=(),
        )

    # Active early-bird seat promotions (if multiple apply to a section, take the largest bps)
    eb_promos = [
        p for p in promotions if p.kind == "early_bird_seat" and p.is_valid_at(at)
    ]

    gross_poisha = 0
    early_bird_poisha = 0
    seats_with_post_eb: list[tuple[PricedSeatInput, int, int]] = []

    for seat in ordered_seats:
        gross_poisha += seat.base_price_poisha
        seat_eb = 0
        for promo in eb_promos:
            if not promo.eligible_section_codes or seat.section_code in promo.eligible_section_codes:
                candidate = pct_of_poisha(seat.base_price_poisha, promo.discount_bps)
                if promo.max_discount_poisha is not None:
                    candidate = min(candidate, promo.max_discount_poisha)
                if candidate > seat_eb:
                    seat_eb = candidate
        post_eb = seat.base_price_poisha - seat_eb
        early_bird_poisha += seat_eb
        seats_with_post_eb.append((seat, seat_eb, post_eb))

    subtotal_poisha = gross_poisha - early_bird_poisha

    # Step 3: Evaluate booking-level discounts (pick largest; tie -> promotion beats coupon)
    best_discount = 0
    best_source: str | None = None
    best_source_type: str | None = None  # "promotion" | "coupon"

    group_promos = [
        p for p in promotions if p.kind == "group_booking" and p.is_valid_at(at)
    ]
    for promo in group_promos:
        if len(ordered_seats) >= promo.min_seats:
            candidate = pct_of_poisha(subtotal_poisha, promo.discount_bps)
            if promo.max_discount_poisha is not None:
                candidate = min(candidate, promo.max_discount_poisha)
            if candidate > best_discount:
                best_discount = candidate
                best_source = promo.code
                best_source_type = "promotion"

    coupon_rejected_reason: str | None = None
    applied_coupon_code: str | None = None

    if coupon is not None:
        if not coupon.is_active:
            coupon_rejected_reason = f"Coupon {coupon.code} is inactive."
        elif coupon.starts_at is not None and at < coupon.starts_at:
            coupon_rejected_reason = f"Coupon {coupon.code} is not active yet."
        elif coupon.ends_at is not None and at >= coupon.ends_at:
            coupon_rejected_reason = f"Coupon {coupon.code} has expired."
        elif subtotal_poisha < coupon.min_subtotal_poisha:
            coupon_rejected_reason = (
                f"Coupon {coupon.code} requires minimum subtotal of "
                f"{coupon.min_subtotal_poisha // 100:,} BDT."
            )
        else:
            coupon_candidate = pct_of_poisha(subtotal_poisha, coupon.discount_bps)
            if coupon.max_discount_poisha is not None:
                coupon_candidate = min(coupon_candidate, coupon.max_discount_poisha)
            # Strict '>' ensures promotion wins ties (spec: "if tied, pick P2")
            if coupon_candidate > best_discount:
                best_discount = coupon_candidate
                best_source = coupon.code
                best_source_type = "coupon"
                applied_coupon_code = coupon.code
            else:
                coupon_rejected_reason = (
                    f"Another promotion ({best_source}) gives an equal or larger discount."
                )

    after_discount_poisha = subtotal_poisha - best_discount

    # Step 4: Service fee clamped to [min, max]
    raw_fee = pct_of_poisha(after_discount_poisha, cfg.service_fee_bps)
    service_fee_poisha = max(
        cfg.service_fee_min_poisha,
        min(cfg.service_fee_max_poisha, raw_fee),
    )

    # Step 5: VAT on (subtotal - discount + service_fee)
    taxable_poisha = after_discount_poisha + service_fee_poisha
    vat_poisha = pct_of_poisha(taxable_poisha, cfg.vat_bps)

    # Step 6: Payable rounded half-up to whole BDT
    payable_raw_poisha = taxable_poisha + vat_poisha
    payable_poisha = round_poisha_to_whole_bdt_poisha(payable_raw_poisha)
    payable_bdt = poisha_to_bdt_int(payable_poisha)

    # Allocate booking discount proportionally across seats
    allocations = _allocate_discount_largest_remainder(
        seats_with_post_eb, subtotal_poisha, best_discount
    )

    breakdowns: list[SeatPriceBreakdown] = []
    net_sum = 0
    for seat, seat_eb, post_eb in seats_with_post_eb:
        alloc = allocations[seat.seat_id]
        net = post_eb - alloc
        net_sum += net
        breakdowns.append(
            SeatPriceBreakdown(
                seat_id=seat.seat_id,
                seat_label=seat.seat_label,
                row_code=seat.row_code,
                row_sort_order=seat.row_sort_order,
                seat_number=seat.seat_number,
                section_code=seat.section_code,
                base_price_poisha=seat.base_price_poisha,
                early_bird_discount_poisha=seat_eb,
                post_early_bird_poisha=post_eb,
                allocated_booking_discount_poisha=alloc,
                net_price_poisha=net,
            )
        )

    assert net_sum == after_discount_poisha, (
        f"Invariant violated: sum(seat_net_prices)={net_sum} != after_discount={after_discount_poisha}"
    )

    return PriceQuote(
        gross_poisha=gross_poisha,
        early_bird_poisha=early_bird_poisha,
        subtotal_poisha=subtotal_poisha,
        discount_poisha=best_discount,
        discount_source=best_source,
        discount_source_type=best_source_type,
        after_discount_poisha=after_discount_poisha,
        service_fee_poisha=service_fee_poisha,
        vat_poisha=vat_poisha,
        payable_raw_poisha=payable_raw_poisha,
        payable_poisha=payable_poisha,
        payable_bdt=payable_bdt,
        applied_coupon_code=applied_coupon_code,
        coupon_rejected_reason=coupon_rejected_reason,
        seat_breakdowns=tuple(breakdowns),
    )


def get_refund_tier(
    event_starts_at: datetime,
    cancel_at: datetime,
    tiers: Sequence[RefundTierRule],
) -> RefundTierRule:
    """Select the highest applicable refund tier based on time remaining before event start.

    Exact boundary is inclusive: cancel_at == event_starts_at - 72h qualifies for >= 72h tier.
    """
    if event_starts_at.tzinfo is None or cancel_at.tzinfo is None:
        raise ValueError("Timestamps must be timezone-aware")

    time_remaining = event_starts_at - cancel_at
    sorted_tiers = sorted(tiers, key=lambda t: t.min_hours_before_event, reverse=True)
    for tier in sorted_tiers:
        if time_remaining >= timedelta(hours=tier.min_hours_before_event):
            return tier
    return RefundTierRule(min_hours_before_event=0, refund_bps=0)


def calculate_seat_refunds(
    seats: Sequence[tuple[int, str, int]],  # (seat_id, seat_label, net_price_poisha)
    event_starts_at: datetime,
    cancel_at: datetime,
    tiers: Sequence[RefundTierRule],
) -> tuple[RefundTierRule, list[SeatRefundQuote], int]:
    """Compute exact integer poisha refunds per cancelled seat (service fee & VAT excluded)."""
    tier = get_refund_tier(event_starts_at, cancel_at, tiers)
    quotes: list[SeatRefundQuote] = []
    total_refund = 0
    for seat_id, seat_label, net_price_poisha in seats:
        refund_poisha = pct_of_poisha(net_price_poisha, tier.refund_bps)
        total_refund += refund_poisha
        quotes.append(
            SeatRefundQuote(
                seat_id=seat_id,
                seat_label=seat_label,
                net_price_poisha=net_price_poisha,
                refund_bps=tier.refund_bps,
                refund_poisha=refund_poisha,
                tier_min_hours=tier.min_hours_before_event,
            )
        )
    return tier, quotes, total_refund
