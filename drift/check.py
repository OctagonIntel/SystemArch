"""Compares the live database with the policy and lists every difference.

    python -m drift.check           exit 1 if anything drifted
    python -m drift.check --json    machine-readable, for the report

Scope (ADR-015): our schemas and every role the policy manages. Any grant in our
schemas to a role the policy doesn't know is drift too.
"""
import argparse
import json
import re
import sys
from collections import defaultdict
from dataclasses import asdict, dataclass

from common.db import admin_connect, as_role
from generator.expected import role_access, with_requests
from generator.policy import Policy, load_policy
from generator.render import _rules, timer

RELKINDS = ("r", "p", "v", "m")
WRITE_ATTRS = ("rolsuper", "rolcreaterole", "rolcreatedb", "rolbypassrls", "rolreplication")
PRIV_NAMES = {"r": "SELECT", "a": "INSERT", "w": "UPDATE", "d": "DELETE", "D": "TRUNCATE", "x": "REFERENCES", "t": "TRIGGER"}


@dataclass(frozen=True)
class Finding:
    area: str
    object: str
    problem: str

    def __str__(self):
        return f"{self.area:<11} {self.object:<45} {self.problem}"


def _diff(area, obj, expected: set, actual: set, what: str) -> list[Finding]:
    out = [Finding(area, obj, f"extra {what}: {x}") for x in sorted(actual - expected)]
    out += [Finding(area, obj, f"missing {what}: {x}") for x in sorted(expected - actual)]
    return out


def check_roles(conn, policy: Policy, admin: str) -> list[Finding]:
    found = []
    rows = {r[0]: r for r in conn.execute(
        f"select rolname, rolcanlogin, {', '.join(WRITE_ATTRS)}, "
        "shobj_description(oid, 'pg_authid') from pg_roles").fetchall()}

    expected_login = {policy.owner: False}
    expected_login.update({r.name: r.login for r in policy.roles.values()})
    expected_login.update({p.login: True for p in policy.people})

    for name, login in expected_login.items():
        row = rows.get(name)
        if row is None:
            found.append(Finding("role", name, "doesn't exist"))
            continue
        if row[1] != login:
            found.append(Finding("role", name, f"login is {row[1]}, policy says {login}"))
        for attr, value in zip(WRITE_ATTRS, row[2:7]):
            if value:
                found.append(Finding("role", name, f"has {attr.removeprefix('rol').upper()}"))

    people = {p.login for p in policy.people}
    for name, row in rows.items():
        comment = row[7] or ""
        if comment.startswith("person: ") and name not in people:
            found.append(Finding("role", name, "is a person who isn't in people.yaml"))
        if comment.startswith("left: ") and row[1]:
            found.append(Finding("role", name, "left but can still log in"))

    # Memberships. The admin is a member of roles it created or acts as, that's expected.
    # The owner holds ADMIN on every people group so it can grant them (ADR-009).
    managed = set(expected_login)
    expected = {(g, p.login) for p in policy.people for g in p.groups}
    expected |= {(r.name, policy.owner) for r in policy.roles.values() if r.type == "human"}
    actual = {
        (role, member) for role, member in conn.execute(
            "select roleid::regrole::text, member::regrole::text from pg_auth_members").fetchall()
        if (role in managed or member in managed) and member != admin
    }
    found += _diff("membership", "group -> member", expected, actual, "membership")
    return found


def _acls(conn, query: str, params) -> dict[object, set[tuple[str, str]]]:
    """Grants per object, all from one query. One query per object takes a minute against Supabase."""
    out = defaultdict(set)
    for obj, grantee, priv in conn.execute(query, params).fetchall():
        out[obj].add((grantee, priv))
    return out


