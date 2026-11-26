import io
import json
import subprocess
import sys
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import host_limit
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from alphapulse import auth, commands
from alphapulse.clock import IST
from alphapulse.models import AuditLog, AuthCredential, AuthSession, PortfolioLock
from alphapulse.settings import Settings

PASSWORD = "test-password-not-real"
LOCK = "test-lock"
CLI = str(Path(sys.executable).parent / "alphapulse")
EARLIER = datetime(2026, 11, 1, tzinfo=UTC)


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


class Pipe(io.StringIO):
    def isatty(self) -> bool:
        return False


@pytest.fixture
def typed(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """What the user types at each hidden prompt, in order, at a terminal."""
    answers: list[str] = []
    prompts: list[str] = []

    def getpass(prompt: str = "") -> str:
        prompts.append(prompt)
        return answers.pop(0)

    monkeypatch.setattr("getpass.getpass", getpass)
    monkeypatch.setattr(sys, "stdin", Terminal())
    yield answers
    assert answers == [], "a typed answer was never asked for"


def credential(engine: Engine) -> AuthCredential | None:
    with Session(engine) as db:
        return db.get(AuthCredential, 1)


def audit(engine: Engine) -> list[AuditLog]:
    with Session(engine) as db:
        return list(db.scalars(select(AuditLog).order_by(AuditLog.id)))


def a_session(engine: Engine, password: str) -> str:
    with Session(engine) as db:
        return auth.log_in(db, password, auth.Client("127.0.0.1"), datetime.now(UTC))


def live_sessions(engine: Engine) -> int:
    with Session(engine) as db:
        return len(list(db.scalars(select(AuthSession))))


def test_set_password_hashes_what_was_typed_twice(
    clean_ops: Engine, typed: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    typed += [PASSWORD, PASSWORD]

    assert commands.set_password(Settings(), from_stdin=False) == 0

    stored = credential(clean_ops)
    assert stored is not None
    assert auth.verify_password(PASSWORD, stored.password_hash)
    output = capsys.readouterr()
    assert "Password set. Ended 0 session(s)" in output.out
    assert PASSWORD not in output.out + output.err


def test_set_password_ends_every_session_and_audits_without_the_secret(
    clean_ops: Engine, typed: list[str]
) -> None:
    with Session(clean_ops) as db:
        auth.set_password(db, "old-test-password", EARLIER, via="terminal")
    a_session(clean_ops, "old-test-password")
    a_session(clean_ops, "old-test-password")
    typed += [PASSWORD, PASSWORD]

    assert commands.set_password(Settings(), from_stdin=False) == 0

    assert live_sessions(clean_ops) == 0
    entry = audit(clean_ops)[-1]
    assert (entry.actor, entry.action, entry.entity_type) == ("cli", "auth.password_set", "auth")
    assert entry.after == {"replaced": True, "sessions_ended": 2, "via": "terminal"}
    stored = credential(clean_ops)
    assert stored is not None
    everything = json.dumps([e.after for e in audit(clean_ops)])
    assert PASSWORD not in everything
    assert stored.password_hash not in everything
    assert "scrypt" not in everything


def test_a_short_password_is_refused_before_the_second_prompt(
    clean_ops: Engine, typed: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    typed += ["eleven-char"]

    assert commands.set_password(Settings(), from_stdin=False) == 1

    assert credential(clean_ops) is None
    assert "at least 12 characters" in capsys.readouterr().err


def test_two_different_passwords_are_refused(
    clean_ops: Engine, typed: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    typed += [PASSWORD, PASSWORD + "!"]

    assert commands.set_password(Settings(), from_stdin=False) == 1

    assert credential(clean_ops) is None
    assert "The two passwords differ." in capsys.readouterr().err


def test_a_refused_password_keeps_the_old_one_and_its_sessions(
    clean_ops: Engine, typed: list[str]
) -> None:
    with Session(clean_ops) as db:
        auth.set_password(db, "old-test-password", EARLIER, via="terminal")
    a_session(clean_ops, "old-test-password")
    typed += ["too-short"]

    assert commands.set_password(Settings(), from_stdin=False) == 1

    stored = credential(clean_ops)
    assert stored is not None
    assert auth.verify_password("old-test-password", stored.password_hash)
    assert live_sessions(clean_ops) == 1


def test_the_prompt_needs_a_terminal(
    clean_ops: Engine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "stdin", Pipe(PASSWORD + "\n"))

    assert commands.set_password(Settings(), from_stdin=False) == 1

    assert credential(clean_ops) is None
    assert "pipe the password with --from-stdin" in capsys.readouterr().err


def test_from_stdin_is_refused_at_a_terminal(
    clean_ops: Engine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "stdin", Terminal(PASSWORD + "\n"))

    assert commands.set_password(Settings(), from_stdin=True) == 1

    assert credential(clean_ops) is None
    assert "--from-stdin reads piped input only" in capsys.readouterr().err


def test_from_stdin_reads_one_piped_line_exactly(
    clean_ops: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "stdin", Pipe(f" {PASSWORD} \r\nignored\n"))

    assert commands.set_password(Settings(), from_stdin=True) == 0

    stored = credential(clean_ops)
    assert stored is not None
    assert auth.verify_password(f" {PASSWORD} ", stored.password_hash)
    assert audit(clean_ops)[-1].after == {"replaced": False, "sessions_ended": 0, "via": "stdin"}


def test_from_stdin_still_needs_twelve_characters(
    clean_ops: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "stdin", Pipe("short\n"))

    assert commands.set_password(Settings(), from_stdin=True) == 1
    assert credential(clean_ops) is None


def test_the_cli_sets_a_piped_password_and_reports_status(clean_ops: Engine) -> None:
    def run(*args: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [CLI, "auth", *args],
            input=stdin,
            capture_output=True,
            text=True,
            check=False,
            timeout=host_limit(30),
        )

    before = run("status")
    assert before.returncode == 0
    assert "No password is set" in before.stdout
    assert "alphapulse auth set-password" in before.stdout

    assert run("set-password", "--password", PASSWORD).returncode == 2
    assert credential(clean_ops) is None

    piped = run("set-password", "--from-stdin", stdin=PASSWORD + "\n")
    assert piped.returncode == 0, piped.stderr
    assert PASSWORD not in piped.stdout + piped.stderr

    after = run("status")
    assert "Password set" in after.stdout
    assert "Live sessions: 0." in after.stdout


def test_status_names_each_refused_address_and_when_it_may_try_again(
    clean_ops: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    now = datetime.now(UTC)
    with Session(clean_ops) as db:
        auth.set_password(db, PASSWORD, now, via="stdin")
        for n in range(5):
            with pytest.raises((auth.WrongPasswordError, auth.LockedOutError)):
                auth.log_in(db, f"wrong-guess-{n}", auth.Client("198.51.100.7"), now)
        with pytest.raises(auth.WrongPasswordError):
            auth.log_in(db, "wrong-guess-other", auth.Client("203.0.113.99"), now)

    assert commands.auth_status(Settings()) == 0

    until = (now + auth.FAILURE_WINDOW).astimezone(IST)
    out = capsys.readouterr().out
    assert f"Logins from 198.51.100.7 refused until {until:%H:%M} IST." in out
    assert "203.0.113.99" not in out


# The portfolio lock


def lock(engine: Engine) -> PortfolioLock | None:
    with Session(engine) as db:
        return db.get(PortfolioLock, 1)


def test_set_portfolio_lock_hashes_what_was_typed_twice_and_audits_without_it(
    clean_ops: Engine, typed: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    typed += [LOCK, LOCK]

    assert commands.set_portfolio_lock(Settings(), from_stdin=False) == 0

    stored = lock(clean_ops)
    assert stored is not None
    assert auth.verify_password(LOCK, stored.password_hash)
    output = capsys.readouterr()
    assert "Portfolio lock set. Ended 0 unlock(s)" in output.out
    assert LOCK not in output.out + output.err
    entry = audit(clean_ops)[-1]
    assert (entry.actor, entry.action) == ("cli", "auth.portfolio_lock_set")
    assert entry.after == {"replaced": False, "unlocks_ended": 0, "via": "terminal"}
    everything = json.dumps([e.after for e in audit(clean_ops)])
    assert LOCK not in everything
    assert "scrypt" not in everything


def test_a_portfolio_password_under_six_characters_is_refused_before_the_second_prompt(
    clean_ops: Engine, typed: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    typed += ["five5"]

    assert commands.set_portfolio_lock(Settings(), from_stdin=False) == 1

    assert lock(clean_ops) is None
    assert "Portfolio lock not set." in capsys.readouterr().err


def test_six_characters_are_enough_for_the_portfolio_password(
    clean_ops: Engine, typed: list[str]
) -> None:
    typed += ["sixsix", "sixsix"]

    assert commands.set_portfolio_lock(Settings(), from_stdin=False) == 0
    assert lock(clean_ops) is not None


def test_two_different_portfolio_passwords_are_refused(
    clean_ops: Engine, typed: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    typed += [LOCK, LOCK + "!"]

    assert commands.set_portfolio_lock(Settings(), from_stdin=False) == 1

    assert lock(clean_ops) is None
    assert "The two passwords differ." in capsys.readouterr().err


def test_the_portfolio_password_cannot_be_the_login_password(
    clean_ops: Engine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with Session(clean_ops) as db:
        auth.set_password(db, PASSWORD, EARLIER, via="terminal")
    monkeypatch.setattr(sys, "stdin", Pipe(PASSWORD + "\n"))

    assert commands.set_portfolio_lock(Settings(), from_stdin=True) == 1

    assert lock(clean_ops) is None
    assert "must differ" in capsys.readouterr().err


def test_the_login_password_cannot_be_the_portfolio_password(
    clean_ops: Engine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with Session(clean_ops) as db:
        auth.set_portfolio_lock(db, PASSWORD, EARLIER, via="terminal")
    monkeypatch.setattr(sys, "stdin", Pipe(PASSWORD + "\n"))

    assert commands.set_password(Settings(), from_stdin=True) == 1

    assert credential(clean_ops) is None
    assert "must differ" in capsys.readouterr().err


def test_clearing_the_portfolio_lock_says_what_it_did(
    clean_ops: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    with Session(clean_ops) as db:
        auth.set_portfolio_lock(db, LOCK, EARLIER, via="terminal")

    assert commands.clear_portfolio_lock(Settings()) == 0
    assert lock(clean_ops) is None
    assert "Portfolio lock cleared." in capsys.readouterr().out

    assert commands.clear_portfolio_lock(Settings()) == 0
    assert "No portfolio lock was set" in capsys.readouterr().out


def test_the_cli_sets_a_piped_portfolio_password_reports_it_and_clears_it(
    clean_ops: Engine,
) -> None:
    def run(*args: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [CLI, "auth", *args],
            input=stdin,
            capture_output=True,
            text=True,
            check=False,
            timeout=host_limit(30),
        )

    assert run("set-password", "--from-stdin", stdin=PASSWORD + "\n").returncode == 0
    before = run("status")
    assert "No portfolio lock is set." in before.stdout
    assert "alphapulse auth set-portfolio-lock" in before.stdout

    assert run("set-portfolio-lock", "--password", LOCK).returncode == 2
    assert lock(clean_ops) is None

    piped = run("set-portfolio-lock", "--from-stdin", stdin=LOCK + "\n")
    assert piped.returncode == 0, piped.stderr
    assert LOCK not in piped.stdout + piped.stderr
    stored = lock(clean_ops)
    assert stored is not None
    assert auth.verify_password(LOCK, stored.password_hash)
    assert audit(clean_ops)[-1].after == {"replaced": False, "unlocks_ended": 0, "via": "stdin"}

    after = run("status")
    assert "Portfolio lock set" in after.stdout
    assert "Live unlocks: 0." in after.stdout

    assert run("clear-portfolio-lock").returncode == 0
    assert lock(clean_ops) is None
