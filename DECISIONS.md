# Engineering Decisions & Checkpoints (`DECISIONS.md`)

## Checkpoints (Answered Before Coding Each Part)

### C1 — Part A: Locking Strategy for Concurrent Lonely-Seat Races
Row E is empty. Customer 1 holds `E-1, E-2` while Customer 2 simultaneously holds `E-4, E-5`. Each request is valid alone, yet together they leave `E-3` lonely.

If we lock **only the requested seats**, PostgreSQL acquires disjoint row locks (`{E-1, E-2}` vs `{E-4, E-5}`) so both transactions run in parallel under `READ COMMITTED`. Each transaction reads Row E's snapshot *before* the other commits, sees no lonely seat, and commits — violating the no-lonely-seat invariant and isolating `E-3`.

**What we lock instead:** Inside `transaction.atomic()`, we lock **every affected `Row` record** using `Row.objects.select_for_update().filter(event=event, id__in=sorted(target_row_ids)).order_by("id")`. Locking full rows in deterministic ascending ID order solves both problems at once: Customer 1 and Customer 2 serialize on Row E's lock (so the loser re-reads the committed hold and gets a `400 NO_LONELY_SEAT` citing `E-3` — `TC-06`), and reverse-order requests like `[C-1, C-2, C-3]` vs `[C-3, C-2, C-1]` acquire locks in the exact same order, eliminating deadlocks (`TC-07`).

---

### C2 — Part B: Why Floats Fail & Manual Rounding Breakdown of `TC-11`
**Why floating-point money is dangerous:** IEEE-754 binary floats cannot represent base-10 decimals like `0.10`, `0.025`, or `1275.00` ratios exactly (e.g., `0.1 + 0.2 == 0.30000000000000004`). Small representation errors accumulate across per-seat discounts, percentage fees, VAT, and proportional allocations, causing penny/poisha drift where `sum(seat_net_prices) != subtotal - discount` or where `.5` rounds inconsistently. Storing all money as integer **poisha** (`1 BDT = 100 poisha`) with explicit integer half-up division `(num + denom/2)` eliminates binary drift completely.

**Manual calculation for `TC-11` (`Z = H-1, H-2, H-3, H-4`, `2026-12-31 23:59:59+06:00`, coupon `STAGE15`):**
1. **Gross:** 4 × SILVER (`1,275.00 BDT` = `127,500` poisha) = `510,000` poisha (`5,100.00 BDT`).
2. **P1 Early Bird (12% per SILVER seat):** `127,500 × 12 / 100 = 15,300` poisha (`153.00 BDT`) per seat × 4 = `61,200` poisha (`612.00 BDT`).
   - `subtotal = 510,000 - 61,200 = 448,800` poisha (`4,488.00 BDT`).
3. **Booking Discount:** `STAGE15` requires `subtotal >= 500,000` poisha (`5,000.00 BDT`), so it is ineligible. P2 Group applies (4 ≥ 4 seats):
   - `448,800 × 8 / 100 = 35,904` poisha (`359.04 BDT`).
   - `after_discount = 448,800 - 35,904 = 412,896` poisha (`4,128.96 BDT`).
4. **Service Fee (2.5% of `412,896`, clamped `[4,000, 15,000]`):**
   - Exact: `412,896 × 250 / 10,000 = 103,224,000 / 10,000 = 10,322.4` poisha.
   - Remainder is `4,000 / 10,000 = 0.4 < 0.5`, so round half-up gives **`10,322` poisha (`103.22 BDT`)** (inside `[4,000, 15,000]`).
5. **VAT (5% of `412,896 + 10,322 = 423,218`):**
   - Exact: `423,218 × 500 / 10,000 = 211,609,000 / 10,000 = 21,160.9` poisha.
   - Remainder is `9,000 / 10,000 = 0.9 >= 0.5`, so round half-up gives **`21,161` poisha (`211.61 BDT`)**.