def check_schemas(conn, policy: Policy) -> list[Finding]:
    found = []
    names = list(policy.schemas)
    owners = dict(conn.execute(
        "select nspname, pg_get_userbyid(nspowner) from pg_namespace where nspname = any(%s)", (names,)).fetchall())
    grants = _acls(conn, """
        select n.nspname, case a.grantee when 0 then 'PUBLIC' else pg_get_userbyid(a.grantee) end, a.privilege_type
        from pg_namespace n, aclexplode(coalesce(n.nspacl, acldefault('n', n.nspowner))) a
        where n.nspname = any(%s) and a.grantee <> n.nspowner""", (names,))
    for schema in names:
        if schema not in owners:
            found.append(Finding("schema", schema, "doesn't exist"))
            continue
        if owners[schema] != policy.owner:
            found.append(Finding("schema", schema, f"owned by {owners[schema]}, should be {policy.owner}"))
        expected = {(r.name, p) for r in policy.roles.values() for p in r.schema_grants.get(schema, ())}
        found += _diff("schema", schema, expected, grants[schema], "grant")
    return found


def check_relations(conn, policy: Policy) -> list[Finding]:
    found = []
    rels = conn.execute("""
        select c.oid, n.nspname, c.relname, pg_get_userbyid(c.relowner), c.relrowsecurity
        from pg_class c join pg_namespace n on n.oid = c.relnamespace
        where n.nspname = any(%s) and c.relkind = any(%s)
        order by 2, 3""", (list(policy.schemas), list(RELKINDS))).fetchall()
    oids = [r[0] for r in rels]
    all_columns, all_policies = defaultdict(list), defaultdict(list)
    for oid, column in conn.execute("""
            select attrelid, attname from pg_attribute
            where attrelid = any(%s) and attnum > 0 and not attisdropped order by attrelid, attnum""", (oids,)).fetchall():
        all_columns[oid].append(column)
    for oid, *rls_policy in conn.execute("""
            select polrelid, polname, array(select rolname from pg_roles where oid = any(polroles) order by 1),
                   polcmd, polpermissive, pg_get_expr(polqual, polrelid)
            from pg_policy where polrelid = any(%s)""", (oids,)).fetchall():
        all_policies[oid].append(rls_policy)
    table_grants = _acls(conn, """
        select c.oid, case a.grantee when 0 then 'PUBLIC' else pg_get_userbyid(a.grantee) end, a.privilege_type
        from pg_class c, aclexplode(coalesce(c.relacl, acldefault('r', c.relowner))) a
        where c.oid = any(%s) and a.grantee <> c.relowner""", (oids,))
    column_grants = _acls(conn, """
        select att.attrelid, case a.grantee when 0 then 'PUBLIC' else pg_get_userbyid(a.grantee) end,
               att.attname || ' ' || a.privilege_type
        from pg_attribute att, aclexplode(att.attacl) a
        where att.attrelid = any(%s) and att.attnum > 0 and att.attacl is not null""", (oids,))

    for oid, schema, table, owner, rls in rels:
        obj = f"{schema}.{table}"
        creators = {r.name for r in policy.roles.values() if "CREATE" in r.schema_grants.get(schema, ())}
        if owner != policy.owner and owner not in creators:
            found.append(Finding("owner", obj, f"owned by {owner}, who can't create in {schema}"))

        columns = all_columns[oid]

        expected_table, expected_cols, expected_policies = set(), set(), {}
        for role in policy.roles:
            if role == owner:
                continue
            access = role_access(policy, role, schema, table, columns)
            if access is None:
                continue
            if access.columns is None:
                expected_table |= {(role, p) for p in access.privileges}
            else:
                expected_cols |= {(role, f"{c} SELECT") for c in access.columns}
            if access.regions is not None:
                expected_policies[f"{role}_rows"] = (role, access.regions)

        found += _diff("grant", obj, expected_table, table_grants[oid], "table grant")
        found += _diff("grant", obj, expected_cols, column_grants[oid], "column grant")

        filtered = obj in policy.row_filters
        if rls != filtered:
            found.append(Finding("rls", obj, f"row level security is {'on' if rls else 'off'}, policy says {'on' if filtered else 'off'}"))
        actual_policies = {}
        for name, roles, cmd, permissive, qual in all_policies[oid]:
            if cmd != "r" or not permissive or len(roles) != 1:
                found.append(Finding("rls", obj, f"policy {name} isn't a single-role permissive SELECT policy"))
                continue
            actual_policies[name] = (roles[0], policy_regions(qual))
        for name in actual_policies.keys() | expected_policies.keys():
            exp, act = expected_policies.get(name), actual_policies.get(name)
            if exp != act:
                found.append(Finding("rls", obj, f"policy {name}: expected {_fmt(exp)}, found {_fmt(act)}"))
    return found


