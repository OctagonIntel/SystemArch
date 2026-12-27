"""The hourly timer that ends temporary access (ADR-009). Everything here is rolled back."""
import pytest

from common.db import admin_connect
from drift.check import check_timer
from generator.render import TEMPLATES, render


def test_drift_notices_a_stopped_timer_and_the_policy_restarts_it(policy):
    with admin_connect() as conn:
        try:
            if conn.execute("select current_setting('cron.database_name', true)").fetchone()[0] is None:
                pytest.skip("pg_cron isn't loaded here")
            assert check_timer(conn, policy) == []
            conn.execute("select cron.alter_job(jobid, active := false) from cron.job where jobname = 'end-expired-access'")
            assert [f.problem for f in check_timer(conn, policy)] == ["is switched off"]
            conn.execute("select cron.unschedule('end-expired-access')")
            assert [f.problem for f in check_timer(conn, policy)] == ["missing"]
            conn.execute(render(policy)[TEMPLATES.index("timer.sql.j2")])
            assert check_timer(conn, policy) == []
        finally:
            conn.rollback()