6. **Payable (rounded half-up to whole BDT):**
   - Raw: `423,218 + 21,161 = 444,379` poisha (`4,443.79 BDT`).
   - Remainder mod 100 is `79 >= 50`, so round half-up gives **`444,400` poisha (`4,444 BDT`)**.

---

### C3 — Part C: Crash After Payment Commit, Before Webhook Reply & Job Enqueue
Suppose our API commits `booking.status = 'paid'`, marks `BookingSeat` rows `active`, persists the append-only `WebhookEvent(event_id=...)`, and inserts a `TicketJob(status='pending')` outbox row inside **one atomic DB transaction** — then the process crashes before sending the HTTP `200` response or pushing the booking ID to Redis.

1. **No ticket or payment is lost:** Because the booking, payment, webhook log, and `TicketJob` outbox row committed atomically, the database is completely consistent.
2. **Gateway retry:** Because it received no `2xx`, the fake gateway retries the webhook with the same `event_id` (re-signed with a fresh `X-Timestamp`). Our endpoint hits the `UNIQUE(event_id)` constraint on `WebhookEvent`, skips re-applying state transitions, ensures `TicketJob` exists, and returns `200 OK {status: "duplicate"}` so the gateway stops retrying.
3. **Background recovery:** The `run_ticket_worker` process runs a periodic outbox reconciler every 5 seconds scanning `TicketJob WHERE status = 'pending'`. It finds the committed `pending` job left behind by the crashed API, invokes the idempotent `issue_tickets_for_booking(booking_id)` function (protected by `UNIQUE(booking_seat_id)` on `Ticket`), creates exactly 1 ticket per active seat, and marks `TicketJob.status = 'completed'`.
4. **Result:** Exactly-once payment confirmation and exactly-once ticket issuance even across hard crashes or Redis outages.

---

### C4 — Part F: Why Page 5,000 Is Slow With an Index & Keyset/Cursor Fix
With classic `OFFSET` pagination (`ORDER BY created_at DESC LIMIT 20 OFFSET 100000`), PostgreSQL still has to walk past and discard the first **100,000** matching index entries (and often heap-fetch visibility/join rows) just to return the next 20 rows. Latency grows linearly with page depth, so page 5,000 becomes noticeably slower than page 1 even with a B-tree index on `(event_id, created_at)`.

**Fix:** We replaced `OFFSET` with **keyset (cursor) pagination** over a composite index `(event_id, created_at, id)`. The API encodes the last row's `(created_at, id)` as an opaque Base64 cursor, and the next query seeks directly to `WHERE (b.created_at, b.id) < (%s, %s::uuid) ORDER BY b.created_at DESC, b.id DESC LIMIT 21`. That turns page 5,000 from an `O(N)` skip into an `O(log N)` B-tree seek that returns in milliseconds with constant SQL query count.

---

## Decision Points (D1–D7)

### D1 — Part A: Making Double-Selling Impossible in PostgreSQL
We combine **two layers** in PostgreSQL: (1) deterministic row-level pessimistic locking (`Row.objects.select_for_update().order_by("id")`) inside `transaction.atomic()` for every hold and late-webhook confirmation, and (2) a partial unique index `UNIQUE (event_id, seat_id) WHERE status = 'active'` on `ticketing_booking_seat` as a hard invariant. We rejected `SERIALIZABLE` isolation alone because under 50-way contention (`TC-05`) it triggers frequent `SerializationFailure` errors requiring retry loops and extra latency, whereas locking the target `Row` deterministically succeeds cleanly in one pass with zero deadlocks (`TC-07`).

### D2 — Part A: Only 2 Adjacent Free Seats Remain, Customer Wants 1
We enforce the **strict standard lonely-seat rule** and block selecting 1 of the 2 remaining adjacent seats (leaving 1 isolated seat violates the invariant). Allowing that exception introduces special-case complexity and contradicts the rule that customers must not create a *new* single empty seat, whereas the brief explicitly permits buying a *pre-existing* lonely seat (`TC-04`). Keeping the strict rule guarantees complete consistency across `TC-02`, `TC-03`, and the theoretical packing analysis in `Q6`.

