# SystemArch: a governed data warehouse

A small Postgres warehouse where access control is the point. Four fake source systems load into one warehouse, and every person and service account gets only the access it needs. That access is enforced in the database itself (grants, column masking, row-level security) and generated from a single policy file. Tests, drift detection and an access review report then prove who can see what.

**Quick access:** [Running it](#running-it) · [Guide](docs/guide.md) · [Decisions](docs/decisions/README.md) · [Security](SECURITY.md) · [Demo script](docs/demo.md) · [At scale](docs/at-scale.md)

## Status

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/status-dark.png">
  <img alt="Status board: 17 decisions merged, 148 tests passing, 11 people, no differences from the policy. A chart shows the most sensitive data each group reads in clear text: analysts public only, support, sales and finance up to confidential, HR, payroll and break-glass up to restricted, the auditor no business data." src="docs/images/status-light.png">
</picture>

**The project:** `just status` opens the full [status board](docs/status.html) in your browser. GitHub only shows its code, so open it from a clone.

**The database:** `just db-status` prints the live state: the last policy run, access changed by hand, open requests, protection, loads and size. The same table is in Supabase ([how to read it](docs/guide.md#database-status)).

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

## Asking for access

People ask for a group in a small dashboard, an approver decides, and the access ends by itself. The database checks every rule, so the dashboard can't be tricked into giving more.

| You see your access, and what's temporary | An approver decides |
|---|---|
| ![My access: Lukas holds analyst permanently and support until 10 December, with the tables he can read](docs/images/dashboard-access.png) | ![Approvals: Daniel sees Sofia's request for sales_us, with her reason, and can approve or reject](docs/images/dashboard-approvals.png) |

## The access review

`just report` writes one page showing who can read what, what changed since the last review, and in red anything that differs from the policy.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/access-review-dark.png">
  <img alt="Access review: a matrix of people and service accounts against warehouse tables. Analysts read hashed marts in every region, sales see only their own region, only HR and payroll reach restricted columns, and svc_transform owns what dbt builds." src="docs/images/access-review-light.png">
</picture>

## Running it

You need Python 3.11+, [just](https://github.com/casey/just) and Postgres 16 or newer to point at (the role grants use `WITH SET` / `WITH INHERIT`). I use a Supabase free project, see [ADR-001](docs/decisions/0001-where-the-warehouse-runs.md).

```
copy .env.example .env    # fill in the connection details
just setup                # virtualenv and dependencies
just up                   # check the connection
just seed                 # apply policy, generate data, ingest, build marts
just test                 # access tests as each person, SoD, drift
just drift                # what differs between the database and the policy
just db-status            # the state of the database in one table
just report               # access review page in report/out
just dashboard --demo     # ask for and approve access on http://127.0.0.1:5000
just status               # project status board in your browser
just ask grace_liu "select salary_eur from marts_restricted.dim_employee limit 3"   # one query, as that person
```

`just plan` shows the SQL the policy turns into without running it. Run `just` on its own to see every command.

## The documents, in short

**[Guide](docs/guide.md).** How to do the everyday things. Temporary access goes through the dashboard. People and rules change in `policy/`, through a pull request.

**[Security](SECURITY.md).** Checked against the OWASP Top 10. Connections are encrypted and check that the server is really Supabase, no keys are in the repo or its history, and every login gets only what it needs. The known gaps are listed too.

**[Decisions](docs/decisions/README.md).** Seventeen short records of what I chose and why. The ones that shape everything else:

- Access is enforced in the database, not in an app ([004](docs/decisions/0004-enforcement-point.md)).
- Personal data is hashed, and clear text needs clearance ([005](docs/decisions/0005-column-protection.md)).
- One policy file is turned into SQL ([008](docs/decisions/0008-policy-as-code-format.md)).
- Tests log in as every person to prove it ([015](docs/decisions/0015-proving-access.md)).

**[At scale](docs/at-scale.md).** What I'd change in a real company. First: people come from the identity provider, passwords leave the `.env` file, and someone gets a message when break-glass is used.

**[Demo script](docs/demo.md).** Ten minutes: the same question gets different answers, then a rule gets broken and four checks catch it.

## How changes get in

1. Every change is a pull request. CI builds the whole warehouse on a clean Postgres and tests it.
2. After the merge, a deploy waits for approval, applies the policy to Supabase and checks for drift ([setup](docs/guide.md#deploys)).

Nobody can push to `main` directly, me included.

## Layout

| Folder | What's in it |
|---|---|
| `policy/` | who is in which group, and what each group may do |
| `generator/` | turns the policy into SQL and applies it |
| `ddl/` | raw tables, access functions, request rules and the access log |
| `seed/`, `ingest/`, `dbt/` | fake data, loading it, and building the tables |
| `tests/`, `drift/`, `report/` | the three checks |
| `dashboard/` | the site for asking for access |

## Credits

Built with [Claude Code](https://claude.com/claude-code), which wrote much of the code, tests and documentation. I made the decisions, reviewed the changes and approved every deploy.

## Licence

[MIT](LICENSE). Use it as you like, and keep the copyright notice.
