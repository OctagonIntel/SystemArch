"""The warehouse is separate from production (ADR-002). Data comes in as exports, and nothing
in the warehouse can reach out: no way to connect to another database or the internet, and no
warehouse login can read anything outside the warehouse's own schemas."""
import pytest

from generator.policy import load_policy

# Extensions that open connections out of the database. None may be installed.
OUTBOUND = ["dblink", "postgres_fdw", "wrappers", "http", "pg_net", "mysql_fdw", "oracle_fdw", "file_fdw"]
SYSTEM = ["pg_catalog", "information_schema", "pg_toast"]
LOGINS = load_policy().login_roles


def test_nothing_connects_out(admin):
    installed = {r[0] for r in admin.execute(
        "select extname from pg_extension where extname = any(%s)", (OUTBOUND,)).fetchall()}
    servers = [r[0] for r in admin.execute("select srvname from pg_foreign_server").fetchall()]
    assert not installed, f"Extensions that reach outside the warehouse: {sorted(installed)}"
    assert not servers, f"Foreign servers defined: {servers}"


@pytest.mark.parametrize("login", LOGINS)
def test_logins_stay_inside_the_warehouse(admin, policy, login):
    """Tables outside our schemas that this login can read through a grant of its own or a
    group's. Grants to PUBLIC are the platform's (Supabase's own catalog views), not ours."""
    outside = [r[0] for r in admin.execute("""
        select n.nspname || '.' || c.relname
        from pg_class c join pg_namespace n on n.oid = c.relnamespace
        where c.relkind in ('r', 'p', 'v', 'm', 'f')
          and n.nspname <> all(%s) and n.nspname <> all(%s) and n.nspname not like 'pg\\_temp%%'
          and has_schema_privilege(%s, n.oid, 'USAGE')
          and has_table_privilege(%s, c.oid, 'SELECT')
          and not exists (select 1 from aclexplode(coalesce(c.relacl, acldefault('r', c.relowner))) a
                          where a.grantee = 0 and a.privilege_type = 'SELECT')
        order by 1""", (list(policy.schemas), SYSTEM, login, login)).fetchall()]
    assert not outside, f"{login} can read outside the warehouse: {outside}"
