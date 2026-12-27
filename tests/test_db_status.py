"""audit.db_status: the auditor can read it, others can't, and it notices trouble."""
import psycopg
import pytest

from common.db import admin_connect, as_role, connect_as


def status(conn):
    return {item: (result, state) for item, result, state in
            conn.execute("select item, result, status from audit.db_status").fetchall()}


def test_only_the_auditor_reads_it():
    with connect_as("noah_clarke") as conn:
        lines = status(conn)
    assert lines["Access log"] == ("on", "OK")
    assert lines["Logins with admin powers"] == ("0", "OK")
    assert lines["Schemas Supabase's web API can reach"] == ("0", "OK")
    with connect_as("sofia_marchetti") as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
        status(conn)


def test_it_notices_trouble(policy):
    with admin_connect() as conn:
        try:
            before = int(status(conn)["Changed by hand in the last 30 days"][0].split(",")[0])
            with as_role(conn, policy.owner):
                conn.execute("grant select on audit.policy_runs to support")
            conn.execute("alter event trigger audit_access_drops disable")
            lines = status(conn)
            result, state = lines["Changed by hand in the last 30 days"]
            assert int(result.split(",")[0]) > before and state == "LOOK"
            assert lines["Access log"] == ("not fully on", "LOOK")
        finally:
            conn.rollback()
