# DevsStream Limited — Full Stack Technical Assessment Master Brief (Antigravity Ready)

> **Source:** `https://fullstack-devtask.devsstream.com/`  
> **Role:** Full Stack Software Developer (3+ years)  
> **Window:** 2026-12-25 12:00 PM → 2026-12-28 12:00 PM (72 hours, `Asia/Dhaka`)  
> **Submit URL:** `https://fullstack-devtask.devsstream.com/submit` (Single submission only — verify repo accessibility before submitting)

---

## 1. Mission & Non-Negotiable Architecture Rules

Build a production-grade **Live Event Ticketing Platform** (concert ticket booking app) that satisfies **Parts A–G**, **Acceptance Tests TC-01–TC-22**, and all required documentation deliverables.

### Tech Stack
- **Frontend:** React or Next.js with **TypeScript (strict mode)**.
- **Backend:** Python / Django / DRF (preferred) **or** Node.js (Express / NestJS).
- **Database:** **PostgreSQL mandatory** (no SQLite).
- **Cache / Queue / Realtime:** **Redis** (background jobs + WebSocket fan-out).
- **Containerization:** `docker compose up` from a clean clone must bring up PostgreSQL, Redis, API, background worker, and web frontend with seeded test data (`customer` and `organizer` accounts + Dhaka Winter Concert venue).

### Core System Principles
1. **Zero Hardcoded Venue/Pricing Data:** Sections, rows, seat layouts, base prices, hold limits, and promotion rules (Appendix A) **must live in PostgreSQL**. Reviewers will load a different venue without modifying code.
2. **Injectable Server Clock:** Every time-dependent rule must use the **server clock**, never the browser clock. Wrap the clock behind a single function/service so automated tests can freeze/override time to reproduce Section 9 (`TC-01`–`TC-22`).
3. **Money in Integer Poisha:** Store and calculate all amounts as **integer poisha** (`1 BDT = 100 poisha`). Never use floating-point arithmetic for money.
4. **Correctness Under Concurrency & Retries:** No seat may ever be sold twice; no payment may ever be lost or double-counted under race conditions, duplicate deliveries, or out-of-order webhooks.
5. **Single-Command Tests:** All tests (including real PostgreSQL parallel tests for `TC-05`, `TC-06`, `TC-07`, `TC-16`) must run with a single documented command.

---

## 2. Recommended Repository Layout & Execution Roadmap

### Suggested Folder Structure
```text
.
├── backend/                # Django/DRF (or Node/NestJS) API, worker, pricing engine, tests
│   ├── pricing/            # Pure function price_booking(...) & refund calculator
│   ├── ticketing/          # Events, seats, holds, bookings, tickets, webhooks, reports
│   └── tests/              # Unit, API, and real-PostgreSQL parallel concurrency tests
├── frontend/               # React / Next.js (TypeScript strict) 4-screen UI
├── docker-compose.yml      # db (postgres), redis, api, worker, web
├── .env.example            # Secret & config variable names only (no real secrets)
├── README.md               # Setup, architecture diagram, DB schema, trade-offs, credentials, hours
├── DECISIONS.md            # Checkpoints C1–C4 & Decision Points D1–D7
├── ANSWERS.md              # Verified answers to Q1–Q7 with commands/test outputs
├── PERFORMANCE.md          # Before/after EXPLAIN ANALYZE for 200k booking reports
├── REVIEW.md               # Code review of Appendix D (≥10 real bugs)
└── screenshots/            # Mobile (360px) & Desktop seat map screenshots (for D5)
```

