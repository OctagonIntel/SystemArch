# ADR-017: Deploying the policy

Status: Accepted, 2026-12-26

## Context

CI tests every change on a clean Postgres, but it never touches Supabase. After a merge I still run `just apply-policy` from my laptop. If I forget, `main` and the warehouse differ. I can also apply a policy that was never merged, and the log shows I have.

Three things limit the answer:

- **It needs the admin login.** On Supabase, only `postgres` can create roles and event triggers.
- **The repo is public.** Anyone can open a pull request or read the workflow logs.
- **Passwords live in `.env` on my laptop.** `just apply-policy` gives a new password to every login that isn't in there. On GitHub, with no `.env`, it would reset all of them and lose the new ones.

## Options

| Option | For | Against |
|---|---|---|
| Keep applying by hand | the login stays in one place | `main` and the warehouse can differ unnoticed |
| **GitHub Actions with approval** | what runs is what was reviewed | the login is stored with GitHub too |
| Supabase's GitHub integration | built in | runs migration files, and ours is a generator |
| A runner on my own machine | the login never leaves it | on a public repo, a pull request could run code on it |

## Decision

GitHub Actions, in `.github/workflows/deploy.yml`:

1. A change is merged to `main`, and the tests pass on that commit.
2. The deploy waits until I approve it. It can't read the login before that.
3. It applies the policy, then runs the drift check, and fails if anything differs.

The rules around it:

- **Only from `main`,** never from a pull request, and only its newest commit. Approving an old one would put an old policy back.
- **The login** belongs to a GitHub environment called `warehouse`, not to the whole repo. Admins can't skip the approval.
- **Passwords are never touched.** Someone new can't sign in until I run `just rotate-creds <login>`.
- **Few packages,** each checked against a known hash, because they run next to the admin login.
- **One at a time.** A second deploy waits, and a running one is never cancelled.

Loading data and dbt builds stay manual. They follow the data, not the policy.

I'm the only one on the repo, so my approval isn't a second pair of eyes. It's a moment to look, and it means a merge alone can't change the warehouse.

## Trade-offs

- **My GitHub account becomes a way in.** Someone who takes it over could deploy, or read the login. Two-factor sign-in matters more now.
- **The login is in two places,** so changing it means updating both.
- **Every merge asks,** even a change to the README. Approving that is harmless, and so is ignoring it.
- **The logs are public.** They show counts and differences, and the host and username are hidden.
- **I can still apply by hand.** I'm keeping that for emergencies.

## How I know it works

- `tests/test_deploy.py` fails if a deploy tries to set a password.
- I ran the same steps against Supabase without a `.env`. Drift was clean and all 16 logins still worked.
- The first real deploy ran on 27 December 2026. It waited for my approval, ended with no drift, and is in `audit.policy_runs` as `OctagonIntel (GitHub)` with the commit that was merged. All 16 logins kept their passwords.
