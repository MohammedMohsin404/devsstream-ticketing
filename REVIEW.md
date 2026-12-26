# Code Review — Appendix D (`REVIEW.md`)

> Line numbers refer to the Python snippet in **Appendix D** of `DevsStream_Assessment_Antigravity_Brief.md` (lines 1–39).  
> Ordered from **most severe to least severe**. Zero style nitpicks — every entry is a real security, concurrency, correctness, reliability, or performance defect.

---

### 1. [CRITICAL — Security] SQL Injection via f-string interpolation
- **Location:** Lines 31–32 (`sales_report`)
- **What breaks:** Both `event_id` and `day` (`request.GET["date"]`) are interpolated directly into raw SQL. An unauthenticated caller can pass `?date=2027-01-01' OR '1'='1' --` to bypass the date filter and dump every booking in the database, or chain stacked/UNION queries to exfiltrate user credentials or drop tables.
- **Exact fix:** Validate `day` with `date.fromisoformat(day)` and always pass parameters separately via `%s` placeholders (or use the Django ORM):
  ```python
  parsed_day = date.fromisoformat(request.GET["date"])
  cur.execute(
      "SELECT id FROM booking WHERE event_id = %s AND (paid_at AT TIME ZONE 'Asia/Dhaka')::date = %s",
      [event_id, parsed_day],
  )
  ```

### 2. [CRITICAL — Concurrency] Double-selling TOCTOU race condition (no DB lock or constraint)
- **Location:** Lines 5–9 (`create_hold`)
- **What breaks:** Checking `Hold.objects.filter(...).exists()` in Python before calling `Hold.objects.create(...)` is not atomic. If 50 requests arrive concurrently for seat `C-1`, all 50 pass `.exists()` before any inserts commit, resulting in 50 simultaneous holds on the same seat. Even worse, checking only requested seats misses lonely-seat races (`[E-1, E-2]` vs `[E-4, E-5]` isolating `E-3`).
- **Exact fix:** Wrap in `transaction.atomic()`, acquire deterministic row-level locks (`Row.objects.select_for_update().filter(event_id=event_id, id__in=sorted(row_ids)).order_by("id")`), re-check both active holds and sold `BookingSeat` rows inside the lock, and enforce a PostgreSQL partial unique index on active sold seats (`UNIQUE (event_id, seat_id) WHERE status = 'active'`).

### 3. [CRITICAL — Security] Broken authentication / IDOR via client-supplied `user_id`
- **Location:** Line 3 (`create_hold`)
- **What breaks:** `user = User.objects.get(id=request.data["user_id"])` trusts an arbitrary caller-supplied user ID instead of `request.user`. Any attacker can hold seats as another customer (griefing their account, exhausting their rate limit, or spoofing bookings).
- **Exact fix:** Add `@permission_classes([IsAuthenticated])` and derive the user exclusively from the verified server session/token (`user = request.user`). Never accept `user_id` in the request body.

### 4. [CRITICAL — Security] Missing authentication and RBAC on organizer report
- **Location:** Lines 27–28 (`sales_report`)
- **What breaks:** There is no auth or role/ownership check on `sales_report`. Any anonymous visitor or customer can enumerate `event_id` values and download every customer's email address, seat labels, and booking totals — violating `TC-20` (must return `403` for customers and restrict organizers to their own events).
- **Exact fix:** Require `@permission_classes([IsAuthenticated, IsOrganizerRole])` and verify `event.organizer_id == request.user.id` before running the query (returning `403 Forbidden` otherwise).

### 5. [CRITICAL — Security] Broken HMAC webhook verification & missing replay protection
- **Location:** Lines 17–19 (`payment_webhook`)
- **What breaks:**
  1. It signs `json.dumps(body).encode()` instead of `{X-Timestamp}.{raw_request_body_bytes}`. Re-serializing changes key ordering/whitespace, causing valid Appendix C signatures to fail verification and enabling parser-differential attacks.
  2. It completely ignores `X-Timestamp` (no 300-second clock-skew check). A captured valid webhook can be replayed hours or days later (`TC-19`).
  3. It passes `SECRET` as a string (raising `TypeError` in `hmac.new` if not encoded to `bytes`).
- **Exact fix:** Verify against the exact raw bytes `f"{ts}.".encode() + request.body`, reject missing/non-integer timestamps or `abs(get_now().timestamp() - int(ts)) > 300` with `401`, and encode `SECRET.encode("utf-8")`.

