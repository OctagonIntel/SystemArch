"""Logging (ADR-010). Every change to a grant or RLS policy lands in audit.access_changes, marked
with where it came from, and the log can't be changed. Query logging with pgaudit is checked
where pgaudit is loaded (Supabase), and skipped in CI."""
import psycopg
import pytest
import yaml

from common.db import admin_connect, as_role, connect_as
from drift.check import find_drift
from generator.apply import record_run
from generator.policy import POLICY_FILE, PolicyError, load_policy
from generator.render import TEMPLATES, render

AUDITOR = "noah_clarke"


def last_id(admin, policy) -> int:
    with as_role(admin, policy.owner):
        return admin.execute("select coalesce(max(id), 0) from audit.access_changes").fetchone()[0]


def changes_since(admin, policy, since: int) -> list[tuple]:
    with as_role(admin, policy.owner):
        return admin.execute("""
            select db_user, origin, command, coalesce(statement, '') from audit.access_changes
            where id > %s order by id""", (since,)).fetchall()


def test_a_grant_by_hand_is_logged_as_direct(admin, policy):
    """svc_transform owns the marts, so it could hand out its own grants. That has to show up."""
    since = last_id(admin, policy)
    with connect_as("svc_transform", autocommit=True) as conn:
        conn.execute("grant select on marts_restricted.dim_employee to analyst")
        conn.execute("revoke select on marts_restricted.dim_employee from analyst")
    logged = changes_since(admin, policy, since)
    assert [(u, o, c) for u, o, c, _ in logged] == [
        ("svc_transform", "direct", "GRANT"), ("svc_transform", "direct", "REVOKE")]
    assert "marts_restricted.dim_employee to analyst" in logged[0][3]


def test_dbt_reapplying_access_is_not_direct(admin, policy):
    since = last_id(admin, policy)
    with connect_as("svc_transform", autocommit=True) as conn:
        conn.execute("select governance.apply_access('marts.fct_deals')")
    logged = changes_since(admin, policy, since)
    assert logged, "apply_access revokes and grants, so it should log something"
    assert {(u, o) for u, o, _, _ in logged} == {("svc_transform", "apply_access")}


def test_a_policy_run_is_recorded_with_its_changes(policy):
    """Runs the grants part of apply-policy in a transaction that is rolled back."""
    grants = render(policy)[TEMPLATES.index("grants.sql.j2")]
    with admin_connect() as conn:
        since = last_id(conn, policy)
        run = record_run(conn, policy)
        with as_role(conn, policy.owner):
            conn.execute(grants)
            origins = conn.execute("select origin, run_id, count(*) from audit.access_changes where id > %s "
                                   "group by 1, 2", (since,)).fetchall()
            commit, digest = conn.execute(
                "select git_commit, policy_hash from audit.policy_runs where id = %s", (run,)).fetchone()
        conn.rollback()
    assert [(o, r) for o, r, _ in origins] == [("policy run", run)]
    assert len(digest) == 64
    assert commit is None or len(commit) >= 7


@pytest.mark.parametrize("statement", [
    "delete from audit.access_changes",
    "update audit.access_changes set db_user = 'someone else'",
    "truncate audit.access_changes",
    "delete from audit.policy_runs",
])
def test_the_log_is_append_only_even_for_its_owner(admin, policy, statement):
    with as_role(admin, policy.owner), pytest.raises(psycopg.errors.InsufficientPrivilege, match="append-only"):
        admin.execute(statement)


def test_only_the_auditor_reads_the_log(sessions):
    assert sessions.run(AUDITOR, "select count(*) from audit.access_changes")[0] == "allow"
    assert sessions.run(AUDITOR, "insert into audit.policy_runs (run_by, policy_hash) values ('me', 'x')")[0] == "deny"
    assert sessions.run("sofia_marchetti", "select count(*) from audit.access_changes")[0] == "deny"
    assert sessions.run("svc_transform", "select count(*) from audit.policy_runs")[0] == "deny"


def test_drift_notices_logging_switched_off(policy):
    with admin_connect() as conn:
        conn.execute("alter event trigger audit_access_changes disable")
        with as_role(conn, policy.owner):
            conn.execute("alter table audit.access_changes disable trigger append_only")
        flagged = {f.object for f in find_drift(conn, policy) if f.area == "logging"}
        conn.rollback()
    assert flagged == {"event trigger audit_access_changes", "audit.access_changes"}


@pytest.mark.parametrize("logging, error", [
    ({"people": ["read", "everything"]}, "unknown pgaudit classes"),
    ({"people": "read"}, "must be a list"),
    ({"robots": ["read"]}, "must be people or service"),
])
def test_logging_policy_is_checked(tmp_path, logging, error):
    data = yaml.safe_load(POLICY_FILE.read_text(encoding="utf-8"))
    data["logging"] = logging
    path = tmp_path / "access.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    with pytest.raises(PolicyError, match=error):
        load_policy(path)


# pgaudit, only where it's loaded

@pytest.fixture
def pgaudit(admin):
    if admin.execute("select current_setting('pgaudit.log', true)").fetchone()[0] is None:
        pytest.skip("pgaudit isn't loaded on this server (CI)")


@pytest.mark.usefixtures("pgaudit")
@pytest.mark.parametrize("login", ["sofia_marchetti", "svc_ingest_hr"])
def test_pgaudit_logs_what_the_policy_says(sessions, policy, login):
    assert sessions.run(login, "show pgaudit.log") == ("allow", [(policy.audit_classes(login),)])


@pytest.mark.usefixtures("pgaudit")
def test_people_cant_switch_their_logging_off(sessions):
    outcome, message = sessions.run("sofia_marchetti", "set pgaudit.log = 'none'")
    assert outcome == "deny", message
