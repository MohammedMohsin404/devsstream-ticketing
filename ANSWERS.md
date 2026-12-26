# Verified Assessment Answers (`ANSWERS.md`)

All values below were generated directly by running our live pricing, refund, and HMAC-SHA256 webhook code:

```bash
cd backend
python scripts/compute_answers.py
```

---

## Q1 — Payable for Each Booking (`B1`–`B6`) & Grand Total

| Booking | Time (UTC) | Time (`Asia/Dhaka`) | Seats | Gross (BDT) | Early Bird | Subtotal | Discount | Source | Service Fee | VAT | Raw Payable | **Payable (BDT)** |
| :--- | :--- | :--- | :--- | ---: | ---: | ---: | ---: | :--- | ---: | ---: | ---: | ---: |
| **B1** | `2026-12-30T17:45:00Z` | `2026-12-30 23:45:00+06:00` | `A-1, A-2` | `7,000.00` | `0.00` | `7,000.00` | `0.00` | — | `150.00` | `357.50` | `7,507.50` | **`7,508`** |
| **B2** | `2026-12-30T18:15:00Z` | `2026-12-31 00:15:00+06:00` | `C-1..C-4` | `9,000.00` | `1,080.00` | `7,920.00` | `633.60` | `P2_GROUP` | `150.00` | `371.82` | `7,808.22` | **`7,808`** |
| **B3** | `2026-12-31T17:59:59Z` | `2026-12-31 23:59:59+06:00` | `G-1..G-3` | `3,825.00` | `459.00` | `3,366.00` | `0.00` | — | `84.15` | `172.51` | `3,622.66` | **`3,623`** |
| **B4** | `2026-12-31T18:00:00Z` | `2027-01-01 00:00:00+06:00` | `G-4..G-6` | `3,825.00` | `0.00` | `3,825.00` | `0.00` | — | `95.63` | `196.03` | `4,116.66` | **`4,117`** |
| **B5** | `2027-01-09T18:00:00Z` | `2027-01-10 00:00:00+06:00` | `D-5..D-7, H-8` | `8,025.00` | `0.00` | `8,025.00` | `642.00` | `P2_GROUP` | `150.00` | `376.65` | `7,909.65` | **`7,910`** |
| **B6** | `2027-01-10T06:30:00Z` | `2027-01-10 12:30:00+06:00` | `A-3..A-8` | `21,000.00` | `0.00` | `21,000.00` | `1,680.00` | `P2_GROUP` | `150.00` | `973.50` | `20,443.50` | **`20,444`** |

**Grand Total Payable = `51,410 BDT`** (`5,141,000` poisha).

*(Note on `B2`: `P2_GROUP` 8% of `7,920.00` = `633.60 BDT` beats `STAGE15` capped at `600.00 BDT`.)*  
*(Note on `B3`: `subtotal = 3,366.00 BDT < 5,000.00 BDT`, so `STAGE15` is ineligible.)*

---

## Q2 — Daily Revenue by `Asia/Dhaka` Business Day & UTC Mismatches

| `Asia/Dhaka` Business Day | Bookings | Revenue (BDT) |
| :--- | :--- | ---: |
| `2026-12-30` | `B1` (1) | **`7,508`** |
| `2026-12-31` | `B2, B3` (2) | **`11,431`** |
| `2027-01-01` | `B4` (1) | **`4,117`** |
| `2027-01-10` | `B5, B6` (2) | **`28,354`** |

*(Empty days between `2026-12-30` and `2027-01-10` return `0` via PostgreSQL `generate_series` in `/api/organizer/events/{id}/reports/daily/`.)*

**Bookings that land on the wrong day if grouped by UTC date:**
- **`B2`** (`2026-12-30T18:15:00Z` → UTC `2026-12-30`, `Asia/Dhaka` **`2026-12-31`**)
- **`B4`** (`2026-12-31T18:00:00Z` → UTC `2026-12-31`, `Asia/Dhaka` **`2027-01-01`**)
- **`B5`** (`2027-01-09T18:00:00Z` → UTC `2027-01-09`, `Asia/Dhaka` **`2027-01-10`**)

---

## Q3 — Step-by-Step Calculation for `B5` & Why `STAGE15` Does Not Apply

