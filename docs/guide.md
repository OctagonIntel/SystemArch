# Guide

How to do the everyday things. Two rules cover most of it:

- **Temporary access** goes through the dashboard.
- **Everything else** is an edit to `policy/`, in a pull request.

Nobody runs a `GRANT` by hand. If they do, it's in the access log, and the drift check and the tests catch it.

| I want to | Go to |
|---|---|
| Get into a group for a while | [Ask for access](#ask-for-access) |
| Handle an emergency | [Emergencies](#emergencies) |
| Add or remove a person | [People](#people) |
| Change what a group can do | [Groups](#groups) |
| Add a column with personal data | [New columns](#new-columns) |
| Check who can read what | [Access review](#access-review) |
| See the state of the database | [Database status](#database-status) |
| Find out who changed access | [Logs](#logs) |
| Get a change into the warehouse | [Deploys](#deploys) |

## Ask for access

1. Run `just dashboard` and sign in with your own login.
2. Pick a group, give a reason and a number of days.
3. One of that group's approvers says yes or no.
4. Access ends by itself within an hour of its end date, or earlier if you end it.

`access.yaml` sets who approves each group and for how long at most. The database checks every rule, so they hold from any SQL client too:

- Only that group's approvers decide, and never on their own request.
- A rejection needs a reason.
- The auditor can't ask for anything.

Why it works this way: [ADR-009](decisions/0009-who-approves-access.md)

## Emergencies

Ask for `break_glass` in the dashboard. Two different people have to approve it, it lasts a day at most, and everything you run is logged under your own name. End it when the incident is over.

Why it works this way: [ADR-011](decisions/0011-break-glass.md)

## People

**Someone joins.** Add them to `policy/people.yaml` with the groups their job always needs:

```yaml
  - id: ana.silva
    name: Ana Silva
    department: Sales
    groups: [sales_eu]
```

1. Run `just plan` to see the SQL, then open a pull request.
2. After the merge, approve the deploy. That creates the login, `ana_silva`.
3. Run `just rotate-creds ana_silva` to give it a password in `.env`.

**Someone leaves.** Delete their entry. The next deploy takes away their login and groups but keeps the role, so the audit trail still has a name.

## Groups

Edit the group under `roles:` in `policy/access.yaml`:

```yaml
  support:
    regions: all
    tables:
      marts_restricted.fct_tickets: {privileges: [SELECT], clearance: internal}
    request: {approvers: [hannah.berg], max_days: 90}
```

- `regions` is needed when the group reads a table filtered by region. Use a list, or `all`.
- `clearance` is needed for `marts_restricted`. The group sees only columns at or below that level.
- `request` sets who approves it and the longest it can last.

## New columns

Give every column of a `marts_restricted` table a level under `classification:`. `just test` fails until it has one. After that dbt hashes it in `marts`, and only groups with enough clearance see the real value.

## Access review

1. Run `just report` and open the page in `report/out/`.
2. Check that each person still needs what they have. Red cells differ from the policy.
3. Look through what changed since the last review.
4. Sign it off by adding a line to `report/reviews.yaml` in a pull request. The next report starts from that date.

| Command | What it does |
|---|---|
| `just report --since 2026-12-01` | starts the changes from another date |
| `just report --policy-only` | shows what a policy change would give, without a database |

## Database status

One table with the live state of the warehouse. Open it either way:

- **In Supabase:** SQL Editor, then the saved query "Database status". On a new project, run `select * from audit.db_status;` and save it.
- **On your machine:** `just db-status`.

| Status | Meaning |
|---|---|
| `OK` | as it should be |
| `LOOK` | someone should check it |
| `INFO` | just a fact, nothing to judge |

`LOOK` on "Changed by hand" isn't always bad. The logging test makes two changes by hand every time it runs, and the [logs](#logs) show who did what.

It shows counts and dates, never business data. Only the auditor and the Supabase admin can read it.

## Logs

**Access changes** are in `audit.access_changes`: who, when, the exact statement, and where it came from (`just apply-policy`, dbt, or by hand). Only the auditor can read it, and nobody can edit it.

```sql
-- as the auditor: access changed by hand
select at, db_user, command, statement from audit.access_changes where origin = 'direct' order by at desc;
```

If something was changed by hand, `just apply-policy` puts it back. If the change was wanted, put it in the policy first.

**Queries** are logged by pgaudit under each person's own login. On Supabase they're in the Logs Explorer.

Why it works this way: [ADR-010](decisions/0010-logging.md)

## Deploys

After a merge, once the tests pass on `main`, GitHub waits for approval. Then it applies the policy to Supabase and runs the drift check. It never sets passwords.

Set this up once, under Settings → Environments:

1. An environment called `warehouse`, with yourself as a required reviewer.
2. "Allow administrators to bypass configured protection rules" turned off.
3. Deployment branches limited to `main`.
4. An environment secret called `ADMIN_DATABASE_URL`, with the same value as in `.env`.

`just apply-policy` still works from your machine, for emergencies and for trying things out.

Why it works this way: [ADR-017](decisions/0017-deploying-the-policy.md)
