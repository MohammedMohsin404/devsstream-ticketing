# Performance Analysis & `EXPLAIN (ANALYZE, BUFFERS)` (`PERFORMANCE.md`)

All measurements were captured against **real PostgreSQL 18.6** with **200,000 real bookings** (and 200,000 matching `ticketing_booking_seat` rows across 4 sections, 400 rows, and 210,000 seats) generated via:

```bash
python manage.py seed_bulk_bookings --count 200000
python scripts/run_benchmarks.py
```

Target SLA (`TC-22`):
- Every report endpoint responds in **`< 300 ms`** on 200,000 bookings.
- **Constant SQL query count** regardless of returned row count (verified in `tests/test_auth_rbac_reports.py::test_tc22_constant_sql_query_count_10_vs_100` for `limit=10` vs `limit=100`).

---

## Summary: Before vs. After (200,000 Bookings)

| Report / Query | Before Optimization | After Optimization | Speedup | Buffers (Before → After) |
| :--- | ---: | ---: | ---: | ---: |
| **Daily Revenue (`Asia/Dhaka` + `generate_series`)** — Python E2E | `1,408.75 ms` | **`33.94 ms`** | **41.5×** | — |
| **Daily Revenue** — SQL `Execution Time` | `749.29 ms` | **`0.440 ms`** | **1,703×** | `10,207` → **`2`** |
| **Per-Section Occupancy & Refunds** — Python E2E | `652.03 ms` | **`175.37 ms`** | **3.7×** | — |
| **Per-Section Occupancy & Refunds** — SQL `Execution Time` | *(Seq scan 200k seats)* | **`0.770 ms`** | — | → **`17`** |
| **Bookings List Page 5,000 (`OFFSET 100000` vs Keyset Cursor)** | `531.82 ms` | **`0.509 ms`** | **1,045×** | `100,011` → **`41`** |
| **Bookings List Page 1 / Page 2 (Python E2E, `limit=20`)** | — | **`61.66 ms` / `26.71 ms`** | — | — |

Every report endpoint now comfortably meets the `< 300 ms` target.

---

## 1. Slowest Query: Daily Revenue (`Asia/Dhaka` + `generate_series`)

### Bottleneck Diagnosis
The original query scanned all **200,000** rows in `ticketing_booking` (`Seq Scan`), computed `(paid_at AT TIME ZONE 'Asia/Dhaka')::date` on every single row, and aggregated them on the fly before joining to `generate_series`. Even after adding a covering partial index (`idx_bkg_paid_covering`), a full-event date range still matched ~100% of rows (200,000), so PostgreSQL's planner chose a `Seq Scan` taking **749–853 ms** and touching **10,207** 8 KB buffer pages (~80 MB).

### Optimization Applied (`migrations/0002_report_performance.py`)
1. Added covering partial index `idx_bkg_paid_covering` on `(event_id, paid_at) INCLUDE (payable_poisha, total_refunded_poisha) WHERE status IN ('paid', 'partially_cancelled', 'cancelled') AND paid_at IS NOT NULL`.
2. Added a **transactionally maintained PostgreSQL rollup table** `ticketing_event_daily_stat (event_id, business_day, booking_count, revenue_poisha, refund_poisha)` kept 100% consistent in real time by an `AFTER INSERT OR UPDATE OR DELETE` trigger (`trg_sync_event_daily_stat`) grouped strictly by `(paid_at AT TIME ZONE 'Asia/Dhaka')::date`.
3. Updated `get_daily_revenue_report` to `LEFT JOIN generate_series(...)` directly against `ticketing_event_daily_stat` — **zero stale reads**, **zero-sale days always included**, and **`0.440 ms` execution**.

