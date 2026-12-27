"""Access dashboard (ADR-009): ask for access, decide requests, see the history.

    python -m dashboard.app          sign in with your own database login
    python -m dashboard.app --demo   pick a person, using the passwords in .env

Only a screen. Every rule (who approves, how long, never your own) is enforced by the
governance functions in the database, which see you as the login you signed in with.
Runs on 127.0.0.1 only.
"""
import argparse
import os
import re
import secrets
from functools import wraps

import psycopg
from flask import Flask, abort, flash, redirect, render_template, request, session, url_for

from common.db import connect_as, password_var
from generator.policy import load_policy

app = Flask(__name__)
app.secret_key = secrets.token_bytes(32)  # new each start, so sign-ins don't outlive the process
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict",
                  # Stops a website from reaching this by pointing its own domain at 127.0.0.1
                  TRUSTED_HOSTS=["127.0.0.1", "localhost"])

POLICY = load_policy()
PEOPLE = {p.login: p for p in POLICY.people}
GROUPS = {r.name: r for r in POLICY.roles.values() if r.type == "human"}
# What people see instead of table names: name, what's in it
TABLES = {
    "dim_customer": ("Customers", "Companies and their contact people"),
    "dim_employee": ("Employees", "Everyone who works here"),
    "fct_deals": ("Deals", "Sales deals and their stage"),
    "fct_invoices": ("Invoices", "What was billed and paid"),
    "fct_tickets": ("Support tickets", "Questions from customers"),
    "agg_salary_by_department": ("Salary totals", "Per department and region, never one person"),
}
STATUS = {"pending": "Waiting", "approved": "Active", "rejected": "Rejected", "cancelled": "Cancelled",
          "expired": "Ended on time", "revoked": "Ended early"}
DEMO = False
_passwords: dict[str, tuple[str, str]] = {}  # session id -> (login, password), kept in memory only


def db() -> psycopg.Connection:
    login, password = _passwords[session["sid"]]
    return connect_as(login, password, autocommit=True)


