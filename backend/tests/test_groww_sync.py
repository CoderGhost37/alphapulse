"""The Groww holdings sync, reconciliation against the lots, and what Holdings, the sell preview
and Connections show of it. Groww is a MockTransport and every holding is made up.
"""

import json
import logging
import stat
from collections.abc import Iterator
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx2
import pytest
from api_client import api_client
from conftest import FakeClock
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session
from test_groww_client import (
    API_KEY,
    JSON,
    SECRET,
    TOKEN,
    TOTP_SECRET,
    TOTP_TOKEN,
    FakeGroww,
    error_body,
    holding_row,
    holdings_body,
)
from upstox_listing import list_on_upstox

from alphapulse.api import create_app
from alphapulse.clock import IST
from alphapulse.groww.client import HOLDINGS_URL, LOGIN_URL, totp_code
from alphapulse.groww.sync import run_sync
from alphapulse.holdings.broker import Reconciliation, checks
from alphapulse.jobs.job import Job, JobContext
from alphapulse.jobs.registry import JOBS
from alphapulse.jobs.runner import Runner, RunResult
from alphapulse.ledger import accounts
from alphapulse.ledger import transactions as ledger
from alphapulse.models import (
    Account,
    AuditLog,
    HoldingSnapshot,
    Instrument,
    PriceBar,
    ProviderStatus,
    RawArtifact,
)
from alphapulse.models.enums import (
    AccountKind,
    AssetClass,
    JobStatus,
    LoginStatus,
    Source,
    Timeframe,
    TransactionType,
)
from alphapulse.raw_store import RawStore
from alphapulse.settings import Settings
from alphapulse.tax.preview import PreviewRefusedError, preview

# Friday 20 Nov 2026, the morning slot.
SLOT = datetime(2026, 11, 20, 8, 50, tzinfo=IST)
ALPHA = ("INE000A01011", "ALPHA")
BETA = ("INE000B01012", "BETA")
GAMMA = ("INE000C01013", "GAMMA")
DELTA = ("INE000D01014", "DELTA")
GOLD = ("INF000G01014", "TESTGOLD")
UNLISTED = ("INE999Z01019", "NOWHERE")


class Harness:
    def __init__(self, engine: Engine, tmp_path: Path) -> None:
        self.engine = engine
        key, secret = tmp_path / "groww_api_key", tmp_path / "groww_api_secret"
        key.write_text(f"{API_KEY}\n")
        secret.write_text(f"{SECRET}\n")
        self.key = key
        self.raw = tmp_path / "raw"
        self.settings = Settings(
            groww_api_key_file=key, groww_api_secret_file=secret, raw_data_dir=self.raw
        )
        self.groww = FakeGroww()
        with Session(engine) as session, session.begin():
            for isin, symbol in (ALPHA, BETA, GAMMA, DELTA, GOLD):
                list_on_upstox(session, isin, symbol, f"{symbol} Test Ltd")

    def answer(self, *rows: dict[str, object]) -> None:
        self.groww.holdings = lambda _: httpx2.Response(
            200, content=holdings_body(*rows), headers=JSON
        )

    def run(self, at: datetime = SLOT, settings: Settings | None = None) -> RunResult:
        def body(context: JobContext) -> int:
            return run_sync(
                context, settings or self.settings, transport=httpx2.MockTransport(self.groww)
            )

        job = JOBS["groww_holdings"]
        runner = Runner(self.engine, clock=FakeClock(at, step=timedelta(0)))
        return runner.run_now(Job(job.name, "test", job.schedule, body))

    def status(self) -> ProviderStatus:
        with Session(self.engine) as session:
            row = session.scalars(select(ProviderStatus)).one()
            session.expunge(row)
            return row

    def snapshots(self) -> dict[tuple[date, str], tuple[Decimal, Decimal | None]]:
        with Session(self.engine) as session:
            rows = session.execute(
                select(HoldingSnapshot, Instrument.isin).join(
                    Instrument, Instrument.id == HoldingSnapshot.instrument_id
                )
            )
            return {
                (row.as_of, isin): (row.quantity.normalize(), row.average_price)
                for row, isin in rows
            }

    def trade(self, isin: str, quantity: str, on: date = date(2026, 11, 2)) -> None:
        with Session(self.engine) as session, session.begin():
            account = session.scalars(select(Account)).first() or accounts.create_account(
                session, AccountKind.DEMAT, "Groww", "Main", now=SLOT
            )
            ledger.add_transaction(
                session,
                account.id,
                ledger.InstrumentRef(isin),
                ledger.Entry(
                    TransactionType.BUY,
                    on,
                    Decimal(quantity),
                    Decimal(100),
                    Decimal(0),
                    True,
                    None,
                ),
                now=SLOT,
            )

    def close(self, isin: str, price: str, on: date = date(2026, 11, 19)) -> None:
        with Session(self.engine) as session, session.begin():
            instrument = session.scalars(select(Instrument).where(Instrument.isin == isin)).one()
            value = Decimal(price)
            session.add(
                PriceBar(
                    instrument_id=instrument.id,
                    timeframe=Timeframe.DAY,
                    starts_at=datetime(on.year, on.month, on.day, tzinfo=IST),
                    open=value,
                    high=value,
                    low=value,
                    close=value,
                    volume=1,
                )
            )


