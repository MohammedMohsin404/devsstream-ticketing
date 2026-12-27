# DhakaLive — Live Event Ticketing Platform (DevsStream Assessment)

Production-grade **Live Event Ticketing Platform** built with **Django / DRF + Channels**, **PostgreSQL**, **Redis**, and **Next.js (App Router, strict TypeScript)** fulfilling **Parts A–G** and acceptance tests **TC-01 to TC-22**.

---

## Quick Start (`docker compose up`)

From a clean clone:

```bash
cp .env.example .env   # optional — compose provides safe local dev defaults
docker compose up --build
```

Services started:
| Service | Port | Purpose |
| :--- | :--- | :--- |
| `db` | `5432` | PostgreSQL 16 (mandatory; no SQLite) |
| `redis` | `6379` | Channel layer fan-out, ticket queue, rate limiting |
| `api` | `8000` | Django/DRF + Daphne ASGI (REST + WebSocket), runs migrations & seeds Appendix A |
| `worker` | — | Idempotent Redis ticket issuance worker + transactional outbox reconciler (`C3`) |
| `web` | `3000` | Next.js 15 TypeScript strict 4-screen responsive UI |

Open `http://localhost:3000`.

### Seeded Test Accounts
| Role | Email | Password |
| :--- | :--- | :--- |
| **Customer 1** | `customer@example.com` | `Customer123!` |
| **Customer 2** | `customer2@example.com` | `Customer123!` |
| **Organizer** | `organizer@example.com` | `Organizer123!` |

*(All passwords can be overridden via environment variables in `.env`.)*

### Load 200,000-Booking Benchmark Dataset (Part F)
```bash
docker compose exec api python manage.py seed_bulk_bookings --count 200000
```

---

## Single Command to Run All Tests (`TC-01`–`TC-22`)

```bash
docker compose exec api pytest
```

Or locally with PostgreSQL configured in `DATABASE_URL`:
```bash
cd backend
pytest
```

All concurrency tests (`TC-05`, `TC-06`, `TC-07`, `TC-16`) execute **real parallel threads against PostgreSQL** — never mocked and never SQLite.

---

## Architecture Diagram

```mermaid
flowchart LR
    Browser["Next.js Web UI\n(Strict TS, 4 Screens)"] -->|REST + HttpOnly Cookie| API["Django / DRF + Daphne\n(ASGI)"]
    Browser -->|WebSocket <1s| API
    API -->|Row Locks, Constraints,\nOutbox & Reports| PG[("PostgreSQL\n(Integer Poisha)")]
    API -->|Pub/Sub, Rate Limit,\nTicket Job Queue| Redis[("Redis")]
    Worker["run_ticket_worker\n(Idempotent + Reconciler)"] -->|BLPOP + Outbox Scan| Redis
    Worker -->|UNIQUE(booking_seat_id)| PG
    Gateway["Fake Payment Gateway\n(Appendix C, 4 Actions)"] -->|HMAC-SHA256 Raw Body\nPOST /webhooks/payment| API
```

### Core Engineering Principles
1. **100% Data-Driven:** Sections, rows, seat layouts, base prices, hold limits, hold duration, early-bird/group promotions, coupons, service fee bounds, VAT rate, and refund tiers live in PostgreSQL. Loading another venue requires **zero code edits**.
2. **Injectable Server Clock:** Every time check calls `common.clock.get_now()` (UTC aware), overrideable via `override_now(...)` in tests.
3. **Integer Poisha Money (Zero Floats):** All amounts are `BigIntegerField` poisha (`1 BDT = 100 poisha`) computed by the pure function `pricing.engine.price_booking(...)` with exact integer half-up rounding and largest-remainder discount allocation.
4. **Concurrency & Crash Safety:** Deterministic `Row.select_for_update().order_by("id")` prevents both lonely-seat races (`C1`/`TC-06`) and deadlocks (`TC-07`), backed by a partial unique DB index on active sold seats and a transactional outbox `TicketJob` table (`C3`).

---

## Database Schema (Constraints & Indexes)