### 6. [HIGH — Security] Timing side-channel in HMAC comparison
- **Location:** Line 19 (`payment_webhook`)
- **What breaks:** Using Python's `==` operator short-circuits on the first mismatched byte, leaking timing information that helps attackers iteratively forge a valid hex digest.
- **Exact fix:** Use constant-time comparison: `hmac.compare_digest(expected.lower(), sig_header.lower())`.

### 7. [HIGH — Correctness] Non-atomic loop creates partial holds & broadcasts uncommitted events
- **Location:** Lines 5–10 (`create_hold`)
- **What breaks:** Suppose a user requests `[C-1, C-2]` where `C-2` is already held. On iteration 1, `C-1` is inserted and `broadcast_seat(..., "HELD")` is emitted immediately. On iteration 2, the view returns `{"error": "Seat taken"}` while leaving `C-1` stranded as a rogue hold and showing all connected browsers false seat state.
- **Exact fix:** Validate **all** seats atomically inside a single `transaction.atomic()` block before creating any `Hold`/`HoldSeat`, and trigger WebSocket broadcasts exclusively via `transaction.on_commit(...)`.

### 8. [HIGH — Correctness] Missing webhook idempotency, amount validation, and state machine
- **Location:** Lines 20–23 (`payment_webhook`)
- **What breaks:**
  1. **Out-of-order regression (`TC-17`):** If a delayed `payment.failed` arrives after `payment.succeeded`, line 21 blindly overwrites `booking.status = "FAILED"`, revoking a paid ticket.
  2. **Duplicate execution (`TC-16`):** Re-delivered `payment.succeeded` calls `send_ticket_email(booking)` multiple times and never logs `event_id` in an append-only table.
  3. **No amount check:** A forged/misconfigured webhook paying `1 BDT` for a `7,220 BDT` booking silently marks the booking `PAID`.
  4. **No hold-expiry check (`TC-18`):** A late payment after expiry steals seats already sold to someone else instead of marking the late payment `needs_refund`.
- **Exact fix:** Persist every webhook in an append-only `WebhookEvent` table with a `UNIQUE(event_id)` constraint; lock `Row` + `Booking`; enforce strict allowed transitions (never downgrade `PAID` to `FAILED`); require `body["amount"] == booking.payable_bdt`; and check seat ownership when a hold has expired.

### 9. [HIGH — Correctness] Missing domain rules in `create_hold` (sold check, cross-event, max 6, lonely seat)
- **Location:** Lines 4–9 (`create_hold`)
- **What breaks:**
  1. `Seat.objects.filter(id__in=request.data["seats"])` does not filter by `event_id`, so a user can hold seats from two different events in one request.
  2. No check against `max_seats_per_booking` (7+ seats allowed, failing `TC-01`).
  3. Only checks `Hold`, completely ignoring already-sold `BookingSeat` rows — sold seats can be held again!
  4. No lonely-seat rule check (fails `TC-02`, `TC-03`).
- **Exact fix:** Verify every requested seat belongs to `event_id`, enforce `len(seats) <= event.max_seats_per_booking`, check both active `BookingSeat` (`status='active'`) and unexpired `HoldSeat`, and collect/return all `NO_LONELY_SEAT` violations together (`{rule_id, seat, message}`).

### 10. [HIGH — Correctness] Floating-point money & wrong hardcoded tax calculation
- **Location:** Lines 11–12 (`create_hold`)
- **What breaks:** Converting prices to `float` introduces binary representation errors (e.g., `0.1 + 0.2 == 0.30000000000000004`), and `round(total * 1.05, 2)` uses Python banker's rounding (round-half-to-even) instead of half-up rounding, hardcodes `1.05`, skips early bird / group / coupon / clamped service fee / whole-BDT payable rounding, and ignores server-locked price breakdowns (`TC-08`–`TC-12`).
- **Exact fix:** Store and calculate all money strictly in integer poisha (`BigIntegerField`), delegate to the pure `price_booking(seats, promotions, coupon, at, fee_config)` function with exact integer half-up rounding, and return the full breakdown.

