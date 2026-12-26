"""`just ask`, the demo helper: the database decides, and a denial is shown as an answer."""
import sys

from scripts.ask import main, table


def ask(monkeypatch, capsys, login, query):
    monkeypatch.setattr(sys, "argv", ["ask", login, query])
    return main(), capsys.readouterr().out


def test_table_lines_up():
    assert table(["id", "name"], [(1, "Ana"), (20, None)]) == "id  name\n--  ----\n1   Ana\n20"


def test_ask_runs_as_that_person(monkeypatch, capsys):
    code, out = ask(monkeypatch, capsys, "grace_liu", "select current_user as me, 1 as one from generate_series(1, 12)")
    assert code == 0 and "grace_liu  1" in out and "... 2 more" in out
    code, out = ask(monkeypatch, capsys, "grace_liu", "select national_id from marts_restricted.dim_employee limit 1")
    assert code == 0 and out.startswith("DENIED for grace_liu")
    assert ask(monkeypatch, capsys, "grace_liu", "select nope")[0] == 1
