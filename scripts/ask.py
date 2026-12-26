"""Runs one query as a person or service account, with the password from .env. For demos.

    just ask grace_liu "select salary_eur from marts_restricted.dim_employee limit 3"

It logs in for real, so the database decides what comes back, and what runs is kept.
"""
import sys

import psycopg

from common.db import connect_as

MAX_ROWS = 10


def table(columns: list[str], rows: list[tuple]) -> str:
    cells = [columns] + [["" if v is None else str(v) for v in row] for row in rows]
    widths = [max(len(row[i]) for row in cells) for i in range(len(columns))]
    lines = ["  ".join(v.ljust(w) for v, w in zip(row, widths)).rstrip() for row in cells]
    return "\n".join([lines[0], "  ".join("-" * w for w in widths), *lines[1:]])


def main() -> int:
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    login, query = sys.argv[1:]
    with connect_as(login, autocommit=True) as conn:
        try:
            cur = conn.execute(query)
        except psycopg.errors.InsufficientPrivilege as e:
            print(f"DENIED for {login}: {e.diag.message_primary}")
            return 0  # a denial is an answer, not a failure
        except psycopg.Error as e:
            print(f"Error: {e.diag.message_primary or e}")
            return 1
        if cur.description is None:
            print(f"{cur.statusmessage}, as {login}")
            return 0
        rows = cur.fetchmany(MAX_ROWS)
        print(f"As {login}:\n{table([c.name for c in cur.description], rows)}")
        if cur.rowcount > MAX_ROWS:
            print(f"... {cur.rowcount - MAX_ROWS} more")
    return 0


if __name__ == "__main__":
    sys.exit(main())
