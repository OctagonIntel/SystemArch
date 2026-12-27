# Decision log

Every real decision in this project gets an ADR here, using [the template](0000-template.md).

| # | Decision | Where it landed |
|---|---|---|
| [001](0001-where-the-warehouse-runs.md) | Where the warehouse runs | Supabase for dev, postgres:17 in CI |
| [002](0002-warehouse-vs-production.md) | Warehouse vs production DB | a separate warehouse, loaded one way from exports, with no connections out |
| [003](0003-layering-model.md) | Layering model | raw / staging / marts |
| [004](0004-enforcement-point.md) | Enforcement point | in the database, no app layer |
| [005](0005-column-protection.md) | Column protection | PII hashed in marts, clear text in marts_restricted by clearance |
| [006](0006-row-filtering.md) | Row filtering | RLS, regions set per role |
| [007](0007-identity-model.md) | Identity model | group roles plus a fake IdP export of people |
| [008](0008-policy-as-code-format.md) | Policy as code format | YAML + Python generator |
| [009](0009-who-approves-access.md) | Who approves access | membership by request in the dashboard, rules by pull request |
| [010](0010-logging.md) | Logging | access changes in the `audit` schema via event triggers, queries through pgaudit |
| [011](0011-break-glass.md) | Break-glass | a requestable group, two approvers, one day, own login. The auditor can't request anything |
| [012](0012-service-accounts.md) | Service accounts | one per purpose, passwords in .env, rotate on demand |
| [013](0013-pii-classification.md) | What counts as PII | four levels: public, internal, confidential, restricted |
| [014](0014-marts-ownership.md) | Who owns the tables dbt builds | svc_transform, access re-applied by a dbt post-hook |
| [015](0015-proving-access.md) | How access is proven | hand-written cases + generated sweep, drift check, required CI |
| [016](0016-access-review-report.md) | Access review report | one static HTML page from the live catalog, compared with the policy, plus what changed since the last review |
| [017](0017-deploying-the-policy.md) | Deploying the policy | GitHub Actions after a merge, waits for approval, never touches passwords |

Smaller tooling choices that didn't need an ADR: `just` as the task runner because Windows has no make, and pip with a pinned requirements.txt.