### Build Order for Antigravity
1. **Phase 1 — Foundation & DB Schema:** Docker Compose (`postgres`, `redis`, `api`, `worker`, `web`), `.env.example`, DB migrations (with strict constraints/indexes), injectable clock, seed command for Appendix A + test users.
2. **Phase 2 — Part B (Pure Pricing & Refund Engine):** Implement `price_booking` & refund logic first, then verify `TC-08`–`TC-13` and `C2`.
3. **Phase 3 — Part A (Atomic Seat Holds & Concurrency):** Implement `POST /holds` with DB-level locking, lonely-seat rule, idempotency, immediate expiry, and rate limiting. Answer `C1` before coding; verify `TC-01`–`TC-07`, `TC-14`, `TC-15`.
4. **Phase 4 — Part C (Fake Gateway, Webhooks & Ticket Worker):** Implement fake gateway UI (4 buttons), HMAC verification, append-only webhook log, state machine, idempotent background ticket job. Answer `C3` before coding; verify `TC-16`–`TC-19`.
5. **Phase 5 — Part E (Auth & RBAC):** Customer/organizer auth, REST + WebSocket authorization checks, rate limits, env secrets. Verify `TC-20`.
6. **Phase 6 — Part D (4-Screen Responsive UI + WebSocket):** Seat Map, Checkout, My Booking (cancel/refund), Organizer Dashboard. Real-time <1s sync, auto-resync, 360px mobile + keyboard + WCAG AA. Verify `TC-21` and capture mobile/desktop screenshots.
7. **Phase 7 — Part F (200k Seed & Fast Reports):** Bulk seed command, indexed aggregation queries, `EXPLAIN ANALYZE` optimization before/after in `PERFORMANCE.md`. Answer `C4` before coding; verify `TC-22` (<300ms, constant query count).
8. **Phase 8 — Part G & Docs:** Write `REVIEW.md` (≥10 real bugs from Appendix D), `DECISIONS.md` (`C1`–`C4`, `D1`–`D7`), `ANSWERS.md` (`Q1`–`Q7`), and `README.md`.
9. **Phase 9 — Bonus (Only after A–G pass):** GitHub Actions CI (lint, type-check, tests), live demo URL, waitlist when a hold expires.

---

## 3. Detailed Functional Requirements (Parts A–G)

### Part A — Seat Holds (Mandatory)
- Authenticated `customer` selects seats and holds them for **8 minutes** for payment.
- `POST /holds` is **all-or-nothing (atomic)**: either all requested seats are held or none are.
- **Limits:** Maximum **6 seats** per booking; all seats must belong to the **same event**.
- **No Lonely Seat Rule:** A selection must not create any **new** single empty seat (an empty seat whose left and right neighbors are both occupied or a row wall). Occupied = sold seats + active (unexpired) holds + current selection. **Pre-existing lonely seats** do not violate the rule and may be booked.
- **Error Payload:** Return **all violations together** in one response; each item must contain:
  - `rule_id`
  - `seat` (e.g., `C-5`)
  - human-readable `message`
- **Conflict Status:** If any requested seat is already taken/held, return **HTTP `409`** listing the exact taken seat IDs.
- **Concurrency Guarantee:** Must be enforced by **PostgreSQL** (row/row-group locking, exclusion/unique constraints, etc.)—checking in Python/JS before insert is **not** sufficient.
- **Immediate Expiry:** Expired holds must be treated as available **immediately**, even if the background worker is stopped (`expires_at <= server_now()`).
- **Idempotency:** Support `Idempotency-Key` header on `POST /holds` so double clicks or network retries return the exact same hold without creating duplicates.

---

### Part B — Pricing & Refunds (Mandatory)
Implement `price_booking(seats, promotions, coupon, at)` as a **pure function** (no DB calls, no system clock calls inside).
- All internal money is integer **poisha** (`1 BDT = 100 poisha`).
- `at` is the **server timestamp when the hold was created**; prices are locked at that moment.

#### Pricing Calculation Order
| Step | Rule | Details |
| :--- | :--- | :--- |
| **1** | **Gross** | Sum of base section prices for all seats |
| **2** | **P1 Early Bird** (per seat) | If `at < 2027-01-01T00:00:00+06:00` (`Asia/Dhaka`), **12% off** each `GOLD` and `SILVER` seat. `subtotal = gross - early_bird` |
| **3** | **Booking Discount** | Apply **only one** (pick the larger; if tied, pick **P2**):<br>• **P2 Group:** `>= 4` seats → **8%** of `subtotal`<br>• **P3 Coupon `STAGE15`:** **15%** of `subtotal`, capped at **600 BDT** (`60,000` poisha), only if `subtotal >= 5,000 BDT` (`500,000` poisha) AND `at < 2027-01-10T00:00:00+06:00` (`Asia/Dhaka`) |
| **4** | **Service Fee** | **2.5%** of `(subtotal - discount)`, clamped to min **40 BDT** (`4,000` poisha) and max **150 BDT** (`15,000` poisha) |
| **5** | **VAT** | **5%** of `(subtotal - discount + service_fee)` |
| **6** | **Payable** | `subtotal - discount + service_fee + VAT`, rounded **half-up** to **whole BDT** |

