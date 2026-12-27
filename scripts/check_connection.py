"""Phase 0 smoke test: can we reach the warehouse, and what can the admin connection do?

Reports the server version, the connected role, and whether that role can create
roles (needed by apply-policy). Never prints the connection string.
"""
import os
import sys

import psycopg

from common.db import TLS, admin_connect, login_name


def refuses_unencrypted() -> bool:
    """Tries to connect without encryption, with a made-up login so nothing real is sent."""
    try:
        psycopg.connect(host=os.environ["DB_HOST"], port=os.environ.get("DB_PORT", "5432"), dbname="postgres",
                        user=login_name("no_such_login"), password="x", sslmode="disable", connect_timeout=10).close()
    except psycopg.OperationalError as e:
        return "ssl" in str(e).lower()
    return False


def main() -> int:
    try:
        with admin_connect() as conn:
            row = conn.execute(
                """
                select current_setting('server_version'),
                       current_user,
                       r.rolcreaterole,
                       r.rolsuper,
                       exists (select 1 from pg_available_extensions where name = 'pgaudit')
                from pg_roles r where r.rolname = current_user
                """
            ).fetchone()
    except psycopg.OperationalError as e:
        print(f"Connection failed: {e}")
        return 1

    version, user, createrole, superuser, pgaudit = row
    print(f"Connected. Postgres {version} as '{user}'")
    print(f"  CREATEROLE: {createrole}   SUPERUSER: {superuser}   pgaudit available: {pgaudit}")
    if not version.startswith("17"):
        print("  WARNING: CI runs Postgres 17 (ADR-001); this server differs.")
    if TLS["sslmode"] != "disable":
        print(f"  Encrypted: yes, server certificate checked ({TLS['sslmode']})")
        if not refuses_unencrypted():
            print("  WARNING: the server also accepts unencrypted connections. Turn on Enforce SSL in Supabase.")
    if not createrole:
        print("  WARNING: this role cannot create roles - apply-policy will fail.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