def query(sql_text, *params):
    with db() as conn:
        cur = conn.execute(sql_text, params)
        cols = [c.name for c in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


def signed_in(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if session.get("sid") not in _passwords:
            return redirect(url_for("sign_in"))
        if request.method == "POST" and request.form.get("csrf") != session.get("csrf"):
            abort(400)
        return view(*args, **kwargs)
    return wrapper


def group_label(name):
    return GROUPS[name].label if name in GROUPS else name


def days(n):
    return f"{n} day" if n == 1 else f"{n} days"


def readable(message):
    """The database's message, with group and login names swapped for the ones on screen."""
    names = {g.name: g.label for g in GROUPS.values()} | {p.login: p.name for p in PEOPLE.values()}
    return re.sub(r"\b[a-z_]+\b", lambda m: names.get(m[0], m[0]), message)


app.jinja_env.filters.update(label=group_label, days=days, day=lambda d: f"{d.day} {d:%b %Y}")
app.jinja_env.globals.update(TABLES=TABLES, STATUS=STATUS, PEOPLE=PEOPLE)


def run(sql_text, *params, ok):
    """Calls a governance function and shows the database's own message if it refuses.
    `ok` is the message on success, or a function of what the call returned."""
    try:
        with db() as conn:
            result = conn.execute(sql_text, params).fetchone()[0]
        flash(ok(result) if callable(ok) else ok, "ok")
    except psycopg.Error as e:
        flash(readable(e.diag.message_primary or str(e)), "error")


@app.after_request
def security_headers(response):
    response.headers["Content-Security-Policy"] = (
        "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Cache-Control"] = "no-store"
    return response


@app.context_processor
def common():
    login = _passwords.get(session.get("sid"), (None,))[0]
    approves = [g.label for g in POLICY.requestable if login in g.request.approvers]
    return {"me": PEOPLE.get(login), "approves": approves, "groups": GROUPS,
            "is_auditor": login is not None and "auditor" in PEOPLE[login].groups, "csrf": session.get("csrf")}


@app.route("/sign-in", methods=["GET", "POST"])
def sign_in():
    if request.method == "POST":
        login = request.form.get("login", "").strip()
        password = request.form.get("password") or (os.environ.get(password_var(login)) if DEMO else None)
        if login not in PEOPLE or not password:
            flash("Unknown login, or no password", "error")
        else:
            try:
                connect_as(login, password).close()
            except (psycopg.Error, RuntimeError, SystemExit):
                flash("Wrong login or password", "error")
            else:
                session.clear()
                session["sid"], session["csrf"] = secrets.token_urlsafe(16), secrets.token_urlsafe(16)
                _passwords[session["sid"]] = (login, password)
                return redirect(url_for("home"))
    return render_template("sign_in.html", demo=DEMO, people=sorted(PEOPLE.values(), key=lambda p: p.name),
                           approves_for={p.login: [g.label for g in POLICY.requestable if p.login in g.request.approvers]
                                         for p in PEOPLE.values()})


@app.post("/sign-out")
@signed_in
def sign_out():
    _passwords.pop(session.get("sid"), None)
    session.clear()
    return redirect(url_for("sign_in"))


@app.route("/")
@signed_in
def home():
    mine = query("select * from governance.my_requests()")
    running = {r["group_name"]: r for r in mine if r["status"] == "approved"}
    tables = query("""
        select n.nspname as schema, c.relname as name,
               count(*) filter (where has_column_privilege(c.oid, a.attnum, 'SELECT')) as readable,
               count(*) as total
        from pg_class c
        join pg_namespace n on n.oid = c.relnamespace
        join pg_attribute a on a.attrelid = c.oid and a.attnum > 0 and not a.attisdropped
        where n.nspname = any(%s) and c.relkind in ('r', 'p', 'v', 'm')
          and has_schema_privilege(n.oid, 'USAGE')
        group by 1, 2
        having count(*) filter (where has_column_privilege(c.oid, a.attnum, 'SELECT')) > 0
        order by 1, 2""", list(POLICY.schemas))
    held = query("""
        select r.rolname as name from pg_roles r
        where pg_has_role(current_user, r.oid, 'USAGE') and r.rolname <> current_user and r.rolname = any(%s)
        order by 1""", list(GROUPS))
    return render_template("home.html", classified=POLICY.classification, held=[g["name"] for g in held], running=running, tables=tables,
                           mine=mine, requestable=query("select * from governance.requestable()"))


@app.post("/request")
@signed_in
def ask():
    run("select governance.request_access(%s, %s, %s)", request.form["group"], request.form["reason"],
        request.form.get("days", 0, type=int), ok=f"Asked for {group_label(request.form['group'])}. An approver will decide.")
    return redirect(url_for("home"))


@app.post("/cancel/<int:rid>")
@signed_in
def cancel(rid):
    run("select governance.cancel_request(%s)", rid, ok="Request cancelled")
    return redirect(url_for("home"))


@app.post("/end/<int:rid>")
@signed_in
def end(rid):
    run("select governance.revoke_access(%s, %s)", rid, request.form.get("note"), ok="Access ended")
    from_approvals = (request.referrer or "").endswith(url_for("approvals"))
    return redirect(url_for("approvals" if from_approvals else "home"))


@app.route("/approvals")
@signed_in
def approvals():
    rows = query("select * from governance.requests_to_decide()")
    return render_template("approvals.html", pending=[r for r in rows if r["status"] == "pending"],
                           running=[r for r in rows if r["status"] == "approved"])


@app.post("/decide/<int:rid>")
@signed_in
def decide(rid):
    approve = request.form.get("decision") == "approve"
    run("select governance.decide_request(%s, %s, %s)", rid, approve, request.form.get("note"),
        ok=lambda status: {"approved": "Approved. They have access now.",
                           "waiting": "Approved. It needs one more approver before they get access."}.get(status, "Rejected"))
    return redirect(url_for("approvals"))


@app.route("/history")
@signed_in
def history():
    try:
        rows = query("select * from governance.all_requests()")
    except psycopg.errors.InsufficientPrivilege:
        abort(403)
    return render_template("history.html", rows=rows)


def main():
    global DEMO
    parser = argparse.ArgumentParser()
    parser.add_argument("--demo", action="store_true", help="pick a person instead of typing a password")
    parser.add_argument("--port", type=int, default=5000)
    args = parser.parse_args()
    DEMO = args.demo
    app.run(host="127.0.0.1", port=args.port, debug=False)


if __name__ == "__main__":
    main()
