"""Connection helpers. Only apply-policy and rotate-creds use the admin connection,
everything else connects as its own role."""
import os
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg import sql
from dotenv import load_dotenv

REPO = Path(__file__).resolve().parent.parent
ENV_FILE = REPO / ".env"
load_dotenv(ENV_FILE)


# Every connection is encrypted and checks that the server really is Supabase, using Supabase's
# public root certificate. CI's throwaway Postgres has no certificate and sets DB_SSLMODE=disable.
TLS = {
    "sslmode": os.environ.get("DB_SSLMODE", "verify-full"),
    "sslrootcert": os.environ.get("DB_SSLROOTCERT", str(REPO / "certs" / "supabase-ca.crt")),
}


def password_var(role: str) -> str:
    return f"{role.upper()}_PASSWORD"


def login_name(role: str) -> str:
    """Supabase's pooler wants role.project_ref as the username. Plain Postgres (CI) doesn't."""
    ref = os.environ.get("SUPABASE_PROJECT_REF")
    return f"{role}.{ref}" if ref else role


def admin_connect(**kwargs) -> psycopg.Connection:
    url = os.environ.get("ADMIN_DATABASE_URL")
    if not url or "<" in url:
        raise SystemExit("ADMIN_DATABASE_URL isn't set. Copy .env.example to .env and fill it in.")
    return psycopg.connect(url, connect_timeout=10, **TLS, **kwargs)


def connect_as(role: str, password: str | None = None, **kwargs) -> psycopg.Connection:
    """Connects as `role`, with its password from .env unless one is given (the dashboard's sign-in)."""
    password = password or os.environ.get(password_var(role))
    if not password:
        raise SystemExit(f"{password_var(role)} isn't set. Run `just apply-policy` or `just rotate-creds`.")
    conn = psycopg.connect(
        host=os.environ["DB_HOST"],
        port=os.environ.get("DB_PORT", "5432"),
        dbname=os.environ.get("DB_NAME", "postgres"),
        user=login_name(role),
        password=password,
        connect_timeout=10,
        **TLS,
        **kwargs,
    )
    actual = conn.execute("select current_user").fetchone()[0]
    if actual != role:
        conn.close()
        raise RuntimeError(f"Expected to be connected as {role} but the database says {actual}")
    return conn


@contextmanager
def as_role(conn: psycopg.Connection, role: str):
    """Runs the block as `role` on an admin connection, then switches back."""
    conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(role)))
    try:
        yield conn
    finally:
        conn.execute("RESET ROLE")
