# Data-Driven Design, Security & RBAC

## Zero Hardcoded Venue or Promo Data
- Sections, rows, seat layouts, seat counts, base prices, hold limits, hold duration, early-bird/group promotions, coupons, service fee bounds, VAT rate, and refund tiers **must all live in PostgreSQL**.
- Loading a completely different venue/event with different rows, sections, prices, and promotions must work with **zero code edits** in backend or frontend.
- Never hardcode `"VIP"`, `"GOLD"`, `"SILVER"`, `"STAGE15"`, `"A"`, `"B"`, `"C"`, `3500`, `2250`, `1275`, etc. in application logic or UI components.

## Roles & Server-Side RBAC
- Two roles: `customer` and `organizer`.
- Enforce authorization **server-side** on **both REST endpoints and WebSocket connections** (never trust client-supplied `user_id` or role).
- Customer accessing another customer's booking/hold/tickets → return HTTP **`404`** (not `403`, to avoid leaking existence) (`TC-20`).
- Customer calling organizer endpoints or organizer-only WebSocket channels → return HTTP **`403`** (`TC-20`).
- Organizers can access and report on **only their own events** (`event.organizer_id == request.user.id`).

## Authentication & Secrets
- Document auth strategy (session vs. JWT) and browser storage choice in `README.md` with security rationale.
- Read **all** secrets (`SECRET_KEY`, `DATABASE_URL`, `REDIS_URL`, `WEBHOOK_SECRET`, etc.) from environment variables.
- Commit `.env.example` with variable names and placeholder/empty values only — **never** commit real secrets.

## Input Validation & Rate Limiting
- Parameterized ORM/SQL queries everywhere (zero f-string SQL interpolation).
- Rate-limit `POST /holds` per authenticated account (Redis-backed sliding/fixed window) returning HTTP `429` with `Retry-After` when exceeded.
- Never expose stack traces, internal IDs of unrelated users, or sensitive fields in API errors.
