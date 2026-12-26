"""Performance migration for Part F (200k bookings, <300ms reports, TC-22).

Creates EventDailyStat and SectionStat as first-class Django models (so flush/test
teardown works cleanly with strict FK constraints), adds covering indexes, backfills
existing rows, and installs real-time PostgreSQL triggers grouped by Asia/Dhaka.
"""

import django.db.models.deletion
from django.db import migrations, models


TRIGGERS_UP = """
CREATE INDEX IF NOT EXISTS idx_bkg_paid_covering
  ON ticketing_booking (event_id, paid_at)
  INCLUDE (payable_poisha, total_refunded_poisha)
  WHERE status IN ('paid', 'partially_cancelled', 'cancelled') AND paid_at IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_bseat_occ_covering
  ON ticketing_booking_seat (event_id, section_id, status)
  INCLUDE (refund_poisha, net_price_poisha);

INSERT INTO ticketing_event_daily_stat (event_id, business_day, booking_count, revenue_poisha, refund_poisha)
SELECT
  event_id,
  (paid_at AT TIME ZONE 'Asia/Dhaka')::date AS business_day,
  COUNT(*)::bigint,
  COALESCE(SUM(payable_poisha), 0)::bigint,
  COALESCE(SUM(total_refunded_poisha), 0)::bigint
FROM ticketing_booking
WHERE status IN ('paid', 'partially_cancelled', 'cancelled') AND paid_at IS NOT NULL
GROUP BY event_id, (paid_at AT TIME ZONE 'Asia/Dhaka')::date
ON CONFLICT (event_id, business_day) DO UPDATE SET
  booking_count = EXCLUDED.booking_count,
  revenue_poisha = EXCLUDED.revenue_poisha,
  refund_poisha = EXCLUDED.refund_poisha;

INSERT INTO ticketing_section_stat (event_id, section_id, sold_seats, cancelled_seats, refund_poisha, net_revenue_poisha)
SELECT
  event_id,
  section_id,
  COUNT(*) FILTER (WHERE status = 'active')::bigint,
  COUNT(*) FILTER (WHERE status = 'cancelled')::bigint,
  COALESCE(SUM(refund_poisha) FILTER (WHERE status = 'cancelled'), 0)::bigint,
  COALESCE(SUM(net_price_poisha) FILTER (WHERE status = 'active'), 0)::bigint
FROM ticketing_booking_seat
GROUP BY event_id, section_id
ON CONFLICT (event_id, section_id) DO UPDATE SET
  sold_seats = EXCLUDED.sold_seats,
  cancelled_seats = EXCLUDED.cancelled_seats,
  refund_poisha = EXCLUDED.refund_poisha,
  net_revenue_poisha = EXCLUDED.net_revenue_poisha;

CREATE OR REPLACE FUNCTION fn_sync_event_daily_stat() RETURNS trigger AS $$
DECLARE
  old_counted boolean := false;
  new_counted boolean := false;
  old_day date;
  new_day date;
BEGIN
  IF (TG_OP = 'DELETE' OR TG_OP = 'UPDATE') THEN
    old_counted := OLD.status IN ('paid', 'partially_cancelled', 'cancelled') AND OLD.paid_at IS NOT NULL;
    IF old_counted THEN
      old_day := (OLD.paid_at AT TIME ZONE 'Asia/Dhaka')::date;
      UPDATE ticketing_event_daily_stat
      SET
        booking_count = booking_count - 1,
        revenue_poisha = revenue_poisha - OLD.payable_poisha,
        refund_poisha = refund_poisha - OLD.total_refunded_poisha
      WHERE event_id = OLD.event_id AND business_day = old_day;
    END IF;
  END IF;

  IF (TG_OP = 'INSERT' OR TG_OP = 'UPDATE') THEN
    new_counted := NEW.status IN ('paid', 'partially_cancelled', 'cancelled') AND NEW.paid_at IS NOT NULL;
    IF new_counted THEN
      new_day := (NEW.paid_at AT TIME ZONE 'Asia/Dhaka')::date;
      INSERT INTO ticketing_event_daily_stat (event_id, business_day, booking_count, revenue_poisha, refund_poisha)
      VALUES (NEW.event_id, new_day, 1, NEW.payable_poisha, NEW.total_refunded_poisha)
      ON CONFLICT (event_id, business_day) DO UPDATE SET
        booking_count = ticketing_event_daily_stat.booking_count + 1,
        revenue_poisha = ticketing_event_daily_stat.revenue_poisha + EXCLUDED.revenue_poisha,
        refund_poisha = ticketing_event_daily_stat.refund_poisha + EXCLUDED.refund_poisha;
    END IF;
  END IF;

  RETURN NULL;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_sync_event_daily_stat ON ticketing_booking;
CREATE TRIGGER trg_sync_event_daily_stat
AFTER INSERT OR UPDATE OR DELETE ON ticketing_booking
FOR EACH ROW EXECUTE FUNCTION fn_sync_event_daily_stat();

CREATE OR REPLACE FUNCTION fn_sync_section_stat() RETURNS trigger AS $$
BEGIN
  IF (TG_OP = 'DELETE' OR TG_OP = 'UPDATE') THEN
    IF OLD.status = 'active' THEN
      UPDATE ticketing_section_stat
      SET sold_seats = sold_seats - 1,
          net_revenue_poisha = net_revenue_poisha - OLD.net_price_poisha
      WHERE event_id = OLD.event_id AND section_id = OLD.section_id;
    ELSIF OLD.status = 'cancelled' THEN
      UPDATE ticketing_section_stat
      SET cancelled_seats = cancelled_seats - 1,
          refund_poisha = refund_poisha - OLD.refund_poisha
      WHERE event_id = OLD.event_id AND section_id = OLD.section_id;
    END IF;
  END IF;

  IF (TG_OP = 'INSERT' OR TG_OP = 'UPDATE') THEN
    IF NEW.status = 'active' THEN
      INSERT INTO ticketing_section_stat (event_id, section_id, sold_seats, cancelled_seats, refund_poisha, net_revenue_poisha)
      VALUES (NEW.event_id, NEW.section_id, 1, 0, 0, NEW.net_price_poisha)
      ON CONFLICT (event_id, section_id) DO UPDATE SET
        sold_seats = ticketing_section_stat.sold_seats + 1,
        net_revenue_poisha = ticketing_section_stat.net_revenue_poisha + EXCLUDED.net_revenue_poisha;
    ELSIF NEW.status = 'cancelled' THEN
      INSERT INTO ticketing_section_stat (event_id, section_id, sold_seats, cancelled_seats, refund_poisha, net_revenue_poisha)
      VALUES (NEW.event_id, NEW.section_id, 0, 1, NEW.refund_poisha, 0)
      ON CONFLICT (event_id, section_id) DO UPDATE SET
        cancelled_seats = ticketing_section_stat.cancelled_seats + 1,
        refund_poisha = ticketing_section_stat.refund_poisha + EXCLUDED.refund_poisha;
    END IF;
  END IF;

  RETURN NULL;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_sync_section_stat ON ticketing_booking_seat;
CREATE TRIGGER trg_sync_section_stat
AFTER INSERT OR UPDATE OR DELETE ON ticketing_booking_seat
FOR EACH ROW EXECUTE FUNCTION fn_sync_section_stat();
"""