#### Rounding & Seat Allocation Rules
- Every percentage step rounds **half-up** to the nearest **poisha**.
- Only the final **payable** rounds **half-up** to whole **BDT**.
- **Net price per seat:** Allocate booking `discount` proportionally across seats based on each seat's post-early-bird price:
  1. Floor each seat's share to integer poisha.
  2. Distribute remaining leftover poisha **1 poisha at a time** to the seats with the **largest remainder**.
  3. Tie-break: earlier row (`A < B < C...`), then lower seat number (`1 < 2 < 3...`).
  4. **Invariant:** `sum(seat_net_prices) == subtotal - discount` **exactly**.

#### Refund Policy
- Customers can cancel **some or all** seats of a paid booking.
- Refund is computed per seat on that seat's **net price**:
  - `>= 72 hours` before event start → **90%**
  - `>= 24 hours` before event start → **50%**
  - `< 24 hours` before event start → **0%**
- **Service fee & VAT are non-refundable.**
- Cancelled seats immediately become available for sale again.

---

### Part C — Payments & Webhooks (Mandatory)
- Build a **fake payment gateway** (no real card/payment data; see Appendix C).
- **Webhook-only confirmation:** Never mark a booking `paid` from a frontend redirect/request; only verified webhooks can transition to `paid`.
- **HMAC Verification:** Verify `X-Signature` over `{X-Timestamp}.{raw_request_body_bytes}` using HMAC-SHA256 hex digest with the shared secret. Reject invalid signatures or timestamps differing from server time by **> 5 minutes** (`300s`) with **zero state change**.
- **Delivery Safety:** Must handle duplicate, delayed, and out-of-order webhooks cleanly so the final state is always correct.
- **Amount Check:** Webhook `amount` (whole BDT) must equal booking `payable`. On mismatch, do **not** confirm the booking and record the reason visibly for the organizer.
- **Idempotent Ticket Issuance:** Create tickets **exactly once per paid booking** via a background job (Redis queue) that is completely safe if executed twice.
- **Audit Log:** Persist **every received webhook event** (append-only; never delete).

---

### Part D — Live Seat Map & UI (Mandatory)
Implement **4 screens**:
1. **Seat Map** (event view with live availability)
2. **Checkout** (hold summary, server countdown, coupon input, full price breakdown, fake gateway launch)
3. **My Bookings** (ticket view + partial/full cancellation with refund tier preview)
4. **Organizer Dashboard** (daily revenue chart/table, occupancy, refunds, mismatched/late payment alerts, searchable/filterable/paginated bookings)

#### Realtime & UX Requirements
- WebSocket broadcasts every seat state change to all open seat maps in **< 1 second**.
- After WebSocket disconnect/reconnect, client automatically resyncs state **without page reload**.
- If another user grabs one of the user's selected seats, notify **which exact seat** was taken while **preserving the rest of the selection**.
- Hold countdown tracks **server time** and survives page refreshes. When expired, explain what happened and what to do next.
- Show full price breakdown: `gross`, `early bird`, `discount`, `service fee`, `VAT`, `payable`.
- **Accessibility & Responsiveness:** Usable at **360 px width** and via **keyboard only**. Do not convey seat state by color alone (use icons/patterns/text/ARIA). Meet **WCAG AA** text contrast.
- Design all UI states: `loading`, `empty`, `error`, `reconnecting`, `expired`.

---

