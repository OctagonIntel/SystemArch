# What I'd do differently at scale

This runs on a free Supabase project with fake data and eleven people. The access model would carry over to a real company as it is. What changes is what's around it.

## First, before any real data

**People come from the identity provider.** `people.yaml` stands in for an export from Okta or Entra ID. I'd sync people and groups from there, so a leaver loses access when HR marks them as gone, not when someone merges a pull request (ADR-007). The dashboard would sit behind the same single sign-on, since it takes warehouse passwords today (ADR-009).

**No passwords in a file.** Every password is in a `.env` on my laptop. They'd go into a secrets manager with automatic rotation, or better, be replaced by short-lived credentials like IAM database auth (ADR-012). The Supabase admin accounts would be separate per person, with MFA (ADR-011).

**Exports go to a locked bucket.** The files sit unencrypted on disk between export and load. I'd use an encrypted bucket that only the source can write to and only its ingest account can read (ADR-002).

**Someone gets a message.** When break-glass is granted, or access is changed by hand, it should go to the incident channel straight away. Today you have to look (ADR-011).

## Then, so it runs without me

**CI applies the policy.** I run `just apply-policy` from my laptop with the admin login. I'd have a pipeline do it after a merge, so nobody needs that login day to day.

**Things run on a schedule.** Loads and dbt builds, the drift check, and ending expired access. That last one only happens when somebody uses the dashboard or applies the policy, so a grant can run past its date. `pg_cron` could do it every hour (ADR-009).

**Break-glass in hours.** It's counted in days because requests are. Most incidents need an hour or two (ADR-011).

## Later, as the data grows

**Ingestion with dlt.** I wrote plain Python ingest scripts because dlt wants to create and alter its own tables, which means the ingest accounts would need CREATE rights and would end up owning tables. That clashes with keeping them insert-only. At scale I'd still use dlt (or similar) for schema evolution and incremental loads, but have it load into a landing schema per source that the source account owns, and treat that schema as untrusted until the transform layer copies it into raw.

**Raw retention.** Raw is append-only and keeps every load. I'd partition it by load date and drop old partitions after a retention period (ADR-003).

**Query logs in the warehouse.** pgaudit writes to the server log, which on Supabase means the Logs Explorer and its retention (ADR-010). I'd ship those lines into the `audit` schema, or a separate log store, on a schedule, parsed into who, when, which tables. Then the auditor could join reads with the access review.

**A smaller access log.** A policy run writes about 400 rows, because it revokes and grants everything again. I'd keep only the direct changes plus one summary per run (ADR-010).

## What I'd keep

Access enforced in the database, one policy file reviewed in pull requests, and checks that read the result back from the database instead of trusting the policy. None of those depend on the size.
