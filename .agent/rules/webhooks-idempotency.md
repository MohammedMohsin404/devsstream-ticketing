# Webhooks, Payment State Machine & Idempotency

## HMAC Verification & Replay Protection
- Endpoint: `POST /webhooks/payment`
- Verify `X-Signature` using `hmac.compare_digest` (constant-time) against:
  `HMAC-SHA256(WEBHOOK_SECRET, f"{X-Timestamp}.{raw_body_bytes}".encode()).hexdigest()`
- Use the **exact raw request bytes** (`request.body`), never re-serialized `json.dumps(body)`.
- Reject missing/malformed headers, invalid signature, or `abs(get_now().timestamp() - int(X-Timestamp)) > 300` with HTTP `401`/`400` and **zero DB state change** (`TC-19`).

## Append-Only Webhook Event Log
- Persist **every** verified (and optionally rejected attempt in a separate audit record or flagged row — never delete) webhook event in an append-only `WebhookEvent` table with a unique `event_id`.
- On duplicate `event_id`, return `200 OK` idempotently without re-applying state transitions.
- Never allow deletes or updates to historical payload columns.

## Strict Booking State Machine
- **Never** mark a booking `paid` from a frontend redirect or client API call.
- Valid transitions enforced server-side inside `transaction.atomic()` with `select_for_update()`:
  - `pending_payment` → `paid` (verified `payment.succeeded`, valid amount, hold active or seats still available)
  - `pending_payment` → `failed` (verified `payment.failed`)
  - `pending_payment` → `expired` (hold expired before payment)
  - `pending_payment` → `needs_refund` (late `payment.succeeded` after hold expiry and seats already taken by another customer — `TC-18`)
  - `expired` → `paid` (late `payment.succeeded` when all seats are still unowned)
  - `expired` → `needs_refund` (late `payment.succeeded` when any seat was already taken)
  - `paid` → `partially_cancelled` (1+ seats cancelled, 1+ seats remain active)
  - `paid` → `cancelled` (all seats cancelled)
  - `partially_cancelled` → `partially_cancelled` / `cancelled`
- **Terminal / guarded:** `paid` (and `partially_cancelled`/`cancelled`) must **never** regress to `failed` or `pending_payment` (`TC-17`).

## Amount Validation
- Compare webhook `amount` (whole BDT) strictly against booking `payable_bdt` (`payable_poisha // 100`).
- On mismatch, do **not** confirm the booking; record `payment_mismatch` reason visibly on the payment/alert record for the organizer.

## Idempotent Background Ticket Issuance
- Enqueue ticket issuance via Redis worker **after commit** (`transaction.on_commit(...)`) and provide a reconciliation/recovery path if the process crashes between commit and enqueue (`C3`).
- The ticket job must be strictly idempotent using a DB unique constraint on `Ticket(booking_seat_id)` (e.g. `get_or_create` / `INSERT ... ON CONFLICT DO NOTHING`) so parallel or retried executions produce **exactly 1 ticket per paid seat** (`TC-16`).

## Hold Idempotency
- `POST /holds` honors `Idempotency-Key` scoped per `(user_id, key)`: identical payload returns the stored response and creates no duplicate hold (`TC-15`).
