# PostgreSQL Concurrency & Atomic Seat Holds

## Mandatory Database
- **PostgreSQL only** (no SQLite anywhere — not in dev, not in tests, not in CI).
- Concurrency tests (`TC-05`, `TC-06`, `TC-07`, `TC-16`) **must** run against real PostgreSQL using parallel connections/threads (never mocked, never sequential).

## Double-Booking & Lonely-Seat Atomicity
- **Never** rely on pre-insert app-level checks (`if not Hold.objects.filter(...).exists(): Hold.objects.create(...)`).
- Inside `transaction.atomic()`, acquire a **deterministic lock** before reading occupancy or validating the lonely-seat rule:
  - Lock the target `Row` records (or `Event` row) using `select_for_update()` ordered by primary key (`order_by("id")`).
  - Locking **only the requested seats** is broken for `C1` / `TC-06` (`[E-1, E-2]` vs `[E-4, E-5]` leave `E-3` lonely). Locking the **affected `Row` records in ascending ID order** (or the `Event` row when checking cross-row constraints) guarantees both:
    - **C1 / TC-06:** zero lonely-seat races on the same row.
    - **TC-07:** zero deadlocks or HTTP 500s on reverse-order seat selections (`[C-1, C-2, C-3]` vs `[C-3, C-2, C-1]`).
  - Always sort requested seat IDs deterministically before any lock or write.
- Add **PostgreSQL constraints** as a defense-in-depth safety net:
  - Unique partial index / constraint preventing two active paid `BookingSeat` rows for the same `(event_id, seat_id)`.
  - Unique constraint on `HoldSeat(hold_id, seat_id)` and `Ticket(booking_seat_id)`.
  - DB `CheckConstraint`s for positive quantities, non-negative money, valid `expires_at > created_at`.
- **Immediate Expiry:** Treat holds as expired the instant `expires_at <= get_now()` in every occupancy query and lock check — never wait for a background worker to reap expired holds (`TC-14`).
- **Conflict Response:** Return HTTP `409 Conflict` listing the exact taken/held seat codes when any requested seat is unavailable.
- **Idempotency:** Support `Idempotency-Key` header on `POST /holds` backed by a DB unique constraint on `(user_id, key)` so concurrent duplicate requests return the exact same hold (`TC-15`).
- **Error Aggregation:** Return **all** validation/lonely-seat violations together in a single response with `{rule_id, seat, message}`.