def policy_regions(qual: str | None) -> set[str]:
    """Regions an RLS policy written by apply_access lets through. {"*"} for all, empty for none.
    apply_access writes `true`, `false` or `region = ANY ('{EU,US}'::text[])`."""
    if qual == "true":
        return {"*"}
    match = re.search(r"'\{(.*)\}'", qual or "")
    return {r.strip('"') for r in match[1].split(",") if r} if match else set()


def _fmt(p):
    return "nothing" if p is None else f"{p[0]} sees {', '.join(sorted(p[1])) or 'no rows'}"


def check_functions(conn, policy: Policy) -> list[Finding]:
    found = []
    functions = conn.execute("""
        select p.oid, n.nspname, p.proname from pg_proc p join pg_namespace n on n.oid = p.pronamespace
        where n.nspname = any(%s)""", (list(policy.schemas),)).fetchall()
    grants = _acls(conn, """
        select p.oid, case a.grantee when 0 then 'PUBLIC' else pg_get_userbyid(a.grantee) end, a.privilege_type
        from pg_proc p, aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a
        where p.oid = any(%s) and a.grantee <> p.proowner""", ([f[0] for f in functions],))
    for oid, schema, name in functions:
        expected = {(r.name, p) for r in policy.roles.values() for p in r.function_grants.get(f"{schema}.{name}", ())}
        found += _diff("function", f"{schema}.{name}", expected, grants[oid], "grant")
    return found


def check_default_privileges(conn, policy: Policy) -> list[Finding]:
    managed = [policy.owner, *policy.roles, *(p.login for p in policy.people)]
    rows = conn.execute("""
        select pg_get_userbyid(d.defaclrole), coalesce(n.nspname, 'all schemas'), d.defaclobjtype
        from pg_default_acl d left join pg_namespace n on n.oid = d.defaclnamespace
        where n.nspname = any(%s) or pg_get_userbyid(d.defaclrole) = any(%s)""",
        (list(policy.schemas), managed)).fetchall()
    return [Finding("default", f"{role} in {schema}", f"default privileges on new {kind} objects") for role, schema, kind in rows]


def check_rules(conn, policy: Policy) -> list[Finding]:
    """The governance tables must hold exactly what the policy renders to."""
    rules = _rules(policy)
    with as_role(conn, policy.owner):
        actual = {tuple(r) for r in conn.execute(
            "select role_name, schema_name, table_name, array_to_string(privileges, ','), clearance_rank, "
            "array_to_string(regions, ',') from governance.table_access").fetchall()}
        actual_cls = {tuple(r) for r in conn.execute(
            "select table_name, column_name, level from governance.column_classification").fetchall()}
        actual_rf = {tuple(r) for r in conn.execute(
            "select schema_name, table_name, column_name from governance.row_filters").fetchall()}
        actual_people = {tuple(r) for r in conn.execute(
            "select login, name, department, array_to_string(groups, ',') from governance.people").fetchall()}
        actual_req = {tuple(r) for r in conn.execute(
            "select group_name, purpose, max_days, array_to_string(approvers, ','), approvals, "
            "array_to_string(blocked_groups, ',') from governance.request_rules").fetchall()}
    expected = {(a["role"], a["schema"], a["table"], ",".join(a["privileges"]), a["clearance_rank"],
                 ",".join(a["regions"]) if a["regions"] else None) for a in rules["table_access"]}
    expected_cls = {(c["table"], c["column"], c["level"]) for c in rules["classification"]}
    expected_rf = {(f["schema"], f["table"], f["column"]) for f in rules["row_filters"]}
    expected_people = {(p.login, p.name, p.department, ",".join(p.groups)) for p in policy.people}
    expected_req = {(r["group"], r["purpose"], r["max_days"], ",".join(r["approvers"]), r["approvals"],
                     ",".join(r["blocked"])) for r in rules["request_rules"]}
    return (_diff("rules", "governance.table_access", expected, actual, "row")
            + _diff("rules", "governance.column_classification", expected_cls, actual_cls, "row")
            + _diff("rules", "governance.people", expected_people, actual_people, "row")
            + _diff("rules", "governance.request_rules", expected_req, actual_req, "row")
            + _diff("rules", "governance.row_filters", expected_rf, actual_rf, "row"))


