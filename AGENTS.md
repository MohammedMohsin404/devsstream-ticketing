# DevsStream Live Event Ticketing Platform — Agent Rules

Always read `DevsStream_Assessment_Antigravity_Brief.md` and obey **all** rules in `.agent/rules/` before writing or editing code:

1. [postgresql-concurrency.md](.agent/rules/postgresql-concurrency.md) — PostgreSQL mandatory, row/event-level sorted locking, lonely-seat atomicity, DB constraints, immediate expiry, `Idempotency-Key`, real parallel PG tests.
2. [pricing-money-clock.md](.agent/rules/pricing-money-clock.md) — Pure `price_booking(...)`, integer poisha (zero floats), half-up rounding, largest-remainder allocation, refund tiers, injectable `get_now()` clock.
3. [webhooks-idempotency.md](.agent/rules/webhooks-idempotency.md) — HMAC-SHA256 `{X-Timestamp}.{raw_body}`, 300s skew check, append-only `WebhookEvent`, strict state machine, amount check, idempotent Redis ticket worker.
4. [data-driven-security-rbac.md](.agent/rules/data-driven-security-rbac.md) — Zero hardcoded venue/promo/price data, `customer`/`organizer` RBAC on REST & WebSocket (`404` cross-customer, `403` organizer routes), rate limiting, env secrets.
5. [performance-reports.md](.agent/rules/performance-reports.md) — 200k paid bookings seed, `Asia/Dhaka` `generate_series` daily report, constant SQL query count, keyset/cursor pagination, `<300ms`, `PERFORMANCE.md` with `EXPLAIN ANALYZE`.
6. [frontend-a11y-realtime.md](.agent/rules/frontend-a11y-realtime.md) — React/Next.js + strict TypeScript, 4 screens, `<1s` WebSocket sync + auto-resync, 360px responsive, keyboard navigation, non-color seat states, WCAG AA, all 5 UI states.
7. [ui-library-references.md](.agent/rules/ui-library-references.md) — Curated frontend UI/motion/chart foundation from the user's link library (single consistent stack, lightweight, accessible).

## Standing Workflow
- Check `DECISIONS.md` Checkpoints (`C1`–`C4`) **before** implementing Parts A, B, C, and F respectively.
- Make small, meaningful Git commits after each phase.
- Do **not** skip verification; run real PostgreSQL tests (`TC-01`–`TC-22`) and audit before claiming completion.