TRIGGERS_DOWN = """
DROP TRIGGER IF EXISTS trg_sync_section_stat ON ticketing_booking_seat;
DROP FUNCTION IF EXISTS fn_sync_section_stat();
DROP TRIGGER IF EXISTS trg_sync_event_daily_stat ON ticketing_booking;
DROP FUNCTION IF EXISTS fn_sync_event_daily_stat();
DROP INDEX IF EXISTS idx_bseat_occ_covering;
DROP INDEX IF EXISTS idx_bkg_paid_covering;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("ticketing", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="EventDailyStat",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("business_day", models.DateField()),
                ("booking_count", models.BigIntegerField(default=0)),
                ("revenue_poisha", models.BigIntegerField(default=0)),
                ("refund_poisha", models.BigIntegerField(default=0)),
                (
                    "event",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="daily_stats",
                        to="ticketing.event",
                    ),
                ),
            ],
            options={"db_table": "ticketing_event_daily_stat"},
        ),
        migrations.AddConstraint(
            model_name="eventdailystat",
            constraint=models.UniqueConstraint(fields=("event", "business_day"), name="uniq_event_daily_stat_day"),
        ),
        migrations.CreateModel(
            name="SectionStat",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("sold_seats", models.BigIntegerField(default=0)),
                ("cancelled_seats", models.BigIntegerField(default=0)),
                ("refund_poisha", models.BigIntegerField(default=0)),
                ("net_revenue_poisha", models.BigIntegerField(default=0)),
                (
                    "event",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="section_stats",
                        to="ticketing.event",
                    ),
                ),
                (
                    "section",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="stats",
                        to="ticketing.section",
                    ),
                ),
            ],
            options={"db_table": "ticketing_section_stat"},
        ),
        migrations.AddConstraint(
            model_name="sectionstat",
            constraint=models.UniqueConstraint(fields=("event", "section"), name="uniq_section_stat_pair"),
        ),
        migrations.RunSQL(sql=TRIGGERS_UP, reverse_sql=TRIGGERS_DOWN),
    ]