### D3 — Part C: Payment Succeeds 1 Minute After Hold Expiry
When a verified `payment.succeeded` webhook arrives after hold expiry, we lock the booking's `Row` records and inspect live occupancy. If **all seats are still free** (nobody grabbed them during the 1-minute window), we atomically claim them, confirm the booking as `paid`, issue tickets, and log a note for the organizer. If **any seat was already held or sold to another customer**, the new owner keeps their seat, the late booking transitions to `needs_refund`, an alert is persisted and pushed live to the organizer dashboard, and the customer sees a clear refund-required banner in Checkout and My Bookings explaining no money was lost.

### D4 — Part C: Booking State Machine & Blocking Invalid Transitions
All booking states are `pending_payment`, `paid`, `partially_cancelled`, `cancelled`, `failed`, `expired`, and `needs_refund` (enforced by a PostgreSQL `CHECK` constraint). Valid transitions are: `pending_payment → paid | failed | expired | needs_refund`, `expired → paid | needs_refund` (only if seats are free vs. taken on late webhook), `paid → partially_cancelled | cancelled`, and `partially_cancelled → partially_cancelled | cancelled`. Every transition runs inside `transaction.atomic()` under `select_for_update()` in `services/webhooks.py` and `services/bookings.py`; invalid regressions like `payment.failed` after `paid` (`TC-17`) are explicitly ignored and recorded in the append-only `WebhookEvent` log as `ignored_out_of_order`.

### D5 — Part D: Mobile-First Seat Map Design & Screenshots
On small phones (360px), we kept the full contiguous row structure intact inside horizontally scrollable row tracks with a sticky bottom selection/checkout bar so users can always see seat count, total payable BDT, and the Hold button without losing context. We prioritized clear non-color state coding (distinct hatch patterns, `Check`/`Lock`/`X` icons, text labels, and descriptive `aria-label`s), full keyboard navigation (Arrow keys + Enter/Space), and live price preview directly alongside the map. We deliberately avoided heavy 3D/glass effects and sound effects so rendering stays fast on mobile devices and meets WCAG AA contrast. Screenshots are committed at `screenshots/seat-map-mobile-360.png` and `screenshots/seat-map-desktop.png`.

### D6 — Part D: Detecting & Recovering From 20 Missed WebSocket Messages
Every seat state mutation atomically increments `Event.seat_state_version` in PostgreSQL and includes that monotonic integer `version` in every WebSocket `seat_update` and `connected` frame. Each browser tracks its last applied `versionRef`; when a `connected` message arrives with `version > versionRef` after reconnect — or a live delta arrives with `version > versionRef + 1` — the client immediately recognizes a gap and performs a silent `GET /api/events/{id}/seats/` resync with no page reload. Any selected seat that became unavailable during the outage is cleanly removed while preserving the rest of the user's selection and displaying an exact alert naming the taken seat(s).

### D7 — Part F: Scaling a Hot Drop (20,000 Concurrent Seat Map Viewers in 1 Minute)
*(Architecture analysis only — not implemented.)* The **first bottleneck** will be Postgres read/connection load and synchronous seat-map snapshot fan-out (`GET /api/events/{id}/seats/` + WebSocket `group_send` overhead) when 20k browsers reconnect or refresh simultaneously, followed by `Row` lock contention on `POST /holds` for the hottest front rows. I would fix bottlenecks in this order: (1) serve seat-map snapshots from **Redis / CDN edge cache** invalidated asynchronously by version bump, (2) add **PgBouncer** connection pooling and keep WebSocket fan-out on a horizontally scaled Redis cluster with **jittered reconnect backoff** and delta batching (coalesce updates every 100–200ms), (3) put a **virtual waiting room / admission queue** (Redis token bucket) in front of `POST /holds` so only a controlled wave hits the DB locks at once, and (4) read-replicate organizer dashboards separately from the transactional primary.