### 11. [MEDIUM — Correctness] Naive `datetime.now()` instead of injectable UTC server clock
- **Location:** Lines 6, 9 (`create_hold`)
- **What breaks:** `datetime.now()` produces a naive local-OS timestamp, which causes timezone skew bugs against PostgreSQL `TIMESTAMPTZ` columns (`Asia/Dhaka` vs UTC) and makes cutoff rules (early bird `2027-01-01 00:00:00+06:00`, 8-minute expiry, 72-hour refund boundary) impossible to freeze/test deterministically.
- **Exact fix:** Use a single injectable timezone-aware helper `get_now()` everywhere (returning UTC `datetime`), testable via `override_now(...)`.

### 12. [MEDIUM — Reliability] Synchronous email/ticket dispatch inside webhook request
- **Location:** Line 23 (`payment_webhook`)
- **What breaks:** `send_ticket_email(booking)` executes inline during the HTTP webhook call even when `type == "payment.failed"`. If SMTP is slow or fails, the webhook times out (triggering retry storms) or throws after `booking.save()` committed, leaving tickets unissued with no recovery mechanism (`C3`).
- **Exact fix:** Only issue tickets for `payment.succeeded`, persist a transactional outbox row (`TicketJob(status='pending')`) inside the same DB transaction, enqueue a Redis background job inside `transaction.on_commit(...)`, and make ticket generation strictly idempotent via `UNIQUE(booking_seat_id)`.

### 13. [MEDIUM — API Correctness] Missing proper HTTP error status codes
- **Location:** Lines 7 (`create_hold`), 24 (`payment_webhook`)
- **What breaks:** Line 7 returns HTTP `200 OK` when a seat is taken instead of `409 Conflict` listing exact taken seat IDs. Line 24 returns `200 "ok"` even when the HMAC signature is completely invalid, masking spoofing attempts from alerting and violating `TC-19`.
- **Exact fix:** Return `409 Conflict` with `taken_seats` / `taken_seat_ids` on hold conflicts, and `401 Unauthorized` when signature or timestamp verification fails.

### 14. [MEDIUM — Correctness] Wrong timezone & missing zero-sale days in `sales_report`
- **Location:** Line 32 (`sales_report`)
- **What breaks:** `created_at::date` groups by the database session/UTC date instead of the `Asia/Dhaka` business day. A booking paid at `2026-12-30T18:15:00Z` (`2026-12-31 00:15+06:00`, like `B2` in Appendix B) lands on Dec 30 instead of Dec 31. It also omits zero-sale days, unconfirmed/cancelled filtering, and total revenue grouping.
- **Exact fix:** Filter paid statuses (`paid`, `partially_cancelled`, `cancelled`), group by `(paid_at AT TIME ZONE 'Asia/Dhaka')::date`, and `LEFT JOIN` against `generate_series(start_date, end_date, interval '1 day')`.

### 15. [MEDIUM — Performance] Severe N+1 queries and unbounded memory in `sales_report`
- **Location:** Lines 33–38 (`sales_report`)
- **What breaks:** For 10,000 bookings on a day, this runs **1 + 1 + 10,000 + 10,000 = 20,002+ SQL queries** (`booking.user.email` + `booking.seats.all()` + `s.seat.label` per seat) and loads every ID into memory with no pagination — blowing way past the `<300ms` SLA and scaling linearly with row count (fails `TC-22`).
- **Exact fix:** Use a single parameterized SQL query joining `ticketing_user` and aggregating seat labels (with `array_agg`), combined with keyset cursor pagination `(created_at, id) < (%s, %s)` and composite PostgreSQL indexes (`(event_id, created_at, id)`).

### 16. [MEDIUM — Reliability] Unvalidated inputs and unhandled exceptions
- **Location:** Lines 3, 4, 17, 19, 20, 29 (`create_hold`, `payment_webhook`, `sales_report`)
- **What breaks:** Missing fields or bad JSON raise unhandled `KeyError`, `JSONDecodeError`, `ValueError`, or `DoesNotExist` causing HTTP `500` responses (and leaking stack traces when `DEBUG=True`). Worse, `payment_webhook` has no try/except around `json.loads` or `Booking.objects.get`, so a single unknown `payment_ref` triggers endless gateway retries.
- **Exact fix:** Validate headers, JSON payloads, types, and query parameters explicitly; return `400`/`401`/`404` structured JSON errors cleanly (and `200` logged as error for unknown `payment_ref` if signature is valid, avoiding infinite retry loops).
