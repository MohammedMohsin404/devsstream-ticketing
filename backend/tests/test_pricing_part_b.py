"""Unit tests for Part B — pure pricing & refund engine (TC-08 to TC-13 + Appendix B)."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from common.clock import DHAKA_TZ
from pricing.engine import (
    CouponRule,
    FeeConfig,
    PricedSeatInput,
    PromotionRule,
    RefundTierRule,
    calculate_seat_refunds,
    price_booking,
)


def _appendix_a_seat_map() -> dict[str, PricedSeatInput]:
    specs = [
        ("VIP", 350_000, ["A", "B"], 10),
        ("GOLD", 225_000, ["C", "D", "E", "F"], 12),
        ("SILVER", 127_500, ["G", "H", "J", "K", "L", "M"], 15),
    ]
    out: dict[str, PricedSeatInput] = {}
    sid = 1
    row_order = 1
    for sec_code, price, rows, count in specs:
        for row_code in rows:
            for num in range(1, count + 1):
                label = f"{row_code}-{num}"
                out[label] = PricedSeatInput(
                    seat_id=sid,
                    seat_label=label,
                    row_code=row_code,
                    row_sort_order=row_order,
                    seat_number=num,
                    section_code=sec_code,
                    base_price_poisha=price,
                )
                sid += 1
            row_order += 1
    return out


PROMOTIONS = [
    PromotionRule(
        code="P1_EARLY_BIRD",
        name="Early Bird",
        kind="early_bird_seat",
        discount_bps=1200,
        eligible_section_codes=frozenset({"GOLD", "SILVER"}),
        ends_at=datetime(2027, 1, 1, 0, 0, 0, tzinfo=DHAKA_TZ),
    ),
    PromotionRule(
        code="P2_GROUP",
        name="Group 8%",
        kind="group_booking",
        discount_bps=800,
        min_seats=4,
    ),
]

STAGE15 = CouponRule(
    code="STAGE15",
    discount_bps=1500,
    min_subtotal_poisha=500_000,
    max_discount_poisha=60_000,
    ends_at=datetime(2027, 1, 10, 0, 0, 0, tzinfo=DHAKA_TZ),
)

FEE_CFG = FeeConfig(
    service_fee_bps=250,
    service_fee_min_poisha=4_000,
    service_fee_max_poisha=15_000,
    vat_bps=500,
)

REFUND_TIERS = [
    RefundTierRule(min_hours_before_event=72, refund_bps=9000),
    RefundTierRule(min_hours_before_event=24, refund_bps=5000),
    RefundTierRule(min_hours_before_event=0, refund_bps=0),
]

EVENT_START = datetime(2027, 1, 15, 19, 0, 0, tzinfo=DHAKA_TZ)


def test_tc08_x_before_early_bird_cutoff_with_stage15():
    seats = _appendix_a_seat_map()
    x = [seats[lbl] for lbl in ["C-1", "C-2", "G-1", "G-2", "G-3"]]
    at = datetime(2026, 12, 31, 23, 59, 59, tzinfo=DHAKA_TZ)

    q = price_booking(x, PROMOTIONS, STAGE15, at, FEE_CFG)

    assert q.early_bird_poisha == 99_900  # 999.00
    assert q.subtotal_poisha == 732_600  # 7,326.00
    assert q.discount_source == "STAGE15"
    assert q.discount_poisha == 60_000  # 600.00 (> group 586.08)
    assert q.service_fee_poisha == 15_000  # 150.00 (clamped max)
    assert q.vat_poisha == 34_380  # 343.80
    assert q.payable_bdt == 7_220
    assert q.payable_poisha == 722_000


def test_tc09_x_at_exact_early_bird_cutoff_with_stage15():
    seats = _appendix_a_seat_map()
    x = [seats[lbl] for lbl in ["C-1", "C-2", "G-1", "G-2", "G-3"]]
    at = datetime(2027, 1, 1, 0, 0, 0, tzinfo=DHAKA_TZ)

    q = price_booking(x, PROMOTIONS, STAGE15, at, FEE_CFG)

    assert q.early_bird_poisha == 0
    assert q.subtotal_poisha == 832_500  # 8,325.00
    assert q.discount_source == "P2_GROUP"
    assert q.discount_poisha == 66_600  # 666.00 wins over 600.00 cap
    assert q.service_fee_poisha == 15_000  # 150.00
    assert q.vat_poisha == 39_045  # 390.45
    assert q.payable_bdt == 8_199


def test_tc10_y_vip_group_discount():
    seats = _appendix_a_seat_map()
    y = [seats[f"A-{i}"] for i in range(1, 7)]
    at = datetime(2027, 1, 1, 0, 0, 0, tzinfo=DHAKA_TZ)

    q = price_booking(y, PROMOTIONS, STAGE15, at, FEE_CFG)

    assert q.discount_source == "P2_GROUP"
    assert q.discount_poisha == 168_000  # 1,680.00
    assert q.vat_poisha == 97_350  # 973.50
    assert q.payable_bdt == 20_444


def test_tc11_z_below_coupon_min_exact_half_up_rounding():
    seats = _appendix_a_seat_map()
    z = [seats[lbl] for lbl in ["H-1", "H-2", "H-3", "H-4"]]
    at = datetime(2026, 12, 31, 23, 59, 59, tzinfo=DHAKA_TZ)

    q = price_booking(z, PROMOTIONS, STAGE15, at, FEE_CFG)

    assert q.subtotal_poisha == 448_800  # 4,488.00
    assert q.discount_source == "P2_GROUP"
    assert q.discount_poisha == 35_904  # 359.04
    assert q.service_fee_poisha == 10_322  # 103.22
    assert q.vat_poisha == 21_161  # 211.61
    assert q.payable_bdt == 4_444


def test_tc12_net_price_largest_remainder_allocation():
    seats = _appendix_a_seat_map()
    x = [seats[lbl] for lbl in ["C-1", "C-2", "G-1", "G-2", "G-3"]]
    at = datetime(2026, 12, 31, 23, 59, 59, tzinfo=DHAKA_TZ)

    q = price_booking(x, PROMOTIONS, STAGE15, at, FEE_CFG)
    by_label = {sb.seat_label: sb.net_price_poisha for sb in q.seat_breakdowns}

    assert by_label["C-1"] == 181_783  # 1,817.83
    assert by_label["C-2"] == 181_784  # 1,817.84
    assert by_label["G-1"] == 103_011  # 1,030.11
    assert by_label["G-2"] == 103_011
    assert by_label["G-3"] == 103_011
    assert sum(by_label.values()) == 672_600  # 6,726.00 exactly


def test_tc13_refund_tier_exact_boundary():
    seats = _appendix_a_seat_map()
    x = [seats[lbl] for lbl in ["C-1", "C-2", "G-1", "G-2", "G-3"]]
    at = datetime(2026, 12, 31, 23, 59, 59, tzinfo=DHAKA_TZ)
    q = price_booking(x, PROMOTIONS, STAGE15, at, FEE_CFG)
    by_label = {sb.seat_label: sb for sb in q.seat_breakdowns}
    cancel_targets = [
        (by_label["C-1"].seat_id, "C-1", by_label["C-1"].net_price_poisha),
        (by_label["G-3"].seat_id, "G-3", by_label["G-3"].net_price_poisha),
    ]

    tier_90, quotes_90, total_90 = calculate_seat_refunds(
        cancel_targets,
        EVENT_START,
        datetime(2027, 1, 12, 19, 0, 0, tzinfo=DHAKA_TZ),
        REFUND_TIERS,
    )
    assert tier_90.refund_bps == 9000
    assert quotes_90[0].refund_poisha == 163_605  # 1,636.05
    assert quotes_90[1].refund_poisha == 92_710  # 927.10
    assert total_90 == 256_315  # 2,563.15

    tier_50, quotes_50, total_50 = calculate_seat_refunds(
        cancel_targets,
        EVENT_START,
        datetime(2027, 1, 12, 19, 0, 1, tzinfo=DHAKA_TZ),
        REFUND_TIERS,
    )
    assert tier_50.refund_bps == 5000
    assert quotes_50[0].refund_poisha == 90_892  # 908.92
    assert quotes_50[1].refund_poisha == 51_506  # 515.06
    assert total_50 == 142_398  # 1,423.98


def test_discount_tie_prefers_promotion_over_coupon():
    seats = [
        PricedSeatInput(1, "V-1", "A", 1, 1, "VIP", 1_000_000),
        PricedSeatInput(2, "V-2", "A", 1, 2, "VIP", 1_000_000),
        PricedSeatInput(3, "V-3", "A", 1, 3, "VIP", 1_000_000),
        PricedSeatInput(4, "V-4", "A", 1, 4, "VIP", 1_000_000),
    ]
    promos = [PromotionRule("P_TIE", "Tie Group", "group_booking", 1000, min_seats=4)]
    coupon = CouponRule("C_TIE", 1000, min_subtotal_poisha=0)
    q = price_booking(seats, promos, coupon, datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc), FEE_CFG)
    assert q.discount_source == "P_TIE"
    assert q.discount_source_type == "promotion"
    assert q.applied_coupon_code is None
