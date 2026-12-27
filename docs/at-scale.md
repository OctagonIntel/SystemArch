# What I'd do differently at scale

This runs on a free Supabase project with fake data and eleven people. The access model would carry over to a real company as it is. What changes is what's around it.

## First, before any real data

| | Today | At scale |
|---|---|---|
| **People** | listed in `people.yaml` | synced from Okta or Entra ID, so a leaver loses access when HR marks them as gone ([007](decisions/0007-identity-model.md)) |
| **Dashboard sign-in** | warehouse passwords | the same single sign-on as everything else ([009](decisions/0009-who-approves-access.md)) |
| **Passwords** | in a `.env` on my laptop | short-lived credentials, or a secrets manager that rotates them ([012](decisions/0012-service-accounts.md)) |
| **Admin accounts** | one Supabase admin | one per person, with MFA ([011](decisions/0011-break-glass.md)) |
| **Export files** | unencrypted on disk until loaded | an encrypted bucket per source, readable only by its ingest account ([002](decisions/0002-warehouse-vs-production.md)) |
| **Alerts** | you have to look | a message when break-glass is used or access is changed by hand ([011](decisions/0011-break-glass.md)) |

## Then, so it runs without me

| | Today | At scale |
|---|---|---|
| **Deploys** | I merge and I approve | someone else approves, and the admin login lives in a secrets manager instead of GitHub ([017](decisions/0017-deploying-the-policy.md)) |
| **Loads, builds, drift check** | run by hand | on a schedule |
| **Ending access** | when someone opens the dashboard or applies the policy, so it can run late | every hour with `pg_cron` ([009](decisions/0009-who-approves-access.md)) |
| **Break-glass** | counted in days | counted in hours ([011](decisions/0011-break-glass.md)) |

## Later, as the data grows

| | Today | At scale |
|---|---|---|
| **Old raw data** | every load is kept | split by load date, with old parts dropped after a set time ([003](decisions/0003-layering-model.md)) |
| **Query logs** | in Supabase's Logs Explorer | copied into the warehouse, so the auditor can compare them with the access review ([010](decisions/0010-logging.md)) |
| **Access log** | about 400 rows per policy run | only changes made by hand, plus one summary per run ([010](decisions/0010-logging.md)) |
| **Loading** | plain Python scripts | dlt, see below |

**Why not dlt already?** It wants to create and change its own tables, so the ingest accounts would own tables instead of only inserting into them. At scale I'd let it load into a separate schema per source, and not trust that schema until dbt copies it into raw.

## What I'd keep

- Access enforced in the database.
- One policy file, reviewed in pull requests.
- Checks that read the result back from the database instead of trusting the policy.

None of those depend on the size.
