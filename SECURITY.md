# Security

This is a portfolio project. Everything in it is generated, there's no real or company data anywhere.

If you spot a real problem anyway, like a secret that slipped into history or a way around the access controls, just let me know, you can make it public!

## In short

- **No keys in the repo.** I searched every file and all of the git history for the real ones.
- **The database decides.** Every login gets only what the policy gives it, and tests log in as each person to prove it.
- **Connections are encrypted** and check that the server really is Supabase.
- **Nothing here is open to the internet** except Supabase itself. The dashboard only answers on your own computer.

## Known gaps

| Gap | Why it matters | What fixes it |
|---|---|---|
| Passwords are in `.env` on my laptop | anyone who gets the file can sign in as anyone | an identity provider |
| No limit on password guesses, no second factor | guessing is only slowed by long random passwords | single sign-on |
| Nobody gets an alert | a change by hand is logged, but someone has to look | a message to a channel |
| `just dashboard --demo` needs no password | whoever opens it on that computer can be anyone | stop it after the demo |

## Supabase settings

| Setting | Value | Why |
|---|---|---|
| Enforce SSL | on | nobody can connect unencrypted, and `just up` warns if it's ever off |
| Data API | off | it's a public web address for the database, and nothing here uses it |

`just db-status` shows if Supabase's web API could ever reach the warehouse again.

## The OWASP Top 10

Last checked 27 December 2026, against the 2021 list.

| Risk | What's in place |
|---|---|
| Broken access control | Postgres decides, not the app. The drift check compares live access with the policy. Supabase's web API can't reach the warehouse. |
| Cryptographic failures | No unencrypted fallback. Passwords are random and stored as SCRAM hashes. |
| Injection | Values are sent as parameters, names are quoted, and pages escape what they show. |
| Insecure design | Nobody approves their own request. Emergencies need two approvers. Access ends by itself. |
| Misconfiguration | The dashboard refuses other host names, can't be put in a frame and runs no scripts. |
| Vulnerable packages | Versions are pinned and Dependabot is on. Deploys only install packages with a known hash. |
| Login failures | Sign-ins end when the dashboard stops, and every form needs a token. See the gaps above. |
| Tampered code or data | GitHub Actions are pinned to exact commits. `main` needs a passing pull request, and deploys wait for approval. |
| Missing logs | Access changes and queries are logged, and nobody can edit the access log. See the gaps above. |
| Requests to other servers | Doesn't apply. Nothing here opens an address that a user gives it. |
