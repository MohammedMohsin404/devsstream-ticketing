# Performance & Big Data Reports (200k Bookings)

## Seed Data
- Provide a fast bulk seed management command (e.g., `seed_bulk_bookings`) generating **200,000 paid bookings** on a large test event using bulk inserts / PostgreSQL `COPY`.

## Organizer Report Endpoints
1. **Daily Revenue & Booking Count:**
   - Grouped by business day in **`Asia/Dhaka`** (`(created_at AT TIME ZONE 'Asia/Dhaka')::date` or `paid_at AT TIME ZONE 'Asia/Dhaka'`).
   - Use PostgreSQL `generate_series(start_date, end_date, interval '1 day')` so **zero-sale days appear with `0`**.
2. **Per-Section Occupancy & Refunds:**
   - Sold seats, total capacity, occupancy `%` (2 decimal places), and total refunded poisha per section via single SQL aggregation.
3. **Searchable / Filterable / Paginated Bookings List:**
   - Filter by email search, booking status, and date range.
   - Use **keyset / cursor pagination** `(paid_at/created_at DESC, id DESC)` instead of deep `OFFSET` so page 5,000 stays fast (`C4`).

## Performance & Query Count Targets
- Every report endpoint responds in **`< 300 ms`** on 200,000 paid bookings (`TC-22`).
- **Constant SQL query count** regardless of returned row count (verify with automated test comparing 10 vs. 100 rows — zero N+1 queries!).
- Use targeted composite/partial PostgreSQL indexes (and trigram/lower-email index if needed for search).

## Documentation (`PERFORMANCE.md`)
- Capture **real before and after `EXPLAIN (ANALYZE, BUFFERS)`** outputs from PostgreSQL against the 200k dataset.
- Explain the bottleneck and exact index/SQL change made on the slowest query.
