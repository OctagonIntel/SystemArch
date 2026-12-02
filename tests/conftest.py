"""Shared fixtures. Access tests connect as the real person or service account.
The admin connection is only used to read the catalog and ground truth."""
from collections import OrderedDict

import psycopg
import pytest

from common.db import admin_connect, as_role, connect_as
from generator.policy import load_policy

ALLOW, DENY = "allow", "deny"
TAG = "[test] "  # starts the reason of every access request a test makes, so they can be removed


class Sessions:
    """A few open connections, reused across tests. The Supabase pooler caps connections."""

    def __init__(self, size: int = 3):
        self.size = size
        self.open: OrderedDict[str, psycopg.Connection] = OrderedDict()

    def _get(self, role: str) -> psycopg.Connection:
        if role in self.open:
            self.open.move_to_end(role)
            return self.open[role]
        while len(self.open) >= self.size:
            self.open.popitem(last=False)[1].close()
        self.open[role] = connect_as(role, autocommit=True)
        return self.open[role]

    def run(self, role: str, query: str, params=None) -> tuple[str, list]:
        """Runs a query as `role`. Returns (allow, rows) or (deny, message).
        Only a permission error counts as deny. Anything else is a broken test and raises."""
        for attempt in (1, 2):
            conn = self._get(role)
            try:
                cur = conn.execute(query, params)
                return ALLOW, cur.fetchall() if cur.description else []
            except psycopg.errors.InsufficientPrivilege as e:
                return DENY, str(e).splitlines()[0]
            except psycopg.OperationalError:
                self.open.pop(role, None)
                if attempt == 2:
                    raise

    def close(self):
        for conn in self.open.values():
            conn.close()


@pytest.fixture(scope="session")
def policy():
    return load_policy()


@pytest.fixture(scope="session")
def sessions():
    s = Sessions()
    yield s
    s.close()


class Admin:
    """One admin connection for the whole run, reopened if the Supabase pooler drops it
    while the suite is busy elsewhere."""

    def __init__(self):
        self.conn = admin_connect(autocommit=True)

    def execute(self, *args, **kwargs):
        try:
            return self.conn.execute(*args, **kwargs)
        except psycopg.OperationalError:
            if not (self.conn.closed or self.conn.broken):
                raise  # a real error, not a dropped connection
            self.conn = admin_connect(autocommit=True)
            return self.conn.execute(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self.conn, name)


@pytest.fixture(scope="session")
def admin():
    a = Admin()
    yield a
    a.conn.close()


@pytest.fixture
def people():
    """Own connection per person, for tests that act as several people at once."""
    conns = {}

    def get(login):
        if login not in conns:
            conns[login] = connect_as(login, autocommit=True)
        return conns[login]

    yield get
    for c in conns.values():
        c.close()


@pytest.fixture
def clean_requests(admin, policy):
    """Ends and deletes the test's access requests afterwards, so later tests see people.yaml again."""
    yield
    with as_role(admin, policy.owner):
        admin.execute("update governance.access_requests set expires_at = now() "
                      "where reason like %s and status = 'approved'", (TAG + "%",))
        admin.execute("select governance.expire_access()")
        admin.execute("delete from governance.access_requests where reason like %s", (TAG + "%",))
