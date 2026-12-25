"""Break-glass (ADR-011): emergency access needs two different approvers, lasts a day at most,
and can be ended by the person holding it. The auditor can't ask for anything."""
import psycopg
import pytest
import yaml

from conftest import TAG
from drift.check import find_drift
from generator.policy import POLICY_FILE, PolicyError, load_policy
from test_access_requests import call, regions

pytestmark = pytest.mark.usefixtures("clean_requests")

NATIONAL_ID = "select count(national_id) from marts_restricted.dim_employee"


def can_read_ids(conn) -> bool:
    try:
        conn.execute(NATIONAL_ID)
        return True
    except psycopg.errors.InsufficientPrivilege:
        return False


def test_two_different_approvers(people, admin, policy):
    sofia, amara, priya = people("sofia_marchetti"), people("amara_okafor"), people("priya_nair")
    rid = call(sofia, "select governance.request_access('break_glass', %s, 1)", TAG + "invoices job broken, need raw rows")

    assert call(amara, "select governance.decide_request(%s, true)", rid) == "waiting"
    assert not can_read_ids(sofia) and regions(sofia) == {"EU"}, "one approval isn't enough"
    with pytest.raises(psycopg.errors.RaiseException, match="already approved"):
        amara.execute("select governance.decide_request(%s, true)", (rid,))

    assert call(priya, "select governance.decide_request(%s, true)", rid) == "approved"
    assert can_read_ids(sofia) and regions(sofia) == {"EU", "US", "APAC"}
    approved_by = call(sofia, "select approved_by from governance.my_requests() where id = %s", rid)
    assert approved_by == ["Amara Okafor", "Priya Nair"]
    assert not find_drift(admin, policy), "an approved break-glass grant is expected access, not drift"

    sofia.execute("select governance.revoke_access(%s, 'incident fixed')", (rid,))
    assert not can_read_ids(sofia) and regions(sofia) == {"EU"}


def test_one_rejection_is_enough(people):
    sofia, amara, tom = people("sofia_marchetti"), people("amara_okafor"), people("tom_whitfield")
    rid = call(sofia, "select governance.request_access('break_glass', %s, 1)", TAG + "want to look at everything")
    assert call(amara, "select governance.decide_request(%s, true)", rid) == "waiting"
    assert call(tom, "select governance.decide_request(%s, false, 'not an incident')", rid) == "rejected"
    assert not can_read_ids(sofia)


def test_at_most_a_day(people):
    with pytest.raises(psycopg.errors.RaiseException, match="1 to 1 days"):
        people("sofia_marchetti").execute("select governance.request_access('break_glass', %s, 2)",
                                          (TAG + "a long incident",))


@pytest.mark.parametrize("group", ["break_glass", "analyst"])
def test_the_auditor_cant_ask_for_anything(people, group):
    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="audit stays independent"):
        people("noah_clarke").execute("select governance.request_access(%s, %s, 1)", (group, TAG + "just curious"))


def write_policy(tmp_path, change) -> object:
    data = yaml.safe_load(POLICY_FILE.read_text(encoding="utf-8"))
    change(data)
    path = tmp_path / "access.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


@pytest.mark.parametrize("change, error", [
    (lambda d: d["roles"]["break_glass"]["request"].update(approvals=4), "between 1 and the number of approvers"),
    (lambda d: d["roles"]["break_glass"]["request"].update(approvals=0), "between 1 and the number of approvers"),
    (lambda d: d["roles"]["support"]["request"].update(approvers=["noah.clarke"]), "can't approve requests"),
    (lambda d: d.update(independent=["analyst"]), "can't itself be requested"),
])
def test_break_glass_policy_is_checked(tmp_path, change, error):
    with pytest.raises(PolicyError, match=error):
        load_policy(write_policy(tmp_path, change))
