# ADR-002: Warehouse vs production database

Status: Accepted, 2026-12-25

## Context

The data comes from four systems: HR, CRM, support and finance. People need to report across all of them, and some of it is salaries and national IDs. I had to decide whether reports run against those systems directly or against a separate copy, and how the data gets into that copy.

## Options

Query production directly, or a read replica of it. Leave the data where it is and have one database reach into the others with `postgres_fdw` or `dblink`. Or build a separate warehouse and load it from files each system exports.

## Decision

A separate warehouse, loaded one way from exports. It has its own Supabase project.

Each source writes CSV files to `data/exports/<source>/`, and that source's ingest account loads them into `raw`. The account can only INSERT into its own tables (ADR-012). The warehouse never connects to a source and holds no passwords for one. None of the extensions that open connections out of Postgres are installed, and there are no foreign servers.

The sources are fake here, so `just generate` writes the files.

## Reasoning

This project is about controlling who can read what. If people query production directly, I'd have four sets of permissions to manage and the policy file would cover none of them. Heavy reports would also slow down systems people are working in. A replica fixes the load but not the permissions.

Reaching into the sources from one database gives a single place to query, but that database then needs a login to every source. One bad grant in the warehouse could expose production data.

With exports, the only thing that crosses over is a file. Once it's loaded, everything falls under one policy, and a problem in the warehouse can't reach back into HR or the CRM.

## Trade-offs

The data is only as fresh as the last load, and I run loads by hand. A real setup would run them on a schedule. Anyone who needs live numbers still has to look in the source system.

There's also a second copy of the salaries and IDs to protect, and the export files sit unencrypted on my laptop until I delete them. That's fine for fake data. With real data they'd go to an encrypted bucket that only the source can write to and only its ingest account can read.

## How I know it works

`tests/test_warehouse_boundary.py` fails if one of those extensions is installed or a foreign server exists. It also checks every login, people and service accounts, and fails if one has been granted read access to a table outside the warehouse's schemas. That includes Supabase's own, like `auth` and `storage`. It skips tables Postgres or Supabase opens to everyone. It passes on Supabase and on plain Postgres in CI.
