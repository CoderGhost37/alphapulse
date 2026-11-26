import os
import subprocess
from datetime import date
from pathlib import Path

import httpx2
import pytest
from conftest import host_limit
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session
from test_cli import CLI
from test_universe_import import BSE, FILE, run
from test_upstox_catalogue import catalogue_file
from test_upstox_client import NOW, fake_jwt, status_body

from alphapulse.commands import upstox_check
from alphapulse.models import Instrument
from alphapulse.raw_store import RawStore
from alphapulse.settings import Settings
from alphapulse.upstox import InstrumentsFile
from alphapulse.upstox.catalogue import sync_instruments


def answer(request: httpx2.Request) -> httpx2.Response:
    return httpx2.Response(
        200, content=status_body("CLOSED"), headers={"Content-Type": "application/json"}
    )


def test_a_valid_login_and_a_synced_catalogue_pass(
    clean_ops: Engine, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = RawStore(tmp_path)
    with Session(clean_ops) as session:
        run(session, store, FILE, date(2026, 11, 17))
        listed = [isin for isin in session.scalars(select(Instrument.isin)) if isin != BSE]
        sync_instruments(session, store, InstrumentsFile(catalogue_file(listed), None), NOW)
        session.commit()
    login = tmp_path / "upstox_analytics_token"
    login.write_text(fake_jwt(NOW.replace(year=2027, month=9, day=2, hour=22)))

    code = upstox_check(
        Settings(upstox_analytics_token_file=login),
        transport=httpx2.MockTransport(answer),
        clock=lambda: NOW,
    )

    assert capsys.readouterr().out == (
        "Upstox login valid until 03 Sep 2027 (287 days). NSE is CLOSED.\n"
        "Catalogue: 6,000 NSE listings and 2 indices. 499 of 500 NIFTY 500 members listed.\n"
    )
    assert code == 0


def test_no_login_and_no_catalogue_fail_without_reaching_upstox(clean_ops: Engine) -> None:
    env = {k: v for k, v in os.environ.items() if k != "UPSTOX_ANALYTICS_TOKEN_FILE"}
    result = subprocess.run(
        [CLI, "upstox", "check"], capture_output=True, text=True, timeout=host_limit(30), env=env
    )
    assert result.returncode == 1
    assert result.stdout == (
        "Upstox login not usable: UPSTOX_ANALYTICS_TOKEN_FILE is not set\n"
        "Catalogue: empty. Run `alphapulse job run upstox_instruments`.\n"
    )
