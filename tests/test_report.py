"""The access review report (Phase 4). The first tests need no database: they read the policy."""
from datetime import date, datetime, timedelta, timezone

import pytest

from common.db import admin_connect, as_role
from drift.check import policy_regions
from report.build import build
from report.changes import collect_changes, last_review
from report.collect import collect


@pytest.fixture(scope="module")
def offline(policy):
    return collect(policy)


def cell(review, login, table):
    return review.cells[(login, table)]


def test_policy_only_report_matches_the_policy(offline):
    assert cell(offline, "sofia_marchetti", "marts.dim_customer").regions == ["EU"]
    assert cell(offline, "daniel_reyes", "marts.fct_deals").regions == ["EU", "US"]
    assert cell(offline, "amara_okafor", "marts.dim_employee").level == "public"  # hashed
    assert cell(offline, "grace_liu", "marts_restricted.dim_employee").level == "confidential"
    assert "national_id" in cell(offline, "grace_liu", "marts_restricted.dim_employee").hidden
    assert cell(offline, "tom_whitfield", "marts_restricted.dim_employee").level == "restricted"
    assert cell(offline, "tom_whitfield", "marts_restricted.dim_employee").via == ["finance", "payroll"]
    assert cell(offline, "svc_ingest_hr", "raw.hr_employees").writes == ["INSERT"]
    assert not cell(offline, "svc_ingest_hr", "raw.hr_employees").reads
    assert cell(offline, "svc_transform", "marts.dim_customer").owner
    assert not any(cell(offline, "noah_clarke", t.key).reads for t in offline.tables)


def test_report_renders(offline, policy):
    html = build(offline, policy)
    assert "Policy only" in html and "Priya Nair" in html and "<script>" in html
    assert "Changes since the last review" not in html


def reviews(tmp_path, text):
    path = tmp_path / "reviews.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_last_review_is_the_newest(tmp_path):
    path = reviews(tmp_path, "reviews:\n  - {date: 2026-12-31, by: Noah}\n  - {date: 2026-09-30, by: Amara}\n")
    assert last_review(path) == (date(2026, 12, 31), "Noah")
    assert last_review(reviews(tmp_path, "reviews: []")) == (None, None)
    last_review()  # the real file is valid


@pytest.mark.parametrize("line", ["{date: 2026-12-31}", "{by: Noah}", "{date: soon, by: Noah}",
                                  "{date: 2026-12-31 10:00:00, by: Noah}"])
def test_bad_reviews_are_refused(tmp_path, line):
    with pytest.raises(ValueError, match="needs a date"):
        last_review(reviews(tmp_path, f"reviews:\n  - {line}\n"))


@pytest.mark.parametrize("qual, regions", [
    ("true", {"*"}),
    ("false", set()),
    ("(region = ANY ('{EU,US}'::text[]))", {"EU", "US"}),
    ("(region = ANY ('{EMEA2}'::text[]))", {"EMEA2"}),
])
def test_rls_policy_regions(qual, regions):
    assert policy_regions(qual) == regions


def test_live_report_agrees_with_the_database(admin, policy):
    """The report reads the catalog its own way. It must agree with the sweep and drift check."""
    review = collect(policy, admin)
    problems = [f"{l} on {t}: {p}" for (l, t), c in review.cells.items() for p in c.problems]
    assert not review.missing_logins and not problems, "\n".join(problems)
    assert cell(review, "sofia_marchetti", "marts.dim_customer").regions == ["EU"]
    assert "national_id" in cell(review, "grace_liu", "marts_restricted.dim_employee").hidden


def test_changes_since_the_last_review(policy):
    """A grant by hand, a granted request and a policy run all show up. Nothing here is committed."""
    today = datetime.now(timezone.utc).date()
    grant = "grant select on raw.hr_employees to analyst"
    with admin_connect() as conn:
        try:
            with as_role(conn, policy.owner):
                conn.execute(grant)
                conn.execute("""insert into governance.access_requests
                    (login, group_name, reason, days, status, approved_by, decided_by, decided_at, expires_at)
                    values ('grace_liu', 'support', '<b>year end</b> tickets', 5, 'approved',
                            '{hannah_berg}', 'hannah_berg', now(), now() + interval '5 days')""")
                conn.execute("insert into audit.policy_runs (run_by, policy_hash) values ('report test', 'new')")
            changes = collect_changes(conn, today - timedelta(days=1), "Noah Clarke")
            later = collect_changes(conn, today + timedelta(days=2))
        finally:
            conn.rollback()
    assert grant in [c["statement"] for c in changes.by_hand]
    asked = next(r for r in changes.requests if r["reason"] == "<b>year end</b> tickets")
    assert (asked["name"], asked["approved_by"]) == ("Grace Liu", ["Hannah Berg"])
    assert changes.runs[0]["run_by"] == "report test" and changes.runs[0]["policy_changed"]
    assert not (later.by_hand or later.requests or later.runs)

    review = collect(policy)
    review.mode = "live"
    html = build(review, policy, changes)
    assert "Noah Clarke did the last review" in html and grant in html
    assert "&lt;b&gt;year end" in html and "<b>year end" not in html