@pytest.fixture
def harness(clean_ops: Engine, tmp_path: Path) -> Harness:
    return Harness(clean_ops, tmp_path)


def test_the_sync_runs_before_the_open_and_after_the_close_on_trading_days() -> None:
    job = JOBS["groww_holdings"]
    first = job.trigger.get_next_fire_time(None, SLOT - timedelta(minutes=1))
    second = job.trigger.get_next_fire_time(first, SLOT + timedelta(seconds=1))
    assert (first, second) == (SLOT, SLOT.replace(hour=16, minute=30))
    assert job.trading_days_only


def test_a_sync_writes_each_holding_for_the_ist_date(harness: Harness) -> None:
    harness.answer(
        holding_row(*ALPHA, 10.0, 101.25),
        holding_row(*BETA, 4.0, 2500.5),
    )
    result = harness.run()

    assert (result.status, result.rows_changed) == (JobStatus.SUCCEEDED, 2)
    assert harness.groww.sent() == [("POST", LOGIN_URL), ("GET", HOLDINGS_URL)]
    assert harness.snapshots() == {
        (SLOT.date(), ALPHA[0]): (Decimal(10), Decimal("101.25")),
        (SLOT.date(), BETA[0]): (Decimal(4), Decimal("2500.5")),
    }
    row = harness.status()
    assert (row.status, row.http_status, row.detail) == (LoginStatus.OK, 200, None)
    assert (row.synced_at, row.holdings, row.checked_at) == (SLOT, 2, SLOT)
    assert row.expires_at == datetime(2026, 11, 21, 6, 0, tzinfo=IST)


def test_the_first_sync_makes_the_groww_demat_and_audits_it_as_the_job(harness: Harness) -> None:
    harness.answer(holding_row(*ALPHA, 1.0, 10.0))
    harness.run()
    harness.run()
    with Session(harness.engine) as session:
        (account,) = session.scalars(select(Account))
        assert (account.kind, account.institution, account.number) == (
            AccountKind.DEMAT,
            "Groww",
            "Main",
        )
        (entry,) = session.scalars(select(AuditLog))
        assert (entry.action, entry.actor) == ("account_create", "groww_holdings")


def test_a_demat_kushagra_made_for_groww_is_used(harness: Harness) -> None:
    harness.trade(ALPHA[0], "1")
    harness.answer(holding_row(*ALPHA, 1.0, 10.0))
    harness.run()
    with Session(harness.engine) as session:
        assert session.scalars(select(Account.number)).all() == ["Main"]


