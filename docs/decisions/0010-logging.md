# ADR-010: Logging

Status: Accepted, 2026-12-02

## Context

The tests, drift check and access review show who *can* see what. They don't show what happened: who read restricted data, or who changed a grant and when. Drift catches a grant made by hand, but only the next time it runs, and once `just apply-policy` puts it back there's no trace it ever happened. An auditor wants both: who changed access, and who used it.

Limits: the warehouse is Supabase, where `postgres` isn't a superuser, and CI is a plain postgres:17 container without pgaudit. Whatever the auditor relies on should be tested in CI too.

## Options

- **pgaudit for everything.** Loaded on Supabase, and its log lines say who ran what. But they go to the server log, which on Supabase is the Logs Explorer, not a table the auditor can query, and CI can't load it.
- **Event triggers writing to the `audit` schema.** Works on both (Supabase allows them through supautils, I checked). Queryable and testable. But they only see DDL: no SELECTs, and not `GRANT group TO person`, which Postgres treats as a global object.
- **Triggers or views on the data tables** to log reads. Postgres has no SELECT triggers, and wrapping every mart in a logging function would put a second enforcement point next to the grants (against ADR-004).
- **`pg_stat_statements`.** Already on Supabase, but it's counts per normalised query, not events, and it resets.
- **A login event trigger** (Postgres 17) to log connections. One bug in it and nobody can log in, including `postgres` on Supabase. Not worth it.

## Decision

Two logs, split by what each is good at:

**Access changes go into the `audit` schema.** Two event triggers (`ddl_command_end`, `sql_drop`) call `audit.log_access_change()`, which writes every GRANT, REVOKE, ALTER DEFAULT PRIVILEGES and RLS policy change in the database to `audit.access_changes`, along with anything done to the log itself. Each row says which login did it, the statement, and where it came from:

- `policy run`: made by `just apply-policy`. Each run first adds a row to `audit.policy_runs` with who ran it, the git commit and a hash of the policy files. The trigger matches it by transaction id, so another session can't borrow it.
- `apply_access`: dbt re-applying the rules after a build (ADR-014), found in the call stack.
- `direct`: everything else. These are the rows that need explaining.

Both tables are append-only: triggers refuse UPDATE, DELETE and TRUNCATE, even for the owner. The auditor can read them, nobody else can, and only the owner's functions write to them.

**Queries go to the server log through pgaudit.** `logging:` in `access.yaml` sets `pgaudit.log` per kind of login: people get `read, write, function, role, ddl, misc_set`, so every query they run is logged under their own name. Service accounts get `write, role, ddl`. Logging every SELECT from dbt would bury everything else, and its reads come from code under review anyway. `apply-policy` sets this on each login where pgaudit is loaded, and skips it in CI. People can't turn it off, since `pgaudit.log` needs a privileged role to change.

Group membership changes that come from requests are already in `governance.access_requests` (ADR-009). The `role` class adds a server log line for each one.

## Reasoning

Access changes are rare and are what an auditor asks about first, so they belong where the auditor can query and filter them, and where CI can prove they're captured. Reads are high volume and only need to be searchable when something comes up, which is what the server log is for. Splitting them means the part that has to be in the database works on any Postgres, and the part that needs pgaudit doesn't hold up CI.

Logging per login, not per table, means a new mart is covered from its first query without anyone remembering to add it.

## Trade-offs

- **Grants don't say which table.** Postgres doesn't pass the object of a GRANT or REVOKE to event triggers. The statement column has it, and drift compares the result anyway.
- **Not logged:** `GRANT group TO person` done by hand, ALTER TABLE (turning RLS off, for example) and ALTER ROLE. Drift catches every one of these, and Supabase's `log_statement = ddl` puts them in the server log.
- **The admin can get round it.** `postgres` can disable the event triggers or insert a fake policy run. Drift flags disabled triggers and missing append-only triggers. Break-glass (ADR-011) gives people a logged route for emergencies, so nobody needs the admin login to read data.
- **Superusers aren't logged.** Supabase runs event triggers only for non-superusers. Its own `supabase_admin` work is outside our policy anyway.
- **Volume.** A policy run writes about 400 rows, since it revokes and re-grants everything, and a dbt build about 50. Fine at this size. At scale I'd keep only direct changes per row, and keep the policy runs as a summary.
- **Query logs aren't in the warehouse.** On Supabase they're in the Logs Explorer and expire with the plan's log retention. Shipping them into `audit` needs the Management API and a token, so it's in [at-scale.md](../at-scale.md) for now.
- **The access tests leave rows behind.** `test_logging.py` grants by hand on purpose, and the log can't be cleaned. The statements make those rows easy to spot.

## How I know it works

`tests/test_logging.py`:

- `svc_transform` granting by hand is logged as `direct`, with the statement.
- dbt re-applying access is logged as `apply_access`.
- A policy run's changes are logged as `policy run` and linked to their run row.
- UPDATE, DELETE and TRUNCATE on the log fail, even as the owner.
- Only the auditor can read the log.
- Drift catches a disabled event trigger or append-only trigger.
- Where pgaudit is loaded: each login has the classes the policy sets, and a person can't switch theirs off.

`just drift` also checks that the event triggers are on and that every login's `pgaudit.log` matches the policy.
