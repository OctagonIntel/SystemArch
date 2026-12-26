"""What changed since the last access review (ADR-016). Reads the access log (ADR-010) and the
request history (ADR-009) as admin. The date comes from reviews.yaml, or from --since."""
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from pathlib import Path

import yaml

REVIEWS_FILE = Path(__file__).resolve().parent / "reviews.yaml"


@dataclass
class Changes:
    since: date | None  # None: no review yet, so everything in the log
    reviewer: str | None
    by_hand: list[dict]
    runs: list[dict]
    requests: list[dict]
    rejected: int
    reapplied: int  # rows dbt left behind by re-applying access after a build (ADR-014)


def last_review(path: Path = REVIEWS_FILE) -> tuple[date | None, str | None]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    reviews = data.get("reviews") or []
    for r in reviews:
        # A datetime is a date too, but can't be compared with one
        if not isinstance(r, dict) or type(r.get("date")) is not date or not r.get("by"):
            raise ValueError(f"{path.name}: each review needs a date (YYYY-MM-DD) and who did it (by), got {r}")
    if not reviews:
        return None, None
    latest = max(reviews, key=lambda r: r["date"])
    return latest["date"], str(latest["by"])


def _rows(conn, query: str, *params) -> list[dict]:
    cur = conn.execute(query, params)
    names = [c.name for c in cur.description]
    return [dict(zip(names, row)) for row in cur.fetchall()]


def collect_changes(conn, since: date | None, reviewer: str | None = None) -> Changes:
    """Counts from the start of that day in UTC. Changes made on the day of the review can show up
    twice, which is better than not at all."""
    start = datetime.combine(since or date.min, time.min, timezone.utc)

    by_hand = _rows(conn, """
        select db_user, command, object, statement, count(*) as times, max(at) as last_at
        from audit.access_changes where origin = 'direct' and at >= %s
        group by 1, 2, 3, 4 order by last_at desc""", start)
    # The first run ever counts as a policy change. lag() has to see the runs before the date too.
    runs = _rows(conn, """
        select * from (
            select r.id, r.at, r.run_by, r.git_commit,
                   r.policy_hash is distinct from lag(r.policy_hash) over (order by r.id) as policy_changed
            from audit.policy_runs r) x
        where at >= %s order by id desc""", start)
    requests = _rows(conn, """
        select name, group_name, reason, status, approved_by, decided_at, expires_at, ended_by, ended_at
        from governance.request_history
        where status in ('approved', 'expired', 'revoked') and (decided_at >= %s or ended_at >= %s)
        order by decided_at desc""", start, start)
    rejected = conn.execute("""
        select count(*) from governance.access_requests
        where status = 'rejected' and decided_at >= %s""", (start,)).fetchone()[0]
    reapplied = conn.execute("""
        select count(*) from audit.access_changes where origin = 'apply_access' and at >= %s""", (start,)).fetchone()[0]
    return Changes(since, reviewer, by_hand, runs, requests, rejected, reapplied)