| Table | Key Constraints & Indexes |
| :--- | :--- |
| `ticketing_user` | `UNIQUE(email)`, `CHECK(role IN ('customer', 'organizer'))` |
| `ticketing_event` | `UNIQUE(slug)`, `CHECK(max_seats_per_booking > 0)`, `CHECK(hold_duration_seconds > 0)`, `CHECK(service_fee_max_poisha >= service_fee_min_poisha)`, monotonic `seat_state_version` |
| `ticketing_section` | `UNIQUE(event_id, code)`, `CHECK(base_price_poisha >= 0)` |
| `ticketing_row` | `UNIQUE(event_id, code)`, `CHECK(seat_count > 0)`, `INDEX(event_id, sort_order)` |
| `ticketing_seat` | `UNIQUE(row_id, seat_number)`, `UNIQUE(event_id, label)`, `INDEX(event_id, row_id, seat_number)`, `INDEX(event_id, section_id)` |
| `ticketing_promotion` | `UNIQUE(event_id, code)`, `CHECK(0 <= discount_bps <= 10000)` |
| `ticketing_coupon` | `UNIQUE(event_id, code)`, `CHECK(0 <= discount_bps <= 10000)`, `CHECK(min_subtotal_poisha >= 0)` |
| `ticketing_refund_tier` | `UNIQUE(event_id, min_hours_before_event)`, `CHECK(0 <= refund_bps <= 10000)` |
| `ticketing_hold` | `CHECK(expires_at > created_at)`, `CHECK(payable_poisha >= 0)`, `INDEX(event_id, status, expires_at)`, `INDEX(user_id, status, expires_at)` |
| `ticketing_hold_seat` | `UNIQUE(hold_id, seat_id)`, `INDEX(event_id, seat_id, is_active)` |
| `ticketing_idempotency_key` | `UNIQUE(user_id, endpoint, key)` |
| `ticketing_booking` | `UNIQUE(booking_code)`, `UNIQUE(payment_ref)`, `CHECK(valid status)`, `CHECK(payable_poisha >= 0)`, `CHECK(total_refunded_poisha >= 0)`, `INDEX(event_id, created_at, id)`, `INDEX(event_id, status, paid_at)`, `INDEX(user_id, created_at)` |
| `ticketing_booking_seat` | `UNIQUE(booking_id, seat_id)`, **partial `UNIQUE(event_id, seat_id) WHERE status = 'active'`**, `INDEX(event_id, section_id, status)`, `INDEX(event_id, seat_id, status)` |
| `ticketing_ticket` | `OneToOne(booking_seat_id)` (exactly 1 ticket per seat), `UNIQUE(ticket_code)` |
| `ticketing_payment` | `INDEX(booking_id, status)` |
| `ticketing_webhook_event` | **Append-only** (`delete()` raises `PermissionError`), `UNIQUE(event_id)`, `INDEX(payment_ref, received_at)` |
| `ticketing_ticket_job` | `OneToOne(booking_id)` transactional outbox (`C3`) |

---

## Auth Choice & Browser Storage Rationale

- **Choice:** Django **HttpOnly, `SameSite=Lax` Session Cookie** (`sessionid`) paired with CSRF protection (`csrftoken` sent via `X-CSRFToken`), proxied through Next.js rewrites (`next.config.ts`) so REST calls stay same-origin on port `3000`.
- **Why:** Storing JWTs in `localStorage` exposes credentials to any XSS script. HttpOnly cookies cannot be read by JavaScript, can be revoked immediately server-side on logout, and work seamlessly with Django Channels' `AuthMiddlewareStack`.
- **Secondary signed tokens:** Short-lived signed `ws_token` (15m) is held **only in React memory** (never `localStorage`) for cross-port WebSocket handshakes, and a signed Bearer token is supported strictly for CLI/pytest automation.
- **RBAC:** Customer accessing another customer's booking/hold returns `404` (prevents existence enumeration); customer calling organizer endpoints or WebSocket channels returns `403`. Organizers see only their own events.

---

## Deliverables Index
- [`DECISIONS.md`](DECISIONS.md) — Checkpoints `C1`–`C4` & Decision Points `D1`–`D7`
- [`ANSWERS.md`](ANSWERS.md) — Verified answers `Q1`–`Q7` generated from live code
- [`PERFORMANCE.md`](PERFORMANCE.md) — Before/after `EXPLAIN (ANALYZE, BUFFERS)` on 200k bookings
- [`REVIEW.md`](REVIEW.md) — 16 real bugs found in Appendix D ordered by severity
- [`screenshots/`](screenshots/) — Mobile (360px) & Desktop seat map captures

---

## Trade-offs, Unfinished Items & Hours Spent
- **Trade-offs:** Row-level pessimistic locking (`select_for_update`) sacrifices a tiny amount of parallel throughput on the *exact same row* in exchange for deterministic zero-deadlock correctness and zero retry complexity.
- **Unfinished / Future (Bonus):** Waitlist queue after hold expiry is kept out of core scope. GitHub Actions CI ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) and a one-click cloud deploy blueprint ([`render.yaml`](render.yaml)) are included.
- **Actual Hours Spent:** `[FILL IN ACTUAL HOURS BEFORE SUBMISSION]`
