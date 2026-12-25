# ADR-011: Break-glass

Status: Accepted, 2026-12-02

## Context

Sometimes someone needs more than their job gives them, right now: a load broke and the raw values have to be checked, or a customer complaint needs the full record. Without a planned route, that ends with somebody using the admin login or running a GRANT by hand. Both work, and both leave the least trace exactly when it matters most.

ADR-010 also left a gap: the admin can switch the logging off. And while building this I found a second one: the auditor could ask for `analyst` in the dashboard like anyone else, and hold business data for a while. The auditor must never hold the access they audit (ADR-007).

## Options

- **Use the admin login in an emergency.** Simple, but it reads past every grant, and on Supabase its queries aren't logged per person.
- **A pre-approved emergency account** with a sealed password. Common, but the login doesn't say who used it, and a shared password has to be rotated after every use.
- **A requestable group with stricter rules**, on the access requests that already exist (ADR-009). The person uses their own login, so pgaudit and the access log name them.

## Decision

A `break_glass` group in `access.yaml`, which nobody holds by default:

- It reads every table in `marts` and every column in `marts_restricted`, in every region. No writes: fixing data happens through the pipeline.
- Someone asks for it in the dashboard with a reason. **Two different approvers** must approve (`request: {approvals: 2}`), from Data, HR and Finance. One rejection is enough to refuse it.
- It lasts **one day at most** and ends on its own. The person holding it can end it sooner, and is expected to once the incident is over.
- Everything they run is logged by pgaudit under their own login (ADR-010), and the request, both approvers and the reason stay in `governance.access_requests`.

`approvals` works for any group, and defaults to 1. A request can't be made when there aren't enough approvers besides the person asking, so it can't sit pending forever.

**The auditor stays independent.** `independent: [auditor]` in `access.yaml` means people in that group can't ask for any other group, and the policy is rejected if one of them is an approver. The request functions refuse it in the database, so the dashboard isn't the only thing in the way.

**The admin login** stays what it is: the key `just apply-policy` uses, kept in `.env` on one machine and in CI's throwaway container. Nobody uses it to read data. If it's ever used by hand, the access log marks the change `direct`, and drift shows what it left behind.

## Reasoning

Using your own login is the point. An approved break-glass grant is just a group membership, so the sweep, drift and the access review already treat it as expected access (ADR-009), and the logs already name the person. Two approvers means one person can't open it for a friend, or for themselves through a friend. A day is long enough to fix most incidents and short enough that nobody keeps it "just in case".

## Trade-offs

- **A day, not hours.** Requests are counted in days. An hour-based limit would need a change to the request table and the dashboard. Ending it early is one click, and the history shows whether people did.
- **Nobody is alerted.** Approvers see it on the Approvals page, and the auditor sees it in the history and the access log, but nothing pings anyone when it's granted. A real setup would post to the incident channel.
- **It doesn't cover the admin login.** That needs Supabase-level controls (separate accounts, MFA on the dashboard), not anything in the warehouse.
- **Two of three approvers must be around** in an emergency. If they aren't, the admin login is the fallback, and it is logged as `direct`.

## How I know it works

`tests/test_break_glass.py` runs it as real people: Sofia asks, one approval leaves her where she was, the same approver can't approve twice, and a second approver gives her every region and national IDs. Drift calls that expected, and she ends it herself. One rejection after one approval refuses it, more than a day is refused, and Noah (the auditor) can't ask for `break_glass` or `analyst`. Policy checks reject `approvals` larger than the approver list, and an independent person as approver. The separation-of-duties test allows break-glass holders to read national IDs, and nobody else besides HR and payroll. `tests/test_dashboard.py` checks that the second approval is asked for on screen.
