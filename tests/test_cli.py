import re

import pytest

from raven import cli
from raven.core import db
from raven.core.auth import authenticate


@pytest.fixture
def run(tmp_path, capsys):
    path = str(tmp_path / "cli.db")

    def run(*args):
        code = cli.main(["--db", path, *args])
        out, err = capsys.readouterr()
        return code, out, err

    run.path = path
    return run


def test_full_onboarding_flow(run):
    assert run("project", "add", "demo", "Demo project")[0] == 0
    assert run("person", "add", "Alice")[0] == 0
    code, out, _ = run("key", "create", "1", "--label", "laptop")
    assert code == 0
    plaintext = re.search(r"raven_[A-Za-z0-9_-]{43}", out).group()
    assert run("member", "set", "demo", "1")[0] == 0

    conn = db.connect(run.path)
    assert authenticate(conn, "demo", f"Bearer {plaintext}").display_name == "Alice"

    _, out, _ = run("key", "list", "1")
    assert plaintext not in out
    assert plaintext[-4:] in out


def test_errors_are_reported_without_traceback(run):
    code, _, err = run("member", "set", "nope", "1")
    assert code == 1
    assert err.splitlines()[-1].startswith("error: ")
    assert "Traceback" not in err


def test_invalid_name_is_rejected(run):
    code, _, err = run("person", "add", "[Bob]")
    assert code == 1
    assert "Display name" in err


def test_discord_commands_need_a_token(run, monkeypatch, tmp_path):
    monkeypatch.delenv("DISCORD_TOKEN", raising=False)
    code, _, err = run("discord", "whoami")
    assert code == 1
    assert "DISCORD_TOKEN" in err
    assert not (tmp_path / "cli.db").exists()
