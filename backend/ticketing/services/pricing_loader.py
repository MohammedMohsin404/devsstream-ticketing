"""Helpers to build pure pricing inputs from PostgreSQL rows (zero hardcoded venue rules)."""

from __future__ import annotations

from typing import Sequence

from pricing.engine import (
    CouponRule,
    FeeConfig,
    PricedSeatInput,
    PromotionRule,
    RefundTierRule,
)
from ticketing.models import Coupon, Event, Promotion, RefundTier, Seat


def build_fee_config(event: Event) -> FeeConfig:
    return FeeConfig(
        service_fee_bps=event.service_fee_bps,
        service_fee_min_poisha=event.service_fee_min_poisha,
        service_fee_max_poisha=event.service_fee_max_poisha,
        vat_bps=event.vat_bps,
    )


def build_seat_inputs(seats: Sequence[Seat]) -> list[PricedSeatInput]:
    return [
        PricedSeatInput(
            seat_id=seat.id,
            seat_label=seat.label,
            row_code=seat.row.code,
            row_sort_order=seat.row.sort_order,
            seat_number=seat.seat_number,
            section_code=seat.section.code,
            base_price_poisha=seat.section.base_price_poisha,
        )
        for seat in seats
    ]


def load_promotion_rules(event: Event) -> list[PromotionRule]:
    promos = Promotion.objects.filter(event=event, is_active=True).order_by("id")
    return [
        PromotionRule(
            code=p.code,
            name=p.name,
            kind=p.kind,
            discount_bps=p.discount_bps,
            eligible_section_codes=frozenset(p.eligible_section_codes or []),
            min_seats=p.min_seats,
            max_discount_poisha=p.max_discount_poisha,
            starts_at=p.starts_at,
            ends_at=p.ends_at,
            is_active=p.is_active,
        )
        for p in promos
    ]


def load_coupon_rule(event: Event, coupon_code: str | None) -> CouponRule | None:
    if not coupon_code:
        return None
    normalized = coupon_code.strip().upper()
    if not normalized:
        return None
    coupon = Coupon.objects.filter(event=event, code__iexact=normalized).first()
    if coupon is None:
        return None
    return CouponRule(
        code=coupon.code,
        discount_bps=coupon.discount_bps,
        min_subtotal_poisha=coupon.min_subtotal_poisha,
        max_discount_poisha=coupon.max_discount_poisha,
        starts_at=coupon.starts_at,
        ends_at=coupon.ends_at,
        is_active=coupon.is_active,
    )


def load_refund_tiers(event: Event) -> list[RefundTierRule]:
    tiers = RefundTier.objects.filter(event=event).order_by("-min_hours_before_event")
    return [
        RefundTierRule(
            min_hours_before_event=t.min_hours_before_event,
            refund_bps=t.refund_bps,
        )
        for t in tiers
    ]
