"""Prints audit.db_status, the state of the warehouse, signed in as an auditor.

The same table is in Supabase: open the SQL editor and run `select * from audit.db_status`.
"""
from common.db import connect_as
from generator.policy import load_policy
from scripts.ask import table


def main():
    auditor = next(p.login for p in load_policy().people if "auditor" in p.groups)
    with connect_as(auditor, autocommit=True) as conn:
        cur = conn.execute("select * from audit.db_status")
        print(table([c.name for c in cur.description], cur.fetchall()))


if __name__ == "__main__":
    main()