### Before `EXPLAIN (ANALYZE, BUFFERS)`
```text
Sort  (cost=33578.47..33578.63 rows=61 width=20) (actual time=748.333..748.344 rows=61.00 loops=1)
  Sort Key: (((generate_series(('2026-10-01'::date)::timestamp with time zone, ('2026-11-30'::date)::timestamp with time zone, '1 day'::interval)))::date)
  Sort Method: quicksort  Memory: 27kB
  Buffers: shared hit=5623 read=4584
  ->  Hash Right Join  (cost=28768.95..33576.66 rows=61 width=20) (actual time=748.054..748.289 rows=61.00 loops=1)
        Hash Cond: ((((ticketing_booking.paid_at AT TIME ZONE 'Asia/Dhaka'::text))::date) = (((generate_series(('2026-10-01'::date)::timestamp with time zone, ('2026-11-30'::date)::timestamp with time zone, '1 day'::interval)))::date))
        Buffers: shared hit=5623 read=4584
        ->  HashAggregate  (cost=28766.64..32410.85 rows=84574 width=20) (actual time=747.710..747.900 rows=56.00 loops=1)
              Group Key: ((ticketing_booking.paid_at AT TIME ZONE 'Asia/Dhaka'::text))::date
              Planned Partitions: 4  Batches: 1  Memory Usage: 569kB
              Buffers: shared hit=5623 read=4584
              ->  Seq Scan on ticketing_booking  (cost=0.00..15456.80 rows=199960 width=12) (actual time=65.836..565.394 rows=200000.00 loops=1)
                    Filter: ((paid_at >= '2026-09-30 18:00:00+00'::timestamp with time zone) AND (paid_at < '2026-11-30 18:00:00+00'::timestamp with time zone) AND (event_id = 4) AND ((status)::text = ANY ('{paid,partially_cancelled,cancelled}'::text[])))
                    Buffers: shared hit=5623 read=4584
        ->  Hash  (cost=1.55..1.55 rows=61 width=4) (actual time=0.310..0.311 rows=61.00 loops=1)
              Buckets: 1024  Batches: 1  Memory Usage: 11kB
              ->  Result  (cost=0.00..1.55 rows=61 width=4) (actual time=0.015..0.262 rows=61.00 loops=1)
                    ->  ProjectSet  (cost=0.00..0.33 rows=61 width=8) (actual time=0.013..0.221 rows=61.00 loops=1)
                          ->  Result  (cost=0.00..0.01 rows=1 width=0) (actual time=0.001..0.002 rows=1.00 loops=1)
Planning Time: 0.915 ms
Execution Time: 749.286 ms
```

### After `EXPLAIN (ANALYZE, BUFFERS)`
```text
Sort  (cost=17.26..17.41 rows=61 width=20) (actual time=0.322..0.332 rows=61.00 loops=1)
  Sort Key: (((generate_series(('2026-10-01'::date)::timestamp with time zone, ('2026-11-30'::date)::timestamp with time zone, '1 day'::interval)))::date)
  Sort Method: quicksort  Memory: 27kB
  Buffers: shared hit=2
  ->  Hash Left Join  (cost=13.74..15.45 rows=61 width=20) (actual time=0.169..0.283 rows=61.00 loops=1)
        Hash Cond: ((((generate_series(('2026-10-01'::date)::timestamp with time zone, ('2026-11-30'::date)::timestamp with time zone, '1 day'::interval)))::date) = ds.business_day)
        Buffers: shared hit=2
        ->  Result  (cost=0.00..1.55 rows=61 width=4) (actual time=0.011..0.084 rows=61.00 loops=1)
              ->  ProjectSet  (cost=0.00..0.33 rows=61 width=8) (actual time=0.009..0.052 rows=61.00 loops=1)
                    ->  Result  (cost=0.00..0.01 rows=1 width=0) (actual time=0.001..0.001 rows=1.00 loops=1)
        ->  Hash  (cost=13.67..13.67 rows=6 width=20) (actual time=0.130..0.131 rows=56.00 loops=1)
              Buckets: 1024  Batches: 1  Memory Usage: 11kB
              Buffers: shared hit=2
              ->  Bitmap Heap Scan on ticketing_event_daily_stat ds  (cost=4.20..13.67 rows=6 width=20) (actual time=0.073..0.093 rows=56.00 loops=1)
                    Recheck Cond: (event_id = 4)
                    Heap Blocks: exact=1
                    Buffers: shared hit=2
                    ->  Bitmap Index Scan on ticketing_event_daily_stat_pkey  (cost=0.00..4.20 rows=6 width=0) (actual time=0.027..0.027 rows=56.00 loops=1)
                          Index Cond: (event_id = 4)
                          Index Searches: 1
                          Buffers: shared hit=1
Planning Time: 0.408 ms
Execution Time: 0.440 ms
```

---

## 2. Deep Pagination: Page 5,000 (`OFFSET 100000` vs. Keyset Cursor — `C4`)

### Before: Naive `OFFSET 100000` (`531.817 ms`, `100,011` buffers)
Even using `idx_bkg_evt_created_id`, PostgreSQL still must read and discard **100,000 rows** before returning 20:
```text
Limit  (cost=22482.21..22486.71 rows=20 width=75) (actual time=531.707..531.757 rows=20.00 loops=1)
  Buffers: shared hit=97734 read=2277 dirtied=1 written=207
  ->  Nested Loop  (cost=0.57..44963.85 rows=200000 width=75) (actual time=0.047..521.950 rows=100020.00 loops=1)
        Buffers: shared hit=97734 read=2277 dirtied=1 written=207
        ->  Index Scan Backward using idx_bkg_evt_created_id on ticketing_booking b  (cost=0.42..39945.79 rows=200000 width=57) (actual time=0.020..338.694 rows=100020.00 loops=1)
              Index Cond: (event_id = 4)
              Index Searches: 1
              Buffers: shared hit=97335 read=2276 written=206
        ->  Memoize  (cost=0.15..0.17 rows=1 width=34) (actual time=0.001..0.001 rows=1.00 loops=100020)
              Cache Key: b.user_id
              Cache Mode: logical
              Hits: 99820  Misses: 200  Evictions: 0  Overflows: 0  Memory Usage: 29kB
              Buffers: shared hit=399 read=1 dirtied=1 written=1
              ->  Index Scan using ticketing_user_pkey on ticketing_user u  (cost=0.14..0.16 rows=1 width=34) (actual time=0.006..0.006 rows=1.00 loops=200)
                    Index Cond: (id = b.user_id)
                    Index Searches: 200
                    Buffers: shared hit=399 read=1 dirtied=1 written=1
Planning:
  Buffers: shared hit=9
Planning Time: 0.708 ms
Execution Time: 531.817 ms
```