### Part E — Access Control & Security (Mandatory)
- Two roles: **`customer`** and **`organizer`**.
- Session or JWT authentication — document the choice and browser storage location in `README.md`.
- Customers can access **only their own bookings** (accessing another customer's booking must return **`404`**, not `403`).
- Customers calling organizer report endpoints must return **`403`**.
- Organizers can access **only their own events**.
- Enforce authorization **server-side** on both **REST** and **WebSocket** connections.
- **Rate Limiting:** Limit how fast an account can create holds (`POST /holds`).
- **Secrets:** Read all secrets from environment variables; commit `.env.example` with variable names only.

---

### Part F — Big Data Reports (Mandatory)
- Provide a seed/management command generating **200,000 paid bookings** on a large test event.
- Organizer dashboard endpoints (with date range filter) must return:
  1. **Daily Revenue (`payable`) & Booking Count** grouped by business day in **`Asia/Dhaka`**, **including zero-sale days** (`generate_series`).
  2. **Per-Section Sold Seats, Occupancy %, and Total Refunds**.
  3. **Bookings List** with email search, status/date filter, and pagination (consider keyset/cursor pagination for deep pages like page 5,000 — see `C4`).
- **Performance Targets:** Every report endpoint responds in **`< 300 ms`** on 200k bookings, and SQL query count must **remain constant** regardless of returned row count (test with 10 vs. 100 rows).
- **`PERFORMANCE.md`:** Document before & after **`EXPLAIN ANALYZE`** outputs and explain the exact indexing/SQL changes made on the slowest query.

---

### Part G — Code Review (Mandatory)
Review the Python snippet in **Appendix D** and write **`REVIEW.md`**:
- At least **10 real bugs** (correctness, concurrency, security, performance) — **no style nitpicks**.
- Ordered from **most severe to least severe**.
- For each bug include: **exact line(s)**, **what breaks (with a concrete failure example)**, and **the exact fix**.

---

## 4. Acceptance Tests Checklist (TC-01 to TC-22)

> Values are derived strictly from **Appendix A**. All times are **`Asia/Dhaka`** server time.  
> Shorthand: **`X`** = `C-1, C-2, G-1, G-2, G-3` | **`Y`** = `A-1` to `A-6` | **`Z`** = `H-1, H-2, H-3, H-4`  
> **Real PostgreSQL parallel connection tests REQUIRED for:** `TC-05`, `TC-06`, `TC-07`, `TC-16`.

| ID | Scenario | Exact Expected Result |
| :--- | :--- | :--- |
| **TC-01** | Hold 7 seats | Blocked: at most 6 seats |
| **TC-02** | `C-1`–`C-4` sold; select `C-6, C-7`. Then select `C-5, C-6` | First: blocked (`C-5` left lonely). Second: allowed |
| **TC-03** | Select `D-2, D-3, D-5` | Blocked, listing both: `D-1` and `D-4` left lonely |
| **TC-04** | `F-1` & `F-3` sold; select `F-2` | Allowed (`F-2` was already lonely) |
| **TC-05** | 50 parallel requests from different customers for `C-1, C-2` | Exactly **1** hold; **49** return `409` citing `C-1` & `C-2` |
| **TC-06** | Parallel: `[E-1, E-2]` and `[E-4, E-5]` (repeat 20×) | Exactly **1** succeeds each time; `E-3` is never left lonely |
| **TC-07** | Parallel: `[C-1, C-2, C-3]` and `[C-3, C-2, C-1]` (repeat 20×) | Exactly **1** succeeds; zero deadlock errors or HTTP 500s |
| **TC-08** | `X`, `2026-12-31 23:59:59`, coupon `STAGE15` | Early bird `999.00`; subtotal `7,326.00`; coupon `600.00` (> group `586.08`); fee `150.00`; VAT `343.80`; **payable `7,220`** |
| **TC-09** | `X`, `2027-01-01 00:00:00`, coupon `STAGE15` | No early bird; subtotal `8,325.00`; group `666.00` wins; fee `150.00`; VAT `390.45`; **payable `8,199`** |
| **TC-10** | `Y`, `2027-01-01 00:00:00`, coupon `STAGE15` | Group `1,680.00`; VAT `973.50`; **payable `20,444`** |
| **TC-11** | `Z`, `2026-12-31 23:59:59`, coupon `STAGE15` | Subtotal `4,488.00` (below coupon min); group `359.04`; fee `103.22`; VAT `211.61`; **payable `4,444`** |
| **TC-12** | Net prices of `TC-08` booking | `C-1`: `1,817.83`; `C-2`: `1,817.84`; `G-1`, `G-2`, `G-3`: `1,030.11` each; sum = `6,726.00` |
| **TC-13** | `TC-08` paid; cancel `C-1` & `G-3` at `2027-01-12 19:00:00` or `+1s` | At `19:00:00`: `1,636.05 + 927.10 = 2,563.15`. At `19:00:01`: `908.92 + 515.06 = 1,423.98` |
| **TC-14** | Worker stopped, hold passes `8:00`; another customer holds same seat | Immediately allowed |
| **TC-15** | Rapid double-click Hold with same `Idempotency-Key` | 1 hold created; both responses identical |
| **TC-16** | Same `payment.succeeded` delivered 3× in parallel | Paid once; exactly 1 ticket per seat |
| **TC-17** | `payment.failed` arrives after `payment.succeeded` for same payment | Booking remains `paid` |
| **TC-18** | Hold expires & seat sold to another customer; late `payment.succeeded` arrives | New owner keeps seat; late payment marked for refund; nothing lost |
| **TC-19** | Webhook with 1-char body tamper or 6-minute-old timestamp | Rejected; zero state change |
| **TC-20** | Customer B opens Customer A's booking; Customer calls report endpoint | `404` and `403` respectively |
| **TC-21** | Two browsers on seat map; one offline 30s during seat change | Live one updates in <1s; offline one resyncs on reconnect with no reload |
| **TC-22** | Report endpoints on 200,000 bookings | Each `<300 ms`; identical SQL query count for 10 vs. 100 rows |

---

## 5. Required Documentation Checklists

### `DECISIONS.md`
#### Checkpoints (C1–C4 — answer *before* coding each part)
- **C1 (Part A):** Row E is empty. Customer 1 holds `E-1, E-2` while Customer 2 simultaneously holds `E-4, E-5`. Each request is valid alone. What goes wrong if you only lock the requested seats, and what do you lock instead?
- **C2 (Part B):** Explain why storing money as floats is dangerous, and work out `TC-11`'s service fee & VAT rounding by hand.
- **C3 (Part C):** Server commits payment, then crashes *before* replying to the webhook and *before* enqueueing the ticket job. Describe step-by-step what happens next.
- **C4 (Part F):** Why can page 5,000 of a booking list still be slow even with an index, and how did you fix it?

#### Decision Points (D1–D7 — 3–6 sentences each in your own words)
- **D1 (Part A):** How does PostgreSQL make double-selling impossible (row locks, constraints, isolation level, or combo)? Which option did you reject and why?
- **D2 (Part A):** Only 2 adjacent free seats remain and a customer wants 1. The lonely-seat rule blocks it. Should it? Decide, implement, and keep `TC-02` & `TC-03` passing.
- **D3 (Part C):** Payment succeeds 1 min after hold expiry. What happens if seats are still free vs. already taken? What does the customer see?
- **D4 (Part C):** List all booking states and allowed transitions. How are invalid transitions blocked?
- **D5 (Part D):** Explain seat map design: how users find good seats on small phones, what you prioritized, what you tried and cut. Commit **1 mobile + 1 desktop screenshot**.
- **D6 (Part D):** A browser misses 20 WebSocket messages while offline. How does it detect the gap and catch up?
- **D7 (Part F):** 20,000 people open the seat map in the same minute for a hot drop. What breaks first in your system, and in what order would you change things? *(Write only; do not build.)*

### `ANSWERS.md` (Q1–Q7 — run your own code & include commands/tests)
- **Q1.** Payable for each booking `B1`–`B6` (Appendix B) and grand total.
- **Q2.** Daily revenue grouped by `Asia/Dhaka` business day. Which bookings land on the wrong day if grouped by UTC date?
- **Q3.** Step-by-step calculation for `B5` showing every rounding. Why doesn't `B5` get `STAGE15`?
- **Q4.** If `B2` cancels `C-3` and `C-4` at `2027-01-12T13:00:01Z`, what is the refund amount and tier?
- **Q5.** Per-section occupancy % (2 decimal places) after `Q4`.
- **Q6.** Row `C` (12 seats) is empty and only single-seat customers arrive. Under standard lonely-seat rule (without D2 change), what is the minimum number of seats sold before no more single seat can be booked? Show a valid layout and explain why fewer is impossible.
- **Q7.** HMAC-SHA256 signature for **Example 2** in Appendix C.

### `README.md`
- Setup instructions (`docker compose up`)
- Architecture diagram
- Database schema (including constraints & indexes)
- Auth choice (Session vs. JWT) & browser storage rationale
- Trade-offs, unfinished items, actual hours spent
- Seeded test `customer` and `organizer` credentials
- Single command to run all tests

### Bonus Items (Only After A–G Are Complete & Tested)
- GitHub Actions CI running lint, type-check, and all tests on every push
- Live demo URL with test customer & organizer accounts
- Waitlist: when a hold expires, the next customer in line gets the first chance
- Optional 3-minute screen recording

---

## 6. Reference Appendices

### Appendix A — Venue & Event
- **Event:** Dhaka Winter Concert
- **Start Time:** `2027-01-15 19:00` (`Asia/Dhaka`)
- **Seat ID Format:** `{Row}-{Number}` (e.g., `C-7`). Seats in a row are contiguous; walls on both ends; **no aisles in the middle**.

| Section | Rows | Seats / Row | Total | Base Price (BDT) |
| :--- | :--- | :--- | :--- | :--- |
| **VIP** | `A, B` | 10 | 20 | `3,500` |
| **GOLD** | `C, D, E, F` | 12 | 48 | `2,250` |
| **SILVER** | `G, H, J, K, L, M` *(no row `I`)* | 15 | 90 | `1,275` |

### Appendix B — Seed Bookings (UTC Timestamps)
All 6 bookings paid in this order. Treat the given timestamp as both hold and payment time.

| Booking | Time (UTC) | Seats | Coupon |
| :--- | :--- | :--- | :--- |
| **B1** | `2026-12-30T17:45:00Z` | `A-1, A-2` | `-` |
| **B2** | `2026-12-30T18:15:00Z` | `C-1, C-2, C-3, C-4` | `STAGE15` |
| **B3** | `2026-12-31T17:59:59Z` | `G-1, G-2, G-3` | `STAGE15` |
| **B4** | `2026-12-31T18:00:00Z` | `G-4, G-5, G-6` | `STAGE15` |
| **B5** | `2027-01-09T18:00:00Z` | `D-5, D-6, D-7, H-8` | `STAGE15` |
| **B6** | `2027-01-10T06:30:00Z` | `A-3` to `A-8` | `-` |

### Appendix C — Fake Payment Gateway Spec
- **Pay Page Buttons (4):**
  1. `Succeed`
  2. `Fail`
  3. `Succeed but send the webhook twice`
  4. `Succeed but send the webhook after 9 minutes` *(or a test hook skipping the wait)*
- **Webhook Endpoint:** `POST /webhooks/payment`
- **Headers:** `X-Timestamp` (Unix seconds), `X-Signature` (Hex HMAC-SHA256)
- **Signing Formula:** `HMAC-SHA256(secret, f"{timestamp}.{raw_body}").hexdigest()`
- **Retries:** On non-`2xx`, retry up to **5 times** with increasing backoff; each retry is re-signed with a fresh timestamp and keeps the same `event_id`.
- **Amount:** Whole BDT, matching booking `payable`.

**Example 1** (`secret = "whsec_fullstack_test"`, single-line JSON body, no trailing newline):
```text
X-Timestamp: 1798700000
{"event_id":"evt_1001","type":"payment.succeeded","payment_ref":"PAY-1001","amount":7220}
X-Signature: 80b3d49b457bfe360e0575fcdb493bc3e406db312494266eddb9018c71d6d7d4
```

**Example 2 (for Q7):**
```text
X-Timestamp: 1798700300
{"event_id":"evt_1002","type":"payment.failed","payment_ref":"PAY-1002","amount":4060}
X-Signature: ?
```

### Appendix D — Code to Review (`REVIEW.md`)
*(Do NOT copy this code into the project. Assume imports are valid and `SECRET` is the right key.)*

```python
@api_view(["POST"])
def create_hold(request, event_id):
    user = User.objects.get(id=request.data["user_id"])
    seats = Seat.objects.filter(id__in=request.data["seats"])
    for seat in seats:
        if Hold.objects.filter(seat=seat, expires_at__gt=datetime.now()).exists():
            return Response({"error": "Seat taken"})
        Hold.objects.create(seat=seat, user=user,
                            expires_at=datetime.now() + timedelta(minutes=8))
        broadcast_seat(event_id, seat.id, "HELD")
    total = sum(float(s.section.price) for s in seats)
    return Response({"total": round(total * 1.05, 2)})


@csrf_exempt
def payment_webhook(request):
    body = json.loads(request.body)
    expected = hmac.new(SECRET, json.dumps(body).encode(), hashlib.sha256).hexdigest()
    if expected == request.headers["X-Signature"]:
        booking = Booking.objects.get(payment_ref=body["payment_ref"])
        booking.status = "PAID" if body["type"] == "payment.succeeded" else "FAILED"
        booking.save()
        send_ticket_email(booking)
    return HttpResponse("ok")


@api_view(["GET"])
def sales_report(request, event_id):
    day = request.GET["date"]
    with connection.cursor() as cur:
        cur.execute(f"SELECT id FROM booking WHERE event_id = {event_id} "
                    f"AND created_at::date = '{day}'")
        ids = [r[0] for r in cur.fetchall()]
    rows = []
    for booking in Booking.objects.filter(id__in=ids):
        rows.append({"customer": booking.user.email,
                     "seats": [s.seat.label for s in booking.seats.all()],
                     "total": booking.total})
    return Response(rows)
```
