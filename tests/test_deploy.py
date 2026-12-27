"""Deploying from GitHub (ADR-017). There's no .env there, so every password looks missing.
A deploy must leave them alone, or it would reset every login and lose the new passwords."""
import sys
from contextlib import contextmanager

import certifi
import psycopg
import pytest

import scripts.rotate_creds
from common.db import REPO, TLS, admin_connect, password_var
from generator import apply


@contextmanager
def rolled_back():
    with admin_connect() as conn:
        try:
            yield conn
        finally:
            conn.rollback()


def test_a_deploy_never_sets_passwords(monkeypatch, capsys, policy):
    for login in policy.login_roles:
        monkeypatch.delenv(password_var(login), raising=False)
    monkeypatch.setattr(scripts.rotate_creds, "rotate", lambda *a, **k: pytest.fail("a deploy set passwords"))
    monkeypatch.setattr(apply, "admin_connect", rolled_back)
    monkeypatch.setattr(sys, "argv", ["apply", "--no-passwords"])
    assert apply.main() == 0
    out = capsys.readouterr().out
    assert "Applied policy as run" in out and "New logins" not in out


def test_the_log_names_who_deployed(monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_ACTOR", "someone")
    assert apply._run_by() == "someone (GitHub)"
    monkeypatch.delenv("GITHUB_ACTIONS")
    assert "GitHub" not in apply._run_by()


def test_deploy_installs_the_tested_versions():
    def pins(name):
        lines = (REPO / name).read_text(encoding="utf-8").splitlines()
        return dict(line.split()[0].replace("[binary]", "").lower().split("==") for line in lines if "==" in line)
    tested, deployed = pins("requirements.txt"), pins("requirements-deploy.txt")
    assert deployed.keys() >= {"psycopg", "python-dotenv", "pyyaml", "jinja2"}
    assert {k: v for k, v in deployed.items() if k in tested} == {k: tested[k] for k in deployed if k in tested}


@pytest.mark.skipif(TLS["sslmode"] == "disable", reason="CI's throwaway Postgres has no certificate")
def test_connections_check_the_server(admin, monkeypatch):
    assert admin.pgconn.ssl_in_use and TLS["sslmode"] == "verify-full"
    # Any other list of trusted certificates has to be refused
    monkeypatch.setitem(TLS, "sslrootcert", certifi.where())
    with pytest.raises(psycopg.OperationalError, match="certificate verify failed"):
        admin_connect()