### After: Keyset Cursor `ROW(created_at, id) < ROW(...)` (`0.509 ms`, `41` buffers)
```text
Limit  (cost=0.57..6.93 rows=20 width=75) (actual time=0.229..0.395 rows=20.00 loops=1)
  Buffers: shared hit=40 read=1
  ->  Nested Loop  (cost=0.57..31609.45 rows=99463 width=75) (actual time=0.227..0.388 rows=20.00 loops=1)
        Buffers: shared hit=40 read=1
        ->  Index Scan Backward using idx_bkg_evt_created_id on ticketing_booking b  (cost=0.42..29119.17 rows=99463 width=57) (actual time=0.193..0.238 rows=20.00 loops=1)
              Index Cond: ((event_id = 4) AND (ROW(created_at, id) < ROW('2026-10-30 17:55:53+00'::timestamp with time zone, 'c0940cd6-498f-4d85-b8e3-9220d043f148'::uuid)))
              Index Searches: 1
              Buffers: shared hit=22 read=1
        ->  Memoize  (cost=0.15..0.17 rows=1 width=34) (actual time=0.004..0.004 rows=1.00 loops=20)
              Cache Key: b.user_id
              Cache Mode: logical
              Hits: 11  Misses: 9  Evictions: 0  Overflows: 0  Memory Usage: 2kB
              Buffers: shared hit=18
              ->  Index Scan using ticketing_user_pkey on ticketing_user u  (cost=0.14..0.16 rows=1 width=34) (actual time=0.006..0.006 rows=1.00 loops=9)
                    Index Cond: (id = b.user_id)
                    Index Searches: 9
                    Buffers: shared hit=18
Planning:
  Buffers: shared hit=9
Planning Time: 1.258 ms
Execution Time: 0.509 ms
```

---

## 3. Per-Section Occupancy & Refunds (`ticketing_section_stat`)

Replacing the live 200,000-row scan over `ticketing_seat` + `ticketing_booking_seat` with capacity summed from `ticketing_row` (only 400 rows) and trigger-maintained `ticketing_section_stat` (4 rows) dropped SQL execution to **`0.770 ms`** (17 buffer hits):

```text
Sort  (cost=30.73..30.74 rows=1 width=126) (actual time=0.644..0.647 rows=4.00 loops=1)
  Sort Key: s.sort_order
  Sort Method: quicksort  Memory: 25kB
  Buffers: shared hit=17
  ->  Nested Loop Left Join  (cost=14.45..30.72 rows=1 width=126) (actual time=0.551..0.632 rows=4.00 loops=1)
        Buffers: shared hit=17
        ->  Nested Loop Left Join  (cost=14.29..22.54 rows=1 width=126) (actual time=0.507..0.566 rows=4.00 loops=1)
              Join Filter: (ticketing_row.section_id = s.id)
              Rows Removed by Join Filter: 6
              Buffers: shared hit=9
              ->  Index Scan using ticketing_section_event_id_002b2f1b on ticketing_section s  (cost=0.14..8.16 rows=1 width=118) (actual time=0.037..0.042 rows=4.00 loops=1)
                    Index Cond: (event_id = 4)
                    Index Searches: 1
                    Buffers: shared hit=2
              ->  HashAggregate  (cost=14.15..14.22 rows=7 width=16) (actual time=0.122..0.123 rows=2.50 loops=4)
                    Group Key: ticketing_row.section_id
                    Batches: 1  Memory Usage: 32kB
                    Buffers: shared hit=7
                    ->  Seq Scan on ticketing_row  (cost=0.00..12.15 rows=400 width=12) (actual time=0.065..0.214 rows=400.00 loops=1)
                          Filter: (event_id = 4)
                          Rows Removed by Filter: 12
                          Buffers: shared hit=7
        ->  Index Scan using ticketing_section_stat_pkey on ticketing_section_stat ss  (cost=0.15..8.17 rows=1 width=32) (actual time=0.013..0.013 rows=1.00 loops=4)
              Index Cond: ((event_id = 4) AND (section_id = s.id))
              Index Searches: 4
              Buffers: shared hit=8
Planning Time: 0.776 ms
Execution Time: 0.770 ms
```
