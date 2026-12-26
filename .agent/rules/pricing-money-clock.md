# Pricing, Integer Money & Injectable Server Clock

## Integer Poisha Only
- **1 BDT = 100 poisha.** Store, compute, serialize internally, and test **all** money in integer poisha (`BigIntegerField` / `int`).
- **Zero floats** anywhere in pricing, discount allocation, fee, VAT, refund, or revenue math.
- Use `decimal.Decimal` (with `ROUND_HALF_UP`) or exact integer arithmetic (`(num + denom // 2) // denom` / exact `(n * pct_num) / pct_den` half-up helper) — never `float` and never Python's default banker's rounding (`round()`).

## Pure Pricing Function
- Implement `price_booking(seats, promotions, coupon, at)` as a **pure function**:
  - Zero DB calls, zero global state reads, zero system clock calls.
  - All venue prices, promotion rules, coupon rules, thresholds, and cutoff timestamps are passed in from PostgreSQL.
  - `at` is the server timestamp when the hold was created (prices are locked at hold creation).

## Exact Calculation Order & Rounding
1. **Gross:** sum of base section prices (poisha).
2. **P1 Early Bird (per seat):** if `at < p1.ends_at` (`2027-01-01T00:00:00+06:00`), apply `12%` off each eligible section seat (`GOLD`, `SILVER`), rounded **half-up** to nearest poisha per seat. `subtotal = gross - early_bird`.
3. **Booking Discount (pick larger; tie → P2):**
   - **P2 Group:** `len(seats) >= min_seats` (`4`) → `8%` of `subtotal`, rounded **half-up** to nearest poisha.
   - **P3 Coupon (`STAGE15`):** `15%` of `subtotal`, rounded **half-up** to nearest poisha, capped at `60,000` poisha (`600 BDT`), only if `subtotal >= 500,000` poisha (`5,000 BDT`) AND `at < coupon.ends_at` (`2027-01-10T00:00:00+06:00`).
4. **Service Fee:** `2.5%` of `(subtotal - discount)`, rounded **half-up** to nearest poisha, clamped to `[4_000, 15_000]` poisha (`40–150 BDT`).
5. **VAT:** `5%` of `(subtotal - discount + service_fee)`, rounded **half-up** to nearest poisha.
6. **Payable:** `subtotal - discount + service_fee + vat`, rounded **half-up** to nearest whole **BDT** (`100` poisha multiple).

## Proportional Net Price Allocation (Largest Remainder)
- Allocate booking `discount` proportionally across seats using each seat's post-early-bird price:
  1. Floor each seat's share to integer poisha.
  2. Distribute leftover poisha `1` at a time to seats with the largest exact remainder.
  3. Tie-break: earlier row (`A < B < C ...`), then lower seat number (`1 < 2 < 3 ...`).
  4. **Invariant:** `sum(seat_net_prices) == subtotal - discount` **exactly**.

## Refund Calculation
- Refund per cancelled seat uses that seat's `net_price` only (service fee and VAT are **non-refundable**):
  - `>= 72h` before `event.starts_at`: `90%` (half-up to nearest poisha)
  - `>= 24h` before `event.starts_at`: `50%` (half-up to nearest poisha)
  - `< 24h` before `event.starts_at`: `0%`

## Injectable Server Clock
- Wrap server time behind a single helper: `get_now() -> datetime` (timezone-aware UTC).
- **Never** call `datetime.now()`, `timezone.now()`, `time.time()`, or trust browser timestamps directly in domain logic.
- Tests override/freeze the clock cleanly via a context manager or fixture.
