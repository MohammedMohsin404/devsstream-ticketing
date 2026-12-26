"""Run our ACTUAL pricing/refund/webhook code against Appendix B (B1-B6) and Appendix C Ex 2.

Produces verified output for ANSWERS.md (Q1-Q7).
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django

django.setup()

from common.clock import DHAKA_TZ
from common.money import format_bdt_from_poisha
from pricing.engine import (
    CouponRule,
    FeeConfig,
    PricedSeatInput,
    PromotionRule,
    RefundTierRule,
    calculate_seat_refunds,
    price_booking,
)
from ticketing.services.webhooks import compute_webhook_signature


def build_appendix_a():
    specs = [
        ("VIP", 350_000, ["A", "B"], 10),
        ("GOLD", 225_000, ["C", "D", "E", "F"], 12),
        ("SILVER", 127_500, ["G", "H", "J", "K", "L", "M"], 15),
    ]
    out = {}
    sid = 1
    row_order = 1
    for sec_code, price, rows, count in specs:
        for row_code in rows:
            for num in range(1, count + 1):
                label = f"{row_code}-{num}"
                out[label] = PricedSeatInput(sid, label, row_code, row_order, num, sec_code, price)
                sid += 1
            row_order += 1
    return out


def main() -> None:
    seats_map = build_appendix_a()
    promotions = [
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
    stage15 = CouponRule(
        code="STAGE15",
        discount_bps=1500,
        min_subtotal_poisha=500_000,
        max_discount_poisha=60_000,
        ends_at=datetime(2027, 1, 10, 0, 0, 0, tzinfo=DHAKA_TZ),
    )
    fee_cfg = FeeConfig(250, 4_000, 15_000, 500)
    tiers = [RefundTierRule(72, 9000), RefundTierRule(24, 5000), RefundTierRule(0, 0)]
    event_start = datetime(2027, 1, 15, 19, 0, 0, tzinfo=DHAKA_TZ)

    bookings = [
        ("B1", "2026-12-30T17:45:00Z", ["A-1", "A-2"], None),
        ("B2", "2026-12-30T18:15:00Z", ["C-1", "C-2", "C-3", "C-4"], stage15),
        ("B3", "2026-12-31T17:59:59Z", ["G-1", "G-2", "G-3"], stage15),
        ("B4", "2026-12-31T18:00:00Z", ["G-4", "G-5", "G-6"], stage15),
        ("B5", "2027-01-09T18:00:00Z", ["D-5", "D-6", "D-7", "H-8"], stage15),
        ("B6", "2027-01-10T06:30:00Z", [f"A-{i}" for i in range(3, 9)], None),
    ]

    print("=== Q1 & Q2: Appendix B Bookings ===")
    grand_total = 0
    daily_dhaka: dict[str, list[tuple[str, int]]] = {}
    wrong_utc: list[str] = []
    quotes_by_id = {}

    for code, ts_str, labels, coupon in bookings:
        at_utc = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
        at_dhaka = at_utc.astimezone(DHAKA_TZ)
        q = price_booking([seats_map[l] for l in labels], promotions, coupon, at_utc, fee_cfg)
        quotes_by_id[code] = q
        grand_total += q.payable_bdt
        d_day = at_dhaka.date().isoformat()
        u_day = at_utc.date().isoformat()
        daily_dhaka.setdefault(d_day, []).append((code, q.payable_bdt))
        if d_day != u_day:
            wrong_utc.append(f"{code} (UTC={u_day}, Asia/Dhaka={d_day})")
        print(
            f"{code} | UTC={ts_str} | Dhaka={at_dhaka.isoformat()} | "
            f"gross={format_bdt_from_poisha(q.gross_poisha)} | eb={format_bdt_from_poisha(q.early_bird_poisha)} | "
            f"sub={format_bdt_from_poisha(q.subtotal_poisha)} | disc={format_bdt_from_poisha(q.discount_poisha)} ({q.discount_source}) | "
            f"fee={format_bdt_from_poisha(q.service_fee_poisha)} | vat={format_bdt_from_poisha(q.vat_poisha)} | "
            f"raw={format_bdt_from_poisha(q.payable_raw_poisha)} | payable={q.payable_bdt:,}"
        )
    print(f"GRAND TOTAL PAYABLE = {grand_total:,} BDT")
    print("WRONG DAY IF GROUPED BY UTC:", ", ".join(wrong_utc))
    print("\nDaily revenue (Asia/Dhaka):")
    for day, items in sorted(daily_dhaka.items()):
        total = sum(v for _, v in items)
        names = ",".join(k for k, _ in items)
        print(f"  {day}: {len(items)} booking(s) [{names}] = {total:,} BDT")

    print("\n=== Q3: B5 Step-by-Step ===")
    b5 = quotes_by_id["B5"]
    print(f"  coupon_rejected_reason: {b5.coupon_rejected_reason}")
    for sb in b5.seat_breakdowns:
        print(f"  seat {sb.seat_label}: base={sb.base_price_poisha}, eb={sb.early_bird_discount_poisha}, alloc={sb.allocated_booking_discount_poisha}, net={sb.net_price_poisha}")
    print(f"  gross={b5.gross_poisha}, eb={b5.early_bird_poisha}, sub={b5.subtotal_poisha}, disc={b5.discount_poisha}, after_disc={b5.after_discount_poisha}, fee={b5.service_fee_poisha}, vat={b5.vat_poisha}, raw={b5.payable_raw_poisha}, payable={b5.payable_bdt}")

    print("\n=== Q4: B2 partial cancel C-3, C-4 at 2027-01-12T13:00:01Z ===")
    b2 = quotes_by_id["B2"]
    b2_by_label = {sb.seat_label: sb for sb in b2.seat_breakdowns}
    cancel_at = datetime(2027, 1, 12, 13, 0, 1, tzinfo=timezone.utc)
    print(f"  cancel_at (Asia/Dhaka): {cancel_at.astimezone(DHAKA_TZ).isoformat()}")
    print(f"  event_starts_at (Asia/Dhaka): {event_start.isoformat()}")
    for sb in b2.seat_breakdowns:
        print(f"  B2 seat {sb.seat_label}: post_eb={sb.post_early_bird_poisha}, alloc={sb.allocated_booking_discount_poisha}, net={sb.net_price_poisha}")
    tier, rquotes, rtotal = calculate_seat_refunds(
        [
            (b2_by_label["C-3"].seat_id, "C-3", b2_by_label["C-3"].net_price_poisha),
            (b2_by_label["C-4"].seat_id, "C-4", b2_by_label["C-4"].net_price_poisha),
        ],
        event_start,
        cancel_at,
        tiers,
    )
    print(f"  Tier: >={tier.min_hours_before_event}h ({tier.refund_bps // 100}%)")
    for rq in rquotes:
        print(f"  {rq.seat_label}: net={format_bdt_from_poisha(rq.net_price_poisha)} -> refund={format_bdt_from_poisha(rq.refund_poisha)} ({rq.refund_poisha} poisha)")
    print(f"  Total refund = {format_bdt_from_poisha(rtotal)} ({rtotal} poisha)")

    print("\n=== Q5: Occupancy % after Q4 ===")
    # Active seats: B1(2 VIP), B2(2 GOLD remaining), B3(3 SILVER), B4(3 SILVER), B5(3 GOLD, 1 SILVER), B6(6 VIP)
    counts = {"VIP": (2 + 6, 20), "GOLD": (2 + 3, 48), "SILVER": (3 + 3 + 1, 90)}
    for sec, (sold, cap) in counts.items():
        bps = (sold * 10_000 + cap // 2) // cap
        print(f"  {sec}: {sold}/{cap} = {bps // 100}.{bps % 100:02d}%")

    print("\n=== Q6: Row C (12 seats) min single-seat sales before no more single seat ===")
    # Brute-force verify minimum independent set / maximal packing under no-lonely-seat rule
    # Wait: a seat x can be booked by a single-seat customer iff x is free AND booking {x} creates NO new lonely seat.
    # For a single-seat customer, picking x only creates a lonely seat if (x-1 free and x-2 blocked/wall) OR (x+1 free and x+2 blocked/wall).
    def can_pick(mask: int, idx: int, n: int = 12) -> bool:
        if mask & (1 << idx):
            return False
        def is_lonely(m: int, i: int) -> bool:
            if m & (1 << i):
                return False
            lb = (i == 0) or bool(m & (1 << (i - 1)))
            rb = (i == n - 1) or bool(m & (1 << (i + 1)))
            return lb and rb
        new_mask = mask | (1 << idx)
        for j in range(n):
            if is_lonely(new_mask, j) and not is_lonely(mask, j):
                return False
        return True

    # Find smallest reachable state where NO single seat can be picked
    from collections import deque
    seen = {0}
    q_bfs = deque([(0, [])])
    best = None
    while q_bfs:
        mask, path = q_bfs.popleft()
        if best is not None and len(path) >= len(best[1]):
            continue
        moves = [i for i in range(12) if can_pick(mask, i)]
        if not moves:
            best = (mask, path)
            continue
        # Only need to check if depth < 6
        if len(path) < 6:
            for i in moves:
                nm = mask | (1 << i)
                if nm not in seen:
                    seen.add(nm)
                    q_bfs.append((nm, path + [i + 1]))
    if best:
        mask, path = best
        layout = "".join("X" if (mask & (1 << i)) else "." for i in range(12))
        print(f"  Minimum sold seats = {len(path)}, order={path}, layout={layout}")
    else:
        print("  No dead state with < 6 seats; searching...")

    print("\n=== Q7: Appendix C Example 2 HMAC-SHA256 ===")
    secret = "whsec_fullstack_test"
    ex1 = b'{"event_id":"evt_1001","type":"payment.succeeded","payment_ref":"PAY-1001","amount":7220}'
    ex2 = b'{"event_id":"evt_1002","type":"payment.failed","payment_ref":"PAY-1002","amount":4060}'
    print(f"  Ex1 check: {compute_webhook_signature(secret, 1798700000, ex1)}")
    print(f"  Ex2 sig  : {compute_webhook_signature(secret, 1798700300, ex2)}")


if __name__ == "__main__":
    main()
