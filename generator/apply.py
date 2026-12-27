"""Applies policy/*.yaml to the warehouse. `--plan` prints the SQL instead,
`--expire` only ends access requests that are past their date (ADR-009).
`--no-passwords` leaves every password alone, for deploys from GitHub (ADR-017).

One transaction: roles and people (admin), the DDL (owner), event triggers, pgaudit
settings and the hourly timer (admin), then as the owner grants, governance rules and group memberships, then
apply_access on existing dbt tables (builder). Idempotent. Each run is recorded in
audit.policy_runs, so the access log can tell its changes from ones made by hand (ADR-010).
"""
import argparse
import getpass
import hashlib
import os
import subprocess
import sys

from common.db import REPO, admin_connect, as_role
from generator.policy import PEOPLE_FILE, POLICY_FILE, Policy, PolicyError, load_policy
from generator.render import render

DDL_DIR = REPO / "ddl"


def ddl_files():
    return sorted(DDL_DIR.glob("*.sql"))


def missing_tables(conn, policy: Policy) -> list[str]:
    wanted = {
        f"{g.schema}.{g.table}"
        for r in policy.roles.values() for g in r.table_grants
        if g.table and not policy.schemas[g.schema].built_by
    }
    return sorted(t for t in wanted if conn.execute("select to_regclass(%s)", (t,)).fetchone()[0] is None)


def built_tables(conn, policy: Policy) -> list[tuple[str, str, str]]:
    """(schema, table, builder) for every table dbt has already built."""
    out = []
    for schema in policy.schemas.values():
        if not schema.built_by:
            continue
        rows = conn.execute(
            "select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace "
            "where n.nspname = %s and c.relkind in ('r', 'p') order by 1", (schema.name,)).fetchall()
        out += [(schema.name, r[0], schema.built_by) for r in rows]
    return out


def _git_commit() -> str | None:
    try:
        commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO, capture_output=True,
                                text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--", "policy"], cwd=REPO, capture_output=True,
                               text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    return commit + ("+dirty" if dirty else "")


def _run_by() -> str:
    """The OS user, or on GitHub the account whose merge started the deploy."""
    if os.environ.get("GITHUB_ACTIONS"):
        return f"{os.environ['GITHUB_ACTOR']} (GitHub)"
    return getpass.getuser()


def record_run(conn, policy: Policy) -> int | None:
    """Adds this run to audit.policy_runs, in the same transaction as the changes, so the event
    triggers log them as 'policy run'. None if audit.sql hasn't created the table yet."""
    if conn.execute("select to_regclass('audit.policy_runs')").fetchone()[0] is None:
        return None
    digest = hashlib.sha256(POLICY_FILE.read_bytes() + PEOPLE_FILE.read_bytes()).hexdigest()
    with as_role(conn, policy.owner):
        return conn.execute(
            "insert into audit.policy_runs (run_by, git_commit, policy_hash) values (%s, %s, %s) returning id",
            (_run_by(), _git_commit(), digest)).fetchone()[0]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", action="store_true", help="print the SQL instead of running it")
    parser.add_argument("--expire", action="store_true", help="only end access requests past their date")
    parser.add_argument("--no-passwords", action="store_true", help="don't set a password for logins without one in .env")
    args = parser.parse_args()

    try:
        policy = load_policy()
    except PolicyError as e:
        print(f"Policy is invalid: {e}")
        return 1

    if args.expire:
        with admin_connect() as conn, as_role(conn, policy.owner):
            ended = conn.execute("select governance.expire_access()").fetchone()[0]
        print(f"{ended} grant(s) ended")
        return 0

    roles, logging, timer, *owner_parts = render(policy)

    if args.plan:
        print(roles)
        print(f"SET ROLE {policy.owner};")
        for f in ddl_files():
            print(f"-- {f.relative_to(REPO)}\n{f.read_text(encoding='utf-8')}")
        print("RESET ROLE;")
        print(logging)
        print(timer)
        print(f"SET ROLE {policy.owner};")
        for part in owner_parts:
            print(part)
        print("RESET ROLE;")
        print("-- then, as each builder: SELECT governance.apply_access(t) for every table dbt has built")
        return 0

    with admin_connect() as conn:  # commits on success, rolls back on any error
        run = record_run(conn, policy)
        existing = {r[0] for r in conn.execute(
            "select rolname from pg_roles where rolname = any(%s)", (policy.login_roles,)).fetchall()}
        conn.execute(roles)
        with as_role(conn, policy.owner):
            for f in ddl_files():
                conn.execute(f.read_text(encoding="utf-8"))
        if run is None:  # the first run, before the log existed
            run = record_run(conn, policy)
        conn.execute(logging)
        conn.execute(timer)
        with as_role(conn, policy.owner):
            missing = missing_tables(conn, policy)
            if missing:
                raise SystemExit(f"Policy grants on tables that don't exist: {', '.join(missing)}")
            for part in owner_parts:
                conn.execute(part)

        tables = built_tables(conn, policy)
        for schema, table, builder in tables:
            with as_role(conn, builder):
                conn.execute("select governance.apply_access(%s::regclass)", (f'"{schema}"."{table}"',))

    print(f"Applied policy as run {run}: {len(policy.roles)} roles, {len(policy.people)} people, "
          f"{len(policy.schemas)} schemas, owner {policy.owner}")
    print(f"Re-applied access on {len(tables)} dbt-built tables" if tables else
          "No dbt-built tables yet, dbt applies access as it builds them")

    if args.no_passwords:
        new = [login for login in policy.login_roles if login not in existing]
        if new:
            print(f"New logins, without a password until you run `just rotate-creds {' '.join(new)}`")
        return 0

    # New login roles need a password before anything can connect as them (ADR-012).
    from scripts.rotate_creds import rotate
    rotate(missing_only=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
