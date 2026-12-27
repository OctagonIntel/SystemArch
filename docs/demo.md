# Demo script

About ten minutes, in four parts. Every command was run against Supabase on 26 December 2026, and the times are from that run.

## Before you start

Do this the day before, then again ten minutes before.

```
just up         # if it can't connect, restore the project in the Supabase dashboard
just drift      # must say "No drift"
just report     # a clean page in report/out/
```

Then open:

- Two terminals in the repo, with a large font. The second one is for part 3.
- The status board (`just status`).
- The dashboard (`just dashboard --demo`, in a third terminal) in two browser windows, one of them private. Sign in as Sofia Marchetti in one and Daniel Reyes in the other.
- Today's page from `report/out/`.

## 1. The idea (1 minute)

Show the status board.

> Four source systems load into one warehouse. Two files say who can see what, and Postgres enforces it. There's no app in the middle, so it holds however someone connects.

Point at the chart: analysts get names, contact details and salaries only as hashes, and only HR, payroll and break-glass reach national IDs.

## 2. Same question, different answer (3 minutes)

`just ask` logs in as that person and runs the query. Each one takes about four seconds.

**Rows.** Sofia sells in the EU, Amara is an analyst. Same query, and nobody filters anything.

```
just ask sofia_marchetti "select region, count(*) from marts.dim_customer group by region order by region"
just ask amara_okafor "select region, count(*) from marts.dim_customer group by region order by region"
```

Sofia gets the EU only. Amara gets all three regions.

**Columns.** Amara sees employees, but every personal value is a hash. Grace in finance sees real salaries, and is refused national IDs from the same table.

```
just ask amara_okafor "select full_name, email, salary_eur from marts.dim_employee limit 3"
just ask grace_liu "select full_name, salary_eur from marts_restricted.dim_employee limit 3"
just ask grace_liu "select full_name, national_id from marts_restricted.dim_employee limit 3"
```

**Asking for more.** Sofia has to cover the US team. In the dashboard:

1. As Sofia, click **Ask** next to Sales US, then ask for 5 days with a reason.
2. As Daniel, open Approvals and approve it.
3. Run Sofia's query again. She now gets EU and US.
4. As Daniel, end it. It would have ended by itself after 5 days: a timer checks every hour.

> No ticket and no pull request, and nobody has to remember to take it away. The database checks every rule, so the dashboard can't be tricked into granting more.

The request stays in the history for good, so write a reason you're happy to show.

## 3. Break it, then catch it (4 minutes)

Hannah works in support. First show that she can't see salaries.

```
just ask hannah_berg "select full_name, salary_eur from marts_restricted.dim_employee limit 3"
```

> Now say someone gets hold of dbt's password and grants it by hand.

```
just ask svc_transform "grant select (full_name, salary_eur) on marts_restricted.dim_employee to support"
just ask hannah_berg "select full_name, salary_eur from marts_restricted.dim_employee limit 3"
```

She sees real names and salaries. In the second terminal, start the report, because it takes 20 seconds:

```
just report
```

In the first one, go through what noticed:

| What | Command | Time | What it shows |
|---|---|---|---|
| The access log | see below | 4 s | who ran the grant, when, and the exact statement |
| Drift | `just drift` | 15 s | two extra column grants for support |
| The tests | `just test -k salaries` | 8 s | "Support can't see salaries" fails |
| The report | refresh the page | | a red cell for Hannah, and the grant under "Made by hand". It says 3 differences where drift says 2, because it also counts what Hannah can now read |

```
just ask noah_clarke "select at::timestamp(0), db_user, statement from audit.access_changes where origin = 'direct' order by at desc limit 1"
```

Noah is the auditor. He can read the log and no business data. No person or service account can edit it.

Put it back. This takes about 25 seconds.

```
just apply-policy
just ask hannah_berg "select full_name, salary_eur from marts_restricted.dim_employee limit 3"
```

> The policy is the truth. Anything that isn't in it is gone after the next run, but the log still shows that it happened.

## 4. What I'd do next (2 minutes)

Go back to the status board for the known gaps, then use [at-scale.md](at-scale.md). The three worth saying out loud: people come from a real identity provider, passwords go away, and someone gets a message when break-glass is used.

## Questions to expect

- **How does a change get to the warehouse?** A pull request, tests on a clean Postgres, a merge, then a deploy that waits for approval and ends with a drift check. [ADR-017](decisions/0017-deploying-the-policy.md)
- **Why not do this in the app or the BI tool?** Anyone with a SQL client goes straight past it. [ADR-004](decisions/0004-enforcement-point.md)
- **Can the analyst work out who a hash is?** Not by hashing guesses: nobody can read the salt or call the hash function. [ADR-005](decisions/0005-column-protection.md)
- **So the hashed data is anonymous?** No. Job title and region are readable, and equal salaries have equal hashes. It keeps values out of sight, it doesn't hide who someone is from a person who already knows them. [ADR-005](decisions/0005-column-protection.md)
- **What if the admin does it?** The change is logged as made by hand and drift finds it. The admin could switch the log off, and drift reports that too. [ADR-010](decisions/0010-logging.md)
- **What about emergencies?** Break-glass: two approvers, one day at most, under your own login. [ADR-011](decisions/0011-break-glass.md)
- **How do you know the tests aren't just checking the policy against itself?** The key cases are written by hand, and every test logs in as the real person. [ADR-015](decisions/0015-proving-access.md)

## Afterwards, or if something goes wrong

`just apply-policy` puts access back whatever state it's in, and `just drift` confirms it. End any request you left running from the dashboard.

If Supabase can't be reached, show the status board, the last page in `report/out/`, and the CI run on GitHub, which does all of this on a clean Postgres for every change.
