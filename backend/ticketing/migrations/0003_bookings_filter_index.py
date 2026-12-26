"""Fast email-search and status-filtered keyset pagination index for 200k+ bookings."""

from django.db import migrations


SQL_UP = """
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE INDEX IF NOT EXISTS idx_user_email_trgm
  ON ticketing_user USING gin (email gin_trgm_ops);

CREATE INDEX IF NOT EXISTS idx_bkg_evt_status_user_cr
  ON ticketing_booking (event_id, status, user_id, created_at DESC, id DESC);

CREATE INDEX IF NOT EXISTS idx_bkg_evt_user_cr
  ON ticketing_booking (event_id, user_id, created_at DESC, id DESC);
"""

SQL_DOWN = """
DROP INDEX IF EXISTS idx_bkg_evt_user_cr;
DROP INDEX IF EXISTS idx_bkg_evt_status_user_cr;
DROP INDEX IF EXISTS idx_user_email_trgm;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("ticketing", "0002_report_performance"),
    ]

    operations = [
        migrations.RunSQL(sql=SQL_UP, reverse_sql=SQL_DOWN),
    ]
