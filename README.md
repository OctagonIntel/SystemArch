# SystemArch: a governed data warehouse

A small Postgres warehouse where access control is the point. Four fake source systems load into one warehouse, and every person and service account gets only the access it needs. That access is enforced in the database itself (grants, column masking, row-level security) and generated from a single policy file. Tests, drift detection and an access review report then prove who can see what.

**Quick access:** [Status](#status) · [Running it](#running-it) · [Using it](#using-it) · [Asking for access](#asking-for-access) · [Access review](#the-access-review) · [Decisions](docs/decisions/README.md) · [Demo script](docs/demo.md)

## Status

`just status` opens the [status board](docs/status.html) in your browser: progress, how to use each part, what's next, and every decision with the reason for it. GitHub only shows the page's code, so open it from a clone.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/status-dark.png">
  <img alt="Status board: 16 decisions merged, 140 tests passing, 11 people, no differences from the policy. A chart shows the most sensitive data each group reads in clear text: analysts public only, support, sales and finance up to confidential, HR, payroll and break-glass up to restricted, the auditor no business data." src="docs/images/status-light.png">
</picture>

## How it works

```mermaid
flowchart LR
  subgraph Sources[Fake source systems]
    HR[HR system]
    CRM[CRM]
    SUP[Support tickets]
    FIN[Finance]
  end

  subgraph WH[Postgres warehouse]
    RAW[(raw)]
    STG[(staging)]
    MART[(marts<br/>personal data hashed)]
    REST[(marts_restricted<br/>clear text, by clearance)]
    AUD[(audit)]
  end

  HR -->|svc_ingest_hr| RAW
  CRM -->|svc_ingest_crm| RAW
  SUP -->|svc_ingest_support| RAW
  FIN -->|svc_ingest_finance| RAW
  RAW -->|svc_transform, dbt| STG --> REST -->|hashed copy| MART
  STG -->|no personal data| MART

  MART --> Analyst & Finance & Sales[Regional sales] & Support & HRrole[HR]
  REST --> Finance & Sales & Support & HRrole & Payroll
  AUD --> Auditor
```

Access is never granted by hand. Two YAML files describe it, the generator turns them into SQL, and three independent checks read the result back from the database. Temporary group membership can also be asked for in the dashboard, and the database grants it once an approver says yes.

```mermaid
flowchart LR
  PEOPLE[policy/people.yaml<br/>who is in which group] --> GEN
  POLICY[policy/access.yaml<br/>what each group may do] --> GEN
  GEN[generator<br/>just apply-policy] -->|roles, grants, rule tables| DB[(warehouse)]
  DBT[dbt build] -->|post-hook re-applies access<br/>after every rebuild| DB
  DASH[dashboard<br/>ask, approve, end] -->|governance functions<br/>check every rule| DB

  DB --> TESTS[access tests<br/>log in as each person]
  DB --> DRIFT[drift check<br/>compares the catalog]
  DB --> REPORT[access review<br/>who can read what]
  POLICY -.->|expected| TESTS
  POLICY -.->|expected| DRIFT
  POLICY -.->|expected| REPORT
```

Everything is enforced inside Postgres, in layers. Each one is driven by a part of the policy:

| Layer | What it limits | Set in `access.yaml` | ADR |
|---|---|---|---|
| Group roles | Who holds which job role. People never hold service roles | `roles`, plus groups in `people.yaml` | [007](docs/decisions/0007-identity-model.md) |
| Grants | Which schemas and tables a role can read or write | `schemas`, `tables` | [004](docs/decisions/0004-enforcement-point.md) |
| Column clearance | Which clear-text columns a role sees in `marts_restricted` | `classification`, `clearance` | [013](docs/decisions/0013-pii-classification.md) |
| Hashing | Personal data in `marts` is a salted hash, so joins work but values don't leak | `classification` | [005](docs/decisions/0005-column-protection.md) |
| Row security | Which regions' rows a role sees | `row_filters`, `regions` | [006](docs/decisions/0006-row-filtering.md) |

## The access review

`just report` writes one HTML page in `report/out/`: every login against every table, showing the most sensitive data each can read unhashed, the regions it sees and whether it can write. Any cell where the database differs from the policy is marked red. Below the matrix it lists who reads each sensitive column, each person's access in full, what changed since the last review (access changed by hand, temporary access, policy runs), and a sign-off block for the reviewer. CI attaches the latest one to every run.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/access-review-dark.png">
  <img alt="Access review: a matrix of people and service accounts against warehouse tables. Analysts read hashed marts in every region, sales see only their own region, only HR and payroll reach restricted columns, and svc_transform owns what dbt builds." src="docs/images/access-review-light.png">
</picture>

## Asking for access

`just dashboard` opens a small site on your machine. You sign in as yourself and ask for a group with a reason and a number of days. One of that group's approvers approves or rejects it (two must approve for `break_glass`), and approved access ends on its own date. Who approves each group, and for how long at most, is set in `access.yaml` ([ADR-009](docs/decisions/0009-who-approves-access.md)).

The dashboard only shows things and passes on clicks. The rules (only that group's approvers decide, never your own request, a reason for every rejection, the auditor never asks for anything) live in database functions that see you as the login you signed in with, so the same rules hold from any SQL client.

| You see your access, and what's temporary | An approver decides |
|---|---|
| ![My access: Lukas holds analyst permanently and support until 10 December, with the tables he can read](docs/images/dashboard-access.png) | ![Approvals: Daniel sees Sofia's request for sales_us, with her reason, and can approve or reject](docs/images/dashboard-approvals.png) |

## Logging

Every grant, revoke and RLS policy change lands in `audit.access_changes`, written by an event trigger. Each row says which login made the change, the statement, and whether it came from `just apply-policy`, from dbt re-applying access, or was made by hand (`direct`). Each policy run is recorded in `audit.policy_runs` with its git commit. Both tables are append-only, and only the auditor reads them.

Queries are logged by pgaudit under each person's own login, at the level `logging:` in `access.yaml` sets. On Supabase they're in the Logs Explorer. CI's Postgres doesn't have pgaudit, so that part is only checked against Supabase ([ADR-010](docs/decisions/0010-logging.md)).

```sql
-- as the auditor: access changed by hand
select at, db_user, command, statement from audit.access_changes where origin = 'direct' order by at desc;
```

## Running it

You need Python 3.11+, [just](https://github.com/casey/just) and Postgres 16 or newer to point at (the role grants use `WITH SET` / `WITH INHERIT`). I use a Supabase free project, see [ADR-001](docs/decisions/0001-where-the-warehouse-runs.md).

```
copy .env.example .env    # fill in the connection details
just setup                # virtualenv and dependencies
just up                   # check the connection
just seed                 # apply policy, generate data, ingest, build marts
just test                 # access tests as each person, SoD, drift
just drift                # what differs between the database and the policy
just report               # access review page in report/out
just dashboard --demo     # ask for and approve access on http://127.0.0.1:5000
just status               # project status board in your browser
just ask grace_liu "select salary_eur from marts_restricted.dim_employee limit 3"   # one query, as that person
```

`just plan` shows the SQL the policy turns into without running it. Run `just` on its own to see every command.

## Using it

Temporary access to a group goes through the dashboard. Everything else is an edit to `policy/`, reviewed in a pull request. Nobody runs a `GRANT` by hand, and if they do, it's in the access log, and `just drift` and the tests catch it.

**Someone needs a group for a while.** They ask in the dashboard, and an approver decides there. No pull request.

**Something is broken and someone needs to see everything.** They ask for `break_glass` in the dashboard. Two different approvers have to say yes, it lasts a day at most, and everything they run is logged under their own name ([ADR-011](docs/decisions/0011-break-glass.md)). They end it once the incident is over.

**Someone joins.** Add them to `policy/people.yaml` with the groups their job always needs. Their login is their id with an underscore (`ana.silva` becomes `ana_silva`).

```yaml
  - id: ana.silva
    name: Ana Silva
    department: Sales
    groups: [sales_eu]
```

Then `just plan` to see the SQL, open a PR, and once it's merged `just apply-policy` creates the login and a password in `.env`.

**Someone leaves.** Delete their entry. The next `just apply-policy` takes away their login and groups but keeps the role, so the audit trail still has a name.

**Change what a group can do, or who approves it.** Edit the group under `roles:` in `policy/access.yaml`. A group that reads a region-filtered table must say which `regions:` (a list, or `all`). A group reading `marts_restricted` gets a `clearance:` level, and sees only columns at or below it.

```yaml
  support:
    regions: all
    tables:
      marts_restricted.fct_tickets: {privileges: [SELECT], clearance: internal}
    request: {approvers: [hannah.berg], max_days: 90}
```

**Add a column with personal data.** Every column of a `marts_restricted` table needs a level under `classification:`, and `just test` fails until it has one. Once it's classified, dbt hashes it in the `marts` copy and only roles with enough clearance see it in `marts_restricted`.

**Review access.** Run `just report`, open the page in `report/out/`, check each person's access is still needed, and look through what changed since the last review. Then sign it off by adding a line to `report/reviews.yaml` in a pull request, and the next report starts from that date. `just report --since 2026-12-01` starts from any other date. `just report --policy-only` shows what a policy change would grant before it's applied, with no database needed.

**Something was changed by hand.** `audit.access_changes` shows who did it and when, `just drift` lists every difference from the policy, and `just apply-policy` puts it back. If the change was wanted, put it in the policy first.

## Layout

`policy/access.yaml` is the single source of truth for access, and `policy/people.yaml` stands in for the identity provider. `generator/` turns them into SQL, and `ddl/governance.sql` holds the functions that re-apply access every time dbt rebuilds a table. `ddl/requests.sql` holds the access request rules, and `ddl/audit.sql` the access log. `ddl/` also holds the raw table definitions, `seed/` the fake data generators, `ingest/` the loader that runs each source as its own account, `dbt/` the staging and mart models, `drift/` the drift check, `report/` the access review and `dashboard/` the request site.

The reasoning behind each choice is in [docs/decisions](docs/decisions/README.md), and what I'd change in a real company is in [docs/at-scale.md](docs/at-scale.md).

## How changes get in

`main` is protected. Every change goes through a pull request, review comments have to be resolved before it can merge, and PRs are squash-merged so history stays one commit per change. Force pushes and deleting `main` are blocked for everyone, me included. Secret scanning with push protection, Dependabot alerts and private vulnerability reporting are on.

## Credits

AI tool used: [Claude Code](https://claude.com/claude-code).