EVENT_TRIGGERS = {"audit_access_changes": "ddl_command_end", "audit_access_drops": "sql_drop"}
APPEND_ONLY = ("audit.policy_runs", "audit.access_changes")


def check_logging(conn, policy: Policy) -> list[Finding]:
    """ADR-010. The access log is fed, can't be changed, and pgaudit logs what the policy says."""
    found = []
    actual = {name: (event, enabled, fn) for name, event, enabled, fn in conn.execute(
        "select evtname, evtevent, evtenabled, evtfoid::regproc::text from pg_event_trigger").fetchall()}
    for name, event in EVENT_TRIGGERS.items():
        if actual.get(name) != (event, "O", "audit.log_access_change"):
            found.append(Finding("logging", f"event trigger {name}",
                                 "missing" if name not in actual else f"is {actual[name]}, should be on for {event}"))

    for table in APPEND_ONLY:
        if conn.execute("select to_regclass(%s)", (table,)).fetchone()[0] is None:
            found.append(Finding("logging", table, "doesn't exist"))
            continue
        on = {r[0] for r in conn.execute(
            "select tgname from pg_trigger where tgrelid = %s::regclass and tgenabled = 'O' "
            "and tgfoid = 'audit.refuse_change'::regproc", (table,)).fetchall()}
        missing = {"append_only", "append_only_truncate"} - on
        if missing:
            found.append(Finding("logging", table, f"isn't append-only, {', '.join(sorted(missing))} is off or missing"))

    if conn.execute("select current_setting('pgaudit.log', true)").fetchone()[0] is None:
        return found  # pgaudit isn't loaded here (CI), nothing to compare
    settings = {role: value for role, value in conn.execute("""
        select r.rolname, split_part(c, '=', 2) from pg_db_role_setting s
        join pg_roles r on r.oid = s.setrole, unnest(s.setconfig) c
        where s.setdatabase = 0 and c like 'pgaudit.log=%'""").fetchall()}
    for login in policy.login_roles:
        expected = policy.audit_classes(login)
        if settings.get(login) != expected:
            found.append(Finding("logging", login, f"pgaudit.log is {settings.get(login, 'not set')}, policy says {expected}"))
    return found


def check_timer(conn, policy: Policy) -> list[Finding]:
    """ADR-009. The hourly job that ends temporary access is there, unchanged and on."""
    if conn.execute("select current_setting('cron.database_name', true) is distinct from current_database()").fetchone()[0]:
        return []  # pg_cron isn't loaded here (CI)
    want = timer(policy)
    job = None
    if conn.execute("select to_regclass('cron.job')").fetchone()[0]:
        job = conn.execute("select schedule, command, active from cron.job where jobname = %s", (want["name"],)).fetchone()
    if job is None:
        problem = "missing"
    elif job[:2] != (want["schedule"], want["command"]):
        problem = f"runs {job[1]!r} at {job[0]!r}, should be {want['command']!r} at {want['schedule']!r}"
    elif not job[2]:
        problem = "is switched off"
    else:
        return []
    return [Finding("timer", want["name"], problem)]


def find_drift(conn, policy: Policy) -> list[Finding]:
    admin = conn.execute("select current_user").fetchone()[0]
    listed = policy
    policy = with_requests(policy, conn)
    return (check_roles(conn, policy, admin) + check_schemas(conn, policy) + check_relations(conn, policy)
            + check_functions(conn, policy) + check_default_privileges(conn, policy) + check_rules(conn, listed)
            + check_logging(conn, policy) + check_timer(conn, policy))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    policy = load_policy()
    with admin_connect(autocommit=True) as conn:
        findings = find_drift(conn, policy)

    if args.json:
        print(json.dumps([asdict(f) for f in findings], indent=1))
    elif findings:
        print(f"Drift: {len(findings)} difference(s) between the database and the policy\n")
        for f in findings:
            print(f"  {f}")
        print("\n`just apply-policy` puts it back. If the change was wanted, put it in the policy first.")
    else:
        print("No drift. The database matches the policy.")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