- **Timestamp:** `2027-01-09T18:00:00Z` = **`2027-01-10T00:00:00+06:00`** (`Asia/Dhaka`).
- **Why `STAGE15` is rejected:** `STAGE15` requires `at < 2027-01-10T00:00:00+06:00` (strictly less than). At the exact boundary `00:00:00+06:00`, the coupon has **expired** (`Coupon STAGE15 has expired.`).
- **Step-by-step integer poisha breakdown:**
  1. **Gross:** `3 × GOLD (225,000) + 1 × SILVER (127,500) = 675,000 + 127,500 = 802,500` poisha (`8,025.00 BDT`).
  2. **P1 Early Bird:** `at >= 2027-01-01T00:00:00+06:00`, so `early_bird = 0`. `subtotal = 802,500` poisha (`8,025.00 BDT`).
  3. **Booking Discount:** `STAGE15` expired; `P2_GROUP` applies (4 ≥ 4 seats):  
     `802,500 × 800 / 10,000 = 64,200` poisha (`642.00 BDT`, exact).  
     `after_discount = 802,500 - 64,200 = 738,300` poisha (`7,383.00 BDT`).
  4. **Service Fee (2.5%, clamped `[4,000, 15,000]`):**  
     `738,300 × 250 / 10,000 = 18,457.5` → clamped to max **`15,000` poisha (`150.00 BDT`)**.
  5. **VAT (5% of `738,300 + 15,000 = 753,300`):**  
     `753,300 × 500 / 10,000 = 37,665` poisha (`376.65 BDT`, exact).
  6. **Payable:**  
     Raw = `753,300 + 37,665 = 790,965` poisha (`7,909.65 BDT`).  
     Half-up to whole BDT (`65 >= 50` rounds up) = **`791,000` poisha (`7,910 BDT`)**.
  - **Per-seat net prices:** `D-5, D-6, D-7` = `207,000` (`2,070.00`) each; `H-8` = `117,300` (`1,173.00`). Sum = `738,300` exact.

---

## Q4 — `B2` Partial Cancellation (`C-3, C-4`) at `2027-01-12T13:00:01Z`

- Event start: `2027-01-15T19:00:00+06:00`
- Cancel time: `2027-01-12T13:00:01Z` = **`2027-01-12T19:00:01+06:00`**
- Time remaining: **`71 hours 59 minutes 59 seconds`** (1 second below 72 hours!)
- **Applicable tier:** **`>= 24 hours` → `50%`** of seat net price (service fee & VAT non-refundable).
- Each seat in `B2` (`C-1..C-4`): `post_eb = 198,000`, `allocated_discount = 63,360 / 4 = 15,840`, **`net_price = 182,160` poisha (`1,821.60 BDT`)**.
- Refund per cancelled seat (`50%`):
  - `C-3`: `182,160 × 50% = 91,080` poisha (`910.80 BDT`)
  - `C-4`: `182,160 × 50% = 91,080` poisha (`910.80 BDT`)
- **Total Refund = `1,821.60 BDT`** (`182,160` poisha).

---

## Q5 — Per-Section Occupancy % After `Q4`

Active seats after cancelling `C-3, C-4`:
- **VIP:** `B1 (A-1, A-2)` + `B6 (A-3..A-8)` = `8 / 20` = **`40.00%`**
- **GOLD:** `B2 remaining (C-1, C-2)` + `B5 (D-5, D-6, D-7)` = `5 / 48` = **`10.42%`**
- **SILVER:** `B3 (G-1..G-3)` + `B4 (G-4..G-6)` + `B5 (H-8)` = `7 / 90` = **`7.78%`**

---

## Q6 — Minimum Single-Seat Sales on Empty Row `C` (12 Seats)

- **Minimum sold seats = `4`**
- **Valid blocking layout:** **`X..X..X..X..`** (selling `C-1, C-4, C-7, C-10` in order).
- All 4 remaining empty gaps (`{C-2, C-3}`, `{C-5, C-6}`, `{C-8, C-9}`, `{C-11, C-12}`) have length **2**. Buying any single seat inside any length-2 gap isolates its neighbor (violating the no-lonely-seat rule).
- **Why fewer than 4 is impossible (verified exhaustively by BFS in `compute_answers.py`):** Placing `k <= 3` occupied seats partitions the remaining `12 - k >= 9` empty seats into at most `k + 1 <= 4` contiguous gaps. By the pigeonhole principle, at least one gap has length `>= 3` (`ceil(9/4) = 3`). In any gap of length `>= 3`, a single-seat customer can always buy an end seat adjacent to a wall or occupied seat without isolating any remaining empty seat (leaving a gap of length `>= 2`). Therefore 3 or fewer seats can never block all single-seat purchases.

---

## Q7 — HMAC-SHA256 Signature for Appendix C Example 2

Inputs (`secret = "whsec_fullstack_test"`, single-line JSON body, no trailing newline):
```text
X-Timestamp: 1798700300
{"event_id":"evt_1002","type":"payment.failed","payment_ref":"PAY-1002","amount":4060}
```
Verified Example 1 check:
```text
80b3d49b457bfe360e0575fcdb493bc3e406db312494266eddb9018c71d6d7d4
```
Computed **Example 2 Signature:**
```text
122db64ebf4ce33508c07469890222bfa31bc97269f8592d17cc77e9f5589b88
```