def test_groww_answer_is_kept_as_a_raw_file_without_the_token(harness: Harness) -> None:
    harness.answer(holding_row(*ALPHA, 1.0, 10.0))
    harness.run()
    with Session(harness.engine) as session:
        (artifact,) = session.scalars(select(RawArtifact).where(RawArtifact.source == Source.GROWW))
        (snapshot,) = session.scalars(select(HoldingSnapshot))
        assert snapshot.raw_artifact_id == artifact.id
        assert artifact.name == "GET /v1/holdings/user"
    path = RawStore(harness.raw).path(artifact.sha256)
    assert b'"ALPHA"' in path.read_bytes()
    assert TOKEN.encode() not in path.read_bytes()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_the_token_and_secret_are_never_stored_or_logged(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    harness.answer(holding_row(*ALPHA, 1.0, 10.0))
    with caplog.at_level(logging.DEBUG):
        harness.run()
    with harness.engine.connect() as connection:
        dumped = "\n".join(
            str(row) for row in connection.exec_driver_sql("SELECT * FROM provider_status")
        ) + "\n".join(str(row) for row in connection.exec_driver_sql("SELECT * FROM job_run"))
    for secret in (TOKEN, API_KEY, SECRET):
        assert secret not in caplog.text
        assert secret not in dumped


def test_a_rerun_the_same_day_replaces_that_days_holdings(harness: Harness) -> None:
    harness.answer(holding_row(*ALPHA, 10.0, 100.0), holding_row(*BETA, 4.0, 50.0))
    harness.run()
    harness.answer(holding_row(*ALPHA, 12.0, 101.0))
    result = harness.run(SLOT.replace(hour=16, minute=30))

    assert result.status is JobStatus.SUCCEEDED
    assert harness.snapshots() == {(SLOT.date(), ALPHA[0]): (Decimal(12), Decimal("101.0"))}
    assert harness.status().holdings == 1


def test_a_later_day_keeps_the_earlier_days_holdings(harness: Harness) -> None:
    harness.answer(holding_row(*ALPHA, 10.0, 100.0))
    harness.run()
    harness.answer()
    harness.run(SLOT + timedelta(days=3))

    assert harness.snapshots() == {(SLOT.date(), ALPHA[0]): (Decimal(10), Decimal("100.0"))}
    row = harness.status()
    assert (row.synced_at, row.holdings) == (SLOT + timedelta(days=3), 0)
    with Session(harness.engine) as session:
        assert checks(session) == {}


def test_an_isin_neither_stored_nor_listed_is_reported_and_the_rest_written(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    harness.answer(holding_row(*ALPHA, 1.0, 10.0), holding_row(*UNLISTED, 2.0, 20.0))
    with caplog.at_level(logging.INFO, logger="alphapulse.groww.sync"):
        result = harness.run()

    assert (result.status, result.rows_changed) == (JobStatus.SUCCEEDED, 1)
    assert list(harness.snapshots()) == [(SLOT.date(), ALPHA[0])]
    row = harness.status()
    assert (row.status, row.holdings) == (LoginStatus.OK, 2)
    assert row.detail is not None
    assert row.detail.startswith("1 holding is not saved. NOWHERE (INE999Z01019): No instrument")
    (summary,) = [r for r in caplog.records if r.getMessage() == "Groww holdings synced"]
    assert summary.__dict__["unknown_isins"] == [UNLISTED[0]]
    assert summary.__dict__["snapshots_written"] == 1


def test_an_untracked_fund_unit_waits_for_its_class(harness: Harness) -> None:
    harness.answer(holding_row(*GOLD, 3.0, 55.0))
    harness.run()
    assert harness.snapshots() == {}
    detail = harness.status().detail
    assert detail is not None
    assert "Track it in Settings as a gold or silver ETF first." in detail


def test_a_tracked_gold_etf_keeps_its_class(harness: Harness) -> None:
    with Session(harness.engine) as session, session.begin():
        session.add(
            Instrument(
                isin=GOLD[0],
                symbol=GOLD[1],
                name="Test Gold ETF",
                asset_class=AssetClass.GOLD,
                tracked_at=SLOT,
            )
        )
    harness.answer(holding_row(*GOLD, 3.0, 55.0))
    harness.run()
    assert list(harness.snapshots()) == [(SLOT.date(), GOLD[0])]
    with Session(harness.engine) as session:
        assert session.scalar(select(Instrument.asset_class)) is AssetClass.GOLD


def test_a_refused_login_needs_approval_fails_the_run_and_keeps_the_last_sync(
    harness: Harness,
) -> None:
    harness.answer(holding_row(*ALPHA, 1.0, 10.0))
    harness.run()
    harness.groww.login = lambda _: httpx2.Response(400, content=error_body("Approve the key"))
    later = SLOT + timedelta(days=3)
    result = harness.run(later)

    assert result.status is JobStatus.FAILED
    assert result.error == (
        "GrowwSyncFailedError: Groww login needs_approval: Groww refused the login: Approve the key"
    )
    row = harness.status()
    assert (row.status, row.http_status, row.checked_at) == (LoginStatus.NEEDS_APPROVAL, 400, later)
    assert (row.expires_at, row.synced_at, row.holdings) == (None, SLOT, 1)
    assert harness.groww.sent()[-1] == ("POST", LOGIN_URL)
    assert list(harness.snapshots()) == [(SLOT.date(), ALPHA[0])]


def test_a_redirect_at_login_fails_the_run_and_is_recorded(harness: Harness) -> None:
    harness.groww.login = lambda _: httpx2.Response(302, headers={"Location": "https://x.test/"})
    result = harness.run()

    assert result.status is JobStatus.FAILED
    row = harness.status()
    assert (row.status, row.http_status) == (LoginStatus.UNCONFIRMED, None)
    assert row.detail is not None
    assert "never follows a redirect" in row.detail


def test_a_token_with_a_control_character_is_never_kept_or_sent(harness: Harness) -> None:
    body = b'{"token": "\\u0000' + TOKEN.encode() + b'", "expiry": "2026-11-21T06:00:00"}'
    harness.groww.login = lambda _: httpx2.Response(200, content=body, headers=JSON)
    result = harness.run()

    assert result.status is JobStatus.FAILED
    assert harness.groww.sent() == [("POST", LOGIN_URL)]
    row = harness.status()
    assert row.status is LoginStatus.UNCONFIRMED
    assert TOKEN not in (row.detail or "")
    assert TOKEN not in (result.error or "")


OPAQUE_KEY = "opaqueApiKey-0123456789abcdef"  # gitleaks:allow
OPAQUE_TOKEN = "opaqueAccessToken-0123456789abcdef"  # gitleaks:allow


@pytest.mark.parametrize("expiry", [OPAQUE_TOKEN, "x" * 600])
def test_an_unreadable_expiry_is_recorded_without_quoting_it(harness: Harness, expiry: str) -> None:
    body = json.dumps({"token": OPAQUE_TOKEN, "expiry": expiry}).encode()
    harness.groww.login = lambda _: httpx2.Response(200, content=body, headers=JSON)
    result = harness.run()

    assert result.status is JobStatus.FAILED
    assert harness.groww.sent() == [("POST", LOGIN_URL)]
    row = harness.status()
    assert (row.status, row.http_status) == (LoginStatus.UNCONFIRMED, 200)
    assert row.detail is not None
    assert "the expiry is not an ISO time" in row.detail
    assert expiry not in row.detail
    assert expiry not in (result.error or "")


def test_groww_echoing_an_opaque_key_or_secret_is_not_recorded(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    harness.key.write_text(f"{OPAQUE_KEY}\n")
    harness.groww.login = lambda _: httpx2.Response(
        401, content=error_body(f"Invalid key {OPAQUE_KEY} or secret {SECRET}")
    )
    with caplog.at_level(logging.DEBUG):
        result = harness.run()

    assert result.status is JobStatus.FAILED
    row = harness.status()
    assert (row.status, row.http_status) == (LoginStatus.REJECTED, 401)
    for secret in (OPAQUE_KEY, SECRET):
        assert secret not in (row.detail or "")
        assert secret not in (result.error or "")
        assert secret not in caplog.text


def test_a_secret_echoed_across_the_detail_cut_is_not_recorded(harness: Harness) -> None:
    harness.key.write_text(f"{OPAQUE_KEY}\n")
    padding = "p" * 336  # puts the key across the 400-character cut of the detail
    harness.groww.login = lambda _: httpx2.Response(
        401, content=error_body(f"{padding} {OPAQUE_KEY}")
    )
    result = harness.run()

    row = harness.status()
    assert row.status is LoginStatus.REJECTED
    for text in (row.detail or "", result.error or ""):
        assert OPAQUE_KEY[:9] not in text


@pytest.mark.parametrize("said", ["Bearer {}", "api_key={}", "token: {}"])
def test_a_punctuated_secret_after_a_known_word_is_not_recorded(
    harness: Harness, said: str
) -> None:
    key = "ab12:opaqueApiKeyTail,mnbvcxz;lkjhgfdsa&poiuytrewq"  # gitleaks:allow
    harness.key.write_text(f"{key}\n")
    harness.groww.login = lambda _: httpx2.Response(401, content=error_body(said.format(key)))
    result = harness.run()

    row = harness.status()
    assert row.status is LoginStatus.REJECTED
    for text in (row.detail or "", result.error or ""):
        assert "opaqueApiKeyTail" not in text
        assert "poiuytrewq" not in text


def test_groww_echoing_an_opaque_token_on_holdings_is_not_recorded(harness: Harness) -> None:
    harness.groww.login = lambda _: httpx2.Response(
        200,
        content=json.dumps({"token": OPAQUE_TOKEN, "expiry": "2026-11-21T06:00:00"}).encode(),
        headers=JSON,
    )
    harness.groww.holdings = lambda _: httpx2.Response(
        403, content=error_body(f"Token {OPAQUE_TOKEN} is not allowed")
    )
    result = harness.run()

    assert result.status is JobStatus.FAILED
    row = harness.status()
    assert (row.status, row.http_status) == (LoginStatus.REJECTED, 403)
    assert OPAQUE_TOKEN not in (row.detail or "")
    assert OPAQUE_TOKEN not in (result.error or "")


def test_groww_off_records_why_and_sends_nothing(harness: Harness) -> None:
    result = harness.run(settings=Settings(raw_data_dir=harness.raw))

    assert (result.status, result.rows_changed) == (JobStatus.SUCCEEDED, 0)
    assert harness.groww.requests == []
    row = harness.status()
    assert (row.status, row.http_status) == (LoginStatus.MISSING, None)
    assert row.detail == (
        "Neither GROWW_TOTP_TOKEN_FILE and GROWW_TOTP_SECRET_FILE nor GROWW_API_KEY_FILE and "
        "GROWW_API_SECRET_FILE are set, so Groww is off."
    )


def totp_settings(harness: Harness, tmp_path: Path, secret: str = TOTP_SECRET) -> Settings:
    token_file, secret_file = tmp_path / "groww_totp_token", tmp_path / "groww_totp_secret"
    token_file.write_text(f"{TOTP_TOKEN}\n")
    secret_file.write_text(f"{secret}\n")
    return harness.settings.model_copy(
        update={"groww_totp_token_file": token_file, "groww_totp_secret_file": secret_file}
    )


def test_the_totp_key_logs_in_when_both_keys_are_set(harness: Harness, tmp_path: Path) -> None:
    harness.answer(holding_row(*ALPHA, 1.0, 10.0))
    result = harness.run(settings=totp_settings(harness, tmp_path))

    assert (result.status, result.rows_changed) == (JobStatus.SUCCEEDED, 1)
    login = harness.groww.requests[0]
    assert login.headers["Authorization"] == f"Bearer {TOTP_TOKEN}"
    assert json.loads(login.content) == {"key_type": "totp", "totp": totp_code(TOTP_SECRET, SLOT)}
    assert harness.status().status is LoginStatus.OK


def test_a_refused_totp_login_never_stores_the_code_groww_echoes(
    harness: Harness, tmp_path: Path
) -> None:
    code = totp_code(TOTP_SECRET, SLOT)
    harness.groww.login = lambda _: httpx2.Response(
        # No word beside the code that a shape rule would catch: only the literal scrub can.
        400,
        content=error_body(f"{code} for {TOTP_SECRET} is not valid"),
    )
    result = harness.run(settings=totp_settings(harness, tmp_path))

    assert result.status is JobStatus.FAILED
    row = harness.status()
    assert (row.status, row.http_status) == (LoginStatus.REJECTED, 400)
    for secret in (code, TOTP_SECRET):
        assert secret not in (row.detail or "")
        assert secret not in (result.error or "")


def test_a_totp_secret_that_is_not_base32_fails_without_a_request(
    harness: Harness, tmp_path: Path
) -> None:
    settings = totp_settings(harness, tmp_path, "not-base32!")
    result = harness.run(settings=settings)

    assert result.status is JobStatus.FAILED
    assert harness.groww.requests == []
    row = harness.status()
    assert row.status is LoginStatus.UNREADABLE
    assert row.detail == (
        f"{settings.groww_totp_secret_file} must hold the base32 TOTP secret Groww showed "
        "with the token."
    )


def test_a_totp_token_without_its_secret_fails_rather_than_use_the_approval_key(
    harness: Harness, tmp_path: Path
) -> None:
    settings = totp_settings(harness, tmp_path).model_copy(update={"groww_totp_secret_file": None})
    result = harness.run(settings=settings)

    assert result.status is JobStatus.FAILED
    assert harness.groww.requests == []
    row = harness.status()
    assert (row.status, row.detail) == (
        LoginStatus.MISSING,
        "GROWW_TOTP_SECRET_FILE is not set.",
    )


@pytest.mark.parametrize(
    ("change", "status", "said"),
    [
        (lambda path: path.unlink(), LoginStatus.MISSING, "There is no file at"),
        (lambda path: path.write_text("\n"), LoginStatus.UNREADABLE, "is empty."),
        (
            lambda path: path.write_text("KEY\nSECOND LINE\n"),
            LoginStatus.UNREADABLE,
            "must hold one ASCII value.",
        ),
        (
            lambda path: path.write_bytes(b"\x00KEY\n"),
            LoginStatus.UNREADABLE,
            "must hold one ASCII value.",
        ),
        (
            lambda path: path.write_bytes(b"\xef\xbb\xbfKEY\n"),
            LoginStatus.UNREADABLE,
            "must hold one ASCII value.",
        ),
    ],
)
def test_a_missing_or_empty_key_file_fails_without_a_request(
    harness: Harness, change: object, status: LoginStatus, said: str
) -> None:
    change(harness.key)  # type: ignore[operator]
    result = harness.run()

    assert result.status is JobStatus.FAILED
    assert harness.groww.requests == []
    row = harness.status()
    assert row.status is status
    assert row.detail is not None
    assert said in row.detail


def test_reconciliation_compares_open_lots_with_groww_quantity(harness: Harness) -> None:
    harness.trade(ALPHA[0], "10")
    harness.trade(BETA[0], "5")
    harness.trade(GAMMA[0], "2")
    harness.answer(
        holding_row(*ALPHA, 10.0, 100.0),
        holding_row(*BETA, 7.0, 100.0),
        holding_row(*DELTA, 3.0, 100.0),
    )
    harness.run()

    with Session(harness.engine) as session:
        ids = {row.isin: row.id for row in session.scalars(select(Instrument))}
        found = checks(session)
    assert {isin: found[ids[isin]].status for isin in ids} == {
        ALPHA[0]: Reconciliation.RECONCILED,
        BETA[0]: Reconciliation.UNRECONCILED,
        # Held in the lots, and Groww no longer lists it.
        GAMMA[0]: Reconciliation.UNRECONCILED,
        DELTA[0]: Reconciliation.NO_LOTS,
    }
    assert (found[ids[BETA[0]]].reported, found[ids[BETA[0]]].held) == (Decimal(7), Decimal(5))
    assert (found[ids[GAMMA[0]]].reported, found[ids[GAMMA[0]]].held) == (Decimal(0), Decimal(2))


def test_a_sell_preview_is_off_for_an_unreconciled_holding(harness: Harness) -> None:
    harness.trade(ALPHA[0], "10")
    harness.trade(BETA[0], "5")
    harness.close(ALPHA[0], "120")
    harness.close(BETA[0], "120")
    harness.answer(holding_row(*ALPHA, 10.0, 100.0), holding_row(*BETA, 7.0, 100.0))
    harness.run()

    with Session(harness.engine) as session:
        account = session.scalars(select(Account)).one()

        def sell(isin: str) -> object:
            return preview(
                session,
                account_id=account.id,
                target_key=isin,
                quantity=Decimal(1),
                sale_date=None,
                price=None,
                now=SLOT,
            )

        assert sell(ALPHA[0])
        with pytest.raises(PreviewRefusedError, match="Groww reported 7 units on 20 Nov 2026"):
            sell(BETA[0])


@pytest.fixture
def client(harness: Harness) -> Iterator[TestClient]:
    with api_client(create_app(Settings(), clock=lambda: SLOT + timedelta(hours=1))) as client:
        yield client


def test_holdings_show_groww_holdings_without_lots_and_reconcile_the_rest(
    harness: Harness, client: TestClient
) -> None:
    harness.trade(ALPHA[0], "10")
    harness.answer(
        holding_row(*ALPHA, 9.0, 100.0),
        holding_row(*BETA, 4.0, 2500.5),
        holding_row(*GAMMA, 2.0, 30.0),
    )
    harness.run()
    harness.close(BETA[0], "2600")

    response = client.get("/api/holdings")
    assert response.status_code == 200
    (group,) = response.json()["accounts"]
    (alpha,) = group["holdings"]
    assert alpha["reconciliation"] == {
        "status": "unreconciled",
        "broker_quantity": "9",
        "lots_quantity": "10",
        "as_of": "2026-11-20",
    }
    beta, gamma = group["without_lots"]
    assert beta == {
        "key": BETA[0],
        "isin": BETA[0],
        "symbol": "BETA",
        "name": "BETA Test Ltd",
        "asset_class": "equity",
        "quantity": "4",
        "average_price": "2500.50000000",
        "price": {"kind": "close", "value": "2600.00000000", "day": "2026-11-19", "stale": None},
        "missing_price": None,
        "value": "10400.0000",
        "reconciliation": {
            "status": "no_lots",
            "broker_quantity": "4",
            "lots_quantity": None,
            "as_of": "2026-11-20",
        },
    }
    assert (gamma["symbol"], gamma["value"]) == ("GAMMA", None)
    assert gamma["missing_price"].startswith("No daily bar is stored for GAMMA.")
    totals = response.json()["totals"]
    assert (
        totals["without_lots"],
        totals["without_lots_value"],
        totals["without_lots_unpriced"],
    ) == (2, "10400.0000", 1)


def test_holdings_before_any_sync_carry_no_reconciliation(
    harness: Harness, client: TestClient
) -> None:
    harness.trade(ALPHA[0], "10")
    (group,) = client.get("/api/holdings").json()["accounts"]
    assert group["holdings"][0]["reconciliation"] is None
    assert group["without_lots"] == []


def test_connections_show_groww_from_its_latest_sync(harness: Harness, client: TestClient) -> None:
    def groww() -> dict[str, object]:
        listed = client.get("/api/connections").json()["connections"]
        return next(entry for entry in listed if entry["provider"] == "groww")

    assert (groww()["state"], groww()["check_job"]) == ("never_checked", "groww_holdings")
    harness.answer(holding_row(*ALPHA, 1.0, 10.0), holding_row(*BETA, 1.0, 10.0))
    harness.run()
    assert groww() == {
        "provider": "groww",
        "state": "ok",
        "checked_at": "2026-11-20T08:50:00+05:30",
        "expires_at": "2026-11-21T06:00:00+05:30",
        "days_left": 1,
        "http_status": 200,
        "detail": None,
        "check_job": "groww_holdings",
        "synced_at": "2026-11-20T08:50:00+05:30",
        "holdings": 2,
    }
    harness.groww.login = lambda _: httpx2.Response(403, content=b"no")
    harness.run(SLOT + timedelta(hours=8))
    after = groww()
    assert (after["state"], after["http_status"], after["holdings"]) == ("rejected", 403, 2)
    assert after["synced_at"] == "2026-11-20T08:50:00+05:30"
