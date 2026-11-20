import json
import logging
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

import httpx2
import pytest
from conftest import FakeClock
from fundamental_fakes import (
    ACTIONS,
    HOLDINGS,
    FakeFundamentals,
    Holdings,
    Lines,
    StatementKey,
    statement,
)
from sqlalchemy import Engine, func, insert, select
from sqlalchemy.orm import Session
from test_upstox_client import fake_jwt

from alphapulse.clock import IST
from alphapulse.jobs.job import Job, JobContext
from alphapulse.jobs.registry import JOBS
from alphapulse.jobs.runner import Runner, RunResult
from alphapulse.models import (
    FundamentalSnapshot,
    Instrument,
    ListedActionSnapshot,
    PerShareSnapshot,
    RawArtifact,
    ShareholdingSnapshot,
    UpstoxInstrument,
)
from alphapulse.models.enums import (
    FundamentalLine,
    Holder,
    JobStatus,
    ListedAction,
    PeriodKind,
    PerShareLine,
    Source,
    Statement,
    StatementBasis,
    UpstoxSegment,
)
from alphapulse.raw_store import RawStore
from alphapulse.settings import Settings
from alphapulse.universe.importer import NIFTY_500, import_constituents
from alphapulse.upstox import open_client
from alphapulse.upstox.fundamentals import REFRESH_WEEKS, refresh_all
from alphapulse.upstox.limiter import UPSTOX_WINDOWS, RateLimiter
from alphapulse.upstox.statements import LINE_ITEMS

RELIANCE = "INE002A01018"
BANK = "INE040A01034"
HYUNDAI = "INE0V6F01027"
STANDALONE_ONLY = "INE467B01029"
NO_ACCOUNTS = "INE0BV301023"
NOT_ON_UPSTOX = "INE118H01025"
ON_UPSTOX = (RELIANCE, BANK, HYUNDAI, STANDALONE_ONLY, NO_ACCOUNTS)
CONSTITUENTS = b"Company Name,Industry,Symbol,Series,ISIN Code\n" + b"".join(
    f"Company {isin},Capital Goods,S{n},EQ,{isin}\n".encode()
    for n, isin in enumerate((*ON_UPSTOX, NOT_ON_UPSTOX))
)
SUNDAY = datetime(2026, 11, 22, 6, 30, tzinfo=IST)
FIXTURES = Path(__file__).parent / "fixtures" / "upstox"

INCOME, BALANCE_SHEET, CASH_FLOW = Statement.INCOME, Statement.BALANCE_SHEET, Statement.CASH_FLOW
CONSOLIDATED, STANDALONE = StatementBasis.CONSOLIDATED, StatementBasis.STANDALONE
QUARTERLY, YEARLY = PeriodKind.QUARTERLY, PeriodKind.YEARLY
Line = FundamentalLine
REVENUE, OPERATING, NET = Line.REVENUE, Line.OPERATING_PROFIT, Line.NET_PROFIT
SEP_2026, MAR_2026 = date(2026, 9, 1), date(2026, 3, 1)

QUARTERS = {
    "Sep 2026": ("336394", "58012.5", "21350"),
    "Jun 2026": ("316018", "55020", "-120.75"),
    "Mar 2026": ("300100", "50001", "19000"),
    "Dec 2025": ("290000", "49000", "18500"),
}
YEARS = {
    "Mar 2026": ("1200000", "200000", "80000"),
    "Mar 2025": ("1100000", "190000", "75000"),
}
RELIANCE_YEAR: Lines = {
    **statement(YEARS),
    Line.PROFIT_BEFORE_TAX: {"Mar 2026": "123162", "Mar 2025": "106017"},
    PerShareLine.EPS_BASIC: {"Mar 2026": "59.69", "Mar 2025": "51.47"},
    PerShareLine.EPS_DILUTED: {"Mar 2026": "59.69", "Mar 2025": "51.46"},
}
RELIANCE_BALANCE_SHEET: Lines = {
    Line.TOTAL_ASSET: {"Mar 2026": "2178140", "Mar 2025": "1950121"},
    Line.TOTAL_LIABILITY: {"Mar 2026": "1092274", "Mar 2025": "940495"},
    Line.TOTAL_ASSETS: {"Mar 2026": "2178140", "Mar 2025": "1950121"},
    Line.EQUITY_CAPITAL: {"Mar 2026": "1085866", "Mar 2025": "1009626"},
}
RELIANCE_CASH_FLOW: Lines = {
    Line.OPERATING: {"Mar 2026": "192113"},
    Line.CASH_FLOW_FROM_OPERATIONS: {"Mar 2026": "192113.38"},
    Line.PROFIT_BEFORE_TAX: {"Mar 2026": "123162.5"},
}
RELIANCE_HOLDINGS: Holdings = {
    Holder.PROMOTERS: {"Sep 2026": "50.44", "Jun 2026": "50.48"},
    Holder.FII: {"Sep 2026": "16.67", "Jun 2026": "17.2"},
}


SYNTHETIC: dict[StatementKey, Lines] = {
    (RELIANCE, INCOME, CONSOLIDATED, QUARTERLY): statement(QUARTERS),
    (RELIANCE, INCOME, CONSOLIDATED, YEARLY): RELIANCE_YEAR,
    (RELIANCE, BALANCE_SHEET, CONSOLIDATED, YEARLY): RELIANCE_BALANCE_SHEET,
    (RELIANCE, CASH_FLOW, CONSOLIDATED, YEARLY): RELIANCE_CASH_FLOW,
    # Standalone accounts too, which are never read while consolidated ones are current.
    (RELIANCE, INCOME, STANDALONE, QUARTERLY): statement({"Sep 2026": ("1", "1", "1")}),
    (BANK, INCOME, CONSOLIDATED, QUARTERLY): statement({"Sep 2026": ("125000", "30000", "19000")}),
    (HYUNDAI, INCOME, CONSOLIDATED, QUARTERLY): statement({"Sep 2026": ("17000", "2000", "1300")}),
    (STANDALONE_ONLY, INCOME, STANDALONE, QUARTERLY): statement({"Jun 2025": ("900", "90", "9")}),
    (STANDALONE_ONLY, INCOME, STANDALONE, YEARLY): statement({"Mar 2025": ("3600", "360", "36")}),
}


def statements() -> dict[StatementKey, Lines | bytes]:
    """The synthetic statements, and a bank's yearly ones as Upstox sent them."""
    return {
        **SYNTHETIC,
        (BANK, INCOME, CONSOLIDATED, YEARLY): (
            FIXTURES / "income-statement-hdfcbank-consolidated-yearly.json"
        ).read_bytes(),
        (BANK, BALANCE_SHEET, CONSOLIDATED, YEARLY): (
            FIXTURES / "balance-sheet-hdfcbank-consolidated-yearly.json"
        ).read_bytes(),
    }


def holdings() -> dict[str, Holdings | bytes]:
    return {
        RELIANCE: RELIANCE_HOLDINGS,
        BANK: (FIXTURES / "share-holdings-hdfcbank.json").read_bytes(),
    }


def actions() -> dict[str, bytes]:
    return {
        RELIANCE: (FIXTURES / "corporate-actions-cams.json").read_bytes(),
        BANK: (FIXTURES / "corporate-actions-hdfcamc.json").read_bytes(),
    }


Stored = dict[
    tuple[Statement, StatementBasis, PeriodKind, date, Line], list[tuple[datetime, Decimal]]
]
PerShare = dict[tuple[StatementBasis, date, PerShareLine], list[tuple[datetime, Decimal]]]
Held = dict[tuple[date, Holder], list[tuple[datetime, Decimal]]]


class Harness:
    def __init__(self, engine: Engine, tmp_path: Path) -> None:
        self.engine = engine
        self.store = RawStore(tmp_path / "raw")
        self.upstox = FakeFundamentals(statements(), holdings(), actions())
        self.sleeps: list[float] = []
        self.login = tmp_path / "upstox_analytics_token"
        self.login.write_text(fake_jwt(SUNDAY + timedelta(days=400)))
        with Session(engine) as session, session.begin():
            import_constituents(
                session,
                self.store,
                index_code=NIFTY_500,
                as_of=date(2026, 9, 30),
                file_name="ind_nifty500list.csv",
                content=CONSTITUENTS,
                now=SUNDAY,
            )
            artifact = self.store.put(
                session,
                source=Source.UPSTOX,
                name="catalogue",
                content=b"{}",
                content_type="application/x-ndjson",
                fetched_at=SUNDAY,
            )
            session.execute(
                insert(UpstoxInstrument),
                [
                    {
                        "instrument_key": f"NSE_EQ|{isin}",
                        "segment": UpstoxSegment.NSE_EQ,
                        "isin": isin,
                        "trading_symbol": isin,
                        "name": isin,
                        "series": "EQ",
                        "security_type": None,
                        "first_seen_on": SUNDAY.date(),
                        "raw_artifact_id": artifact.id,
                    }
                    for isin in ON_UPSTOX
                ],
            )

    def run(self, at: datetime) -> RunResult:
        def body(context: JobContext) -> int:
            settings = Settings(upstox_analytics_token_file=self.login)
            limiter = RateLimiter(UPSTOX_WINDOWS, clock=lambda: at, sleep=self.sleeps.append)
            with open_client(
                settings,
                transport=httpx2.MockTransport(self.upstox),
                limiter=limiter,
                clock=lambda: at,
            ) as client:
                return refresh_all(context, client, self.store)

        self.upstox.requests.clear()
        self.sleeps.clear()
        job = JOBS["fundamentals"]
        clock = FakeClock(at, step=timedelta(0))
        return Runner(self.engine, clock=clock).run_now(Job(job.name, "test", job.schedule, body))

    def instrument_id(self, isin: str) -> int:
        with Session(self.engine) as session:
            found = session.scalar(select(Instrument.id).where(Instrument.isin == isin))
        assert found is not None
        return found

    def stored(self, isin: str) -> Stored:
        found: Stored = {}
        for r in self._rows(FundamentalSnapshot, isin):
            key = r.statement, r.basis, r.period_kind, r.period_month, r.line
            found.setdefault(key, []).append((r.known_from, r.value))
        return found

    def per_share(self, isin: str) -> PerShare:
        found: PerShare = {}
        for r in self._rows(PerShareSnapshot, isin):
            found.setdefault((r.basis, r.period_month, r.line), []).append((r.known_from, r.rupees))
        return found

    def actions(self, isin: str) -> list[tuple[ListedAction, date, datetime, Decimal | None]]:
        return [
            (r.kind, r.ex_date, r.known_from, r.rupees)
            for r in self._rows(ListedActionSnapshot, isin)
        ]

    def holdings(self, isin: str) -> Held:
        found: Held = {}
        for r in self._rows(ShareholdingSnapshot, isin):
            found.setdefault((r.period_month, r.holder), []).append((r.known_from, r.percent))
        return found

    def _rows[
        T: (FundamentalSnapshot, PerShareSnapshot, ShareholdingSnapshot, ListedActionSnapshot)
    ](self, table: type[T], isin: str) -> list[T]:
        with Session(self.engine, expire_on_commit=False) as session:
            return list(
                session.scalars(
                    select(table)
                    .join(Instrument, Instrument.id == table.instrument_id)
                    .where(Instrument.isin == isin)
                    .order_by(table.known_from)
                )
            )

    def artifacts(self) -> int:
        with Session(self.engine) as session:
            return session.scalar(select(func.count()).select_from(RawArtifact)) or 0


MONTHS = {"Mar": 3, "Jun": 6, "Sep": 9, "Dec": 12}


def month_of(label: str) -> date:
    return date(int(label[4:]), MONTHS[label[:3]], 1)


def as_stored(
    statement_: Statement, basis: StatementBasis, kind: PeriodKind, lines: Lines, known: datetime
) -> Stored:
    return {
        (statement_, basis, kind, month_of(label), line): [(known, Decimal(value))]
        for line, values in lines.items()
        if isinstance(line, FundamentalLine)
        for label, value in values.items()
    }


def summary(caplog: pytest.LogCaptureFixture) -> dict[str, object]:
    (record,) = [r for r in caplog.records if r.getMessage() == "fundamentals stored"]
    return vars(record)


def sunday(after: datetime, instrument_id: int, *, in_slot: bool) -> datetime:
    """The first Sunday from `after` that is or is not the instrument's refresh week."""
    day = after
    while (
        day.weekday() != 6
        or ((day.date().toordinal() // 7 + instrument_id) % REFRESH_WEEKS == 0) != in_slot
    ):
        day += timedelta(days=1)
    return day


@pytest.fixture
def harness(clean_ops: Engine, tmp_path: Path) -> Harness:
    return Harness(clean_ops, tmp_path)


def test_each_member_keeps_its_consolidated_statements_or_else_its_standalone_ones(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="alphapulse.upstox.fundamentals"):
        result = harness.run(SUNDAY)

    assert result.status is JobStatus.SUCCEEDED

    def expected(isin: str, basis: StatementBasis) -> Stored:
        found: Stored = {}
        for (held_isin, statement_, held_basis, kind), lines in SYNTHETIC.items():
            if (held_isin, held_basis) == (isin, basis):
                found |= as_stored(statement_, basis, kind, lines, SUNDAY)
        return found

    assert harness.stored(RELIANCE) == expected(RELIANCE, CONSOLIDATED)
    assert harness.stored(HYUNDAI) == expected(HYUNDAI, CONSOLIDATED)
    assert harness.stored(STANDALONE_ONLY) == expected(STANDALONE_ONLY, STANDALONE)
    assert harness.stored(NO_ACCOUNTS) == {}
    assert harness.stored(NOT_ON_UPSTOX) == {}

    asked = harness.upstox.asked()
    assert (RELIANCE, INCOME, STANDALONE, QUARTERLY) not in asked
    assert (HYUNDAI, CASH_FLOW, STANDALONE, YEARLY) in asked
    assert {key for key in asked if key[0] == NO_ACCOUNTS} == {
        (NO_ACCOUNTS, statement_, basis, kind)
        for statement_ in Statement
        for basis in StatementBasis
        for kind in PeriodKind
        if kind is YEARLY or statement_ is INCOME
    } | {(NO_ACCOUNTS, HOLDINGS), (NO_ACCOUNTS, ACTIONS)}
    assert not any(key[0] == NOT_ON_UPSTOX for key in asked)
    logged = summary(caplog)
    assert {
        field: logged[field]
        for field in (
            "members",
            "with_data",
            "standalone",
            "empty",
            "yearly_read",
            "holdings_read",
            "actions_read",
            "not_on_upstox",
            "skipped_names",
        )
    } == {
        "members": 5,
        "with_data": 4,
        "standalone": 1,
        "empty": 1,
        "yearly_read": 5,
        "holdings_read": 5,
        "actions_read": 5,
        "not_on_upstox": 1,
        "skipped_names": [],
    }
    assert (logged["rows"], logged["restated"]) == (result.rows_changed, 0)
    assert logged["requests"] == len(asked)


def test_a_full_run_is_paced_by_one_bucket_for_every_fundamentals_route(
    harness: Harness,
) -> None:
    result = harness.run(SUNDAY)
    assert result.status is JobStatus.SUCCEEDED
    asked = len(harness.upstox.asked())
    per_second = UPSTOX_WINDOWS[0].capacity
    assert asked > per_second
    assert len(harness.sleeps) == asked - per_second


def test_balance_sheet_and_cash_flow_lines_are_kept_by_statement_and_eps_in_rupees(
    harness: Harness,
) -> None:
    harness.run(SUNDAY)
    stored = harness.stored(RELIANCE)
    assert stored[(BALANCE_SHEET, CONSOLIDATED, YEARLY, MAR_2026, Line.EQUITY_CAPITAL)] == [
        (SUNDAY, Decimal(1085866))
    ]
    pbt = {
        statement_: values[0][1]
        for (statement_, _, _, month, line), values in stored.items()
        if line == Line.PROFIT_BEFORE_TAX and month == MAR_2026
    }
    assert pbt == {INCOME: Decimal(123162), CASH_FLOW: Decimal("123162.5")}
    cash = {
        line: values[0][1]
        for (statement_, _, _, month, line), values in stored.items()
        if statement_ is CASH_FLOW and line in (Line.OPERATING, Line.CASH_FLOW_FROM_OPERATIONS)
    }
    assert cash == {
        Line.OPERATING: Decimal(192113),
        Line.CASH_FLOW_FROM_OPERATIONS: Decimal("192113.38"),
    }
    assert not any(isinstance(line, PerShareLine) for *_, line in stored)
    assert harness.per_share(RELIANCE) == {
        (CONSOLIDATED, month_of(label), line): [(SUNDAY, Decimal(value))]
        for line in PerShareLine
        for label, value in RELIANCE_YEAR[line].items()
    }


def test_a_banks_statements_keep_the_fewer_lines_it_has(harness: Harness) -> None:
    harness.run(SUNDAY)
    stored = harness.stored(BANK)
    balance = {
        line: values[0][1]
        for (statement_, _, _, month, line), values in stored.items()
        if statement_ is BALANCE_SHEET and month == MAR_2026
    }
    assert balance == {
        Line.TOTAL_ASSET: Decimal("4908040.84"),
        Line.TOTAL_LIABILITY: Decimal("4299596.41"),
        Line.TOTAL_ASSETS: Decimal("4908040.84"),
        Line.EQUITY_CAPITAL: Decimal("608444.43"),
        Line.TOTAL_EQUITY_AND_LIABILITIES: Decimal("4908040.84"),
    }
    income = {line for (s, _, kind, _, line) in stored if s is INCOME and kind is YEARLY}
    assert Line.REVENUE_FROM_OPERATIONS not in income
    assert Line.PROFIT_AFTER_TAX in income
    assert harness.per_share(BANK)[(CONSOLIDATED, MAR_2026, PerShareLine.EPS_BASIC)] == [
        (SUNDAY, Decimal("49.5"))
    ]
    assert harness.holdings(BANK)[(SEP_2026, Holder.PROMOTERS)] == [(SUNDAY, Decimal(0))]


def test_shareholding_is_kept_by_quarter_and_a_revised_percent_adds_a_row(
    harness: Harness,
) -> None:
    harness.run(SUNDAY)
    assert harness.holdings(RELIANCE) == {
        (month_of(label), holder): [(SUNDAY, Decimal(value))]
        for holder, values in RELIANCE_HOLDINGS.items()
        for label, value in values.items()
    }

    harness.upstox.holdings[RELIANCE] = {
        Holder.PROMOTERS: {"Dec 2026": "50.5", "Sep 2026": "50.45", "Jun 2026": "50.48"},
        Holder.FII: {"Dec 2026": "16.1", "Sep 2026": "16.67", "Jun 2026": "17.2"},
    }
    january = datetime(2027, 1, 3, 6, 30, tzinfo=IST)
    result = harness.run(january)

    assert result.status is JobStatus.SUCCEEDED
    held = harness.holdings(RELIANCE)
    assert held[(SEP_2026, Holder.PROMOTERS)] == [
        (SUNDAY, Decimal("50.44")),
        (january, Decimal("50.45")),
    ]
    assert held[(date(2026, 12, 1), Holder.FII)] == [(january, Decimal("16.1"))]
    assert held[(SEP_2026, Holder.FII)] == [(SUNDAY, Decimal("16.67"))]


def test_every_corporate_action_is_kept_as_sent_with_the_response_it_came_from(
    harness: Harness,
) -> None:
    harness.run(SUNDAY)
    dividend, split = (ListedAction.DIVIDEND, ListedAction.SPLIT)
    assert harness.actions(RELIANCE) == [
        (split, date(2025, 12, 5), SUNDAY, None),
        (dividend, date(2026, 11, 13), SUNDAY, Decimal("3.25")),
    ]
    assert harness.actions(HYUNDAI) == []
    with Session(harness.engine) as session:
        bonus = session.scalars(
            select(ListedActionSnapshot).where(ListedActionSnapshot.kind == ListedAction.BONUS)
        ).one()
        artifact = session.get(RawArtifact, bonus.raw_artifact_id)
    assert (bonus.ratio_from, bonus.ratio_to, bonus.announced_on) == (1, 1, date(2025, 10, 15))
    assert artifact is not None
    assert artifact.name == f"GET /v2/fundamentals/{BANK}/corporate-actions"
    assert harness.store.read(artifact.sha256) == actions()[BANK]


def test_a_revised_dividend_adds_a_row_and_an_action_that_leaves_the_feed_stays(
    harness: Harness,
) -> None:
    harness.run(SUNDAY)
    revised = json.loads(actions()[RELIANCE])
    revised["data"] = revised["data"][:1]
    revised["data"][0]["amount"] = 3.5
    harness.upstox.actions[RELIANCE] = json.dumps(revised).encode()
    reliance = harness.instrument_id(RELIANCE)
    later = sunday(SUNDAY + timedelta(days=1), reliance, in_slot=True)

    assert harness.run(later).rows_changed == 1
    assert harness.actions(RELIANCE) == [
        (ListedAction.SPLIT, date(2025, 12, 5), SUNDAY, None),
        (ListedAction.DIVIDEND, date(2026, 11, 13), SUNDAY, Decimal("3.25")),
        (ListedAction.DIVIDEND, date(2026, 11, 13), later, Decimal("3.5")),
    ]


def test_corporate_actions_are_read_with_the_yearly_statements_or_while_none_is_stored(
    harness: Harness,
) -> None:
    harness.run(SUNDAY)
    reliance = harness.instrument_id(RELIANCE)

    harness.run(sunday(SUNDAY + timedelta(days=1), reliance, in_slot=False))
    asked = harness.upstox.asked()
    assert (RELIANCE, ACTIONS) not in asked
    assert (HYUNDAI, ACTIONS) in asked

    harness.run(sunday(SUNDAY + timedelta(days=1), reliance, in_slot=True))
    assert (RELIANCE, ACTIONS) in harness.upstox.asked()


@pytest.mark.parametrize(
    ("case", "due"),
    [
        ("next week", False),
        ("refresh week", True),
        ("a year's last quarter is out", True),
        ("a quarter is out", False),
    ],
)
def test_yearly_statements_are_read_only_when_due(harness: Harness, case: str, due: bool) -> None:
    harness.run(SUNDAY)
    newer = {
        "a year's last quarter is out": {"Mar 2027": ("350000", "60000", "22000")},
        "a quarter is out": {"Dec 2026": ("340000", "59000", "21000")},
    }.get(case, {})
    harness.upstox.statements[(RELIANCE, INCOME, CONSOLIDATED, QUARTERLY)] = statement(
        newer | QUARTERS
    )
    after = SUNDAY + timedelta(days=1)
    if case == "a year's last quarter is out":
        after = datetime(2027, 5, 2, 6, 30, tzinfo=IST)
    at = sunday(after, harness.instrument_id(RELIANCE), in_slot=case == "refresh week")

    result = harness.run(at)

    assert result.status is JobStatus.SUCCEEDED
    asked = {key for key in harness.upstox.asked() if key[0] == RELIANCE}
    yearly = {(RELIANCE, s, CONSOLIDATED, YEARLY) for s in Statement}
    assert yearly & asked == (yearly if due else set())
    assert (RELIANCE, INCOME, CONSOLIDATED, QUARTERLY) in asked


def test_shareholding_is_read_once_a_quarter_newer_than_the_stored_one_has_ended(
    harness: Harness,
) -> None:
    harness.run(SUNDAY)
    assert harness.run(datetime(2026, 12, 27, 6, 30, tzinfo=IST)).status is JobStatus.SUCCEEDED
    assert (RELIANCE, HOLDINGS) not in harness.upstox.asked()
    assert harness.run(datetime(2027, 1, 3, 6, 30, tzinfo=IST)).status is JobStatus.SUCCEEDED
    assert (RELIANCE, HOLDINGS) in harness.upstox.asked()


def test_a_member_with_a_statement_never_stored_reads_its_years_every_week(
    harness: Harness,
) -> None:
    harness.run(SUNDAY)
    hyundai = harness.instrument_id(HYUNDAI)
    at = sunday(SUNDAY + timedelta(days=1), hyundai, in_slot=False)
    assert harness.run(at).rows_changed == 0
    assert (HYUNDAI, BALANCE_SHEET, CONSOLIDATED, YEARLY) in harness.upstox.asked()


def test_a_stale_consolidated_statement_is_kept_and_the_standalone_one_is_read_too(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    held = {
        (HYUNDAI, INCOME, CONSOLIDATED, QUARTERLY): statement(
            {"Mar 2026": ("16000", "1900", "1200")}
        ),
        (HYUNDAI, INCOME, STANDALONE, QUARTERLY): statement(
            {"Sep 2026": ("17500", "2050", "1350")}
        ),
        (HYUNDAI, INCOME, CONSOLIDATED, YEARLY): statement(
            {"Mar 2010": ("4000", "400", "40"), "Mar 2009": ("3500", "350", "35")}
        ),
        (HYUNDAI, INCOME, STANDALONE, YEARLY): statement(
            {"Mar 2026": ("69000", "8000", "5600"), "Mar 2025": ("66000", "7700", "5400")}
        ),
    }
    harness.upstox.statements |= held
    with caplog.at_level(logging.INFO, logger="alphapulse.upstox.fundamentals"):
        result = harness.run(SUNDAY)

    assert result.status is JobStatus.SUCCEEDED
    expected: Stored = {}
    for (_, statement_, basis, kind), lines in held.items():
        expected |= as_stored(statement_, basis, kind, lines, SUNDAY)
    assert harness.stored(HYUNDAI) == expected
    assert summary(caplog)["stale_consolidated"] == 2
    assert harness.run(SUNDAY + timedelta(days=7)).rows_changed == 0


@pytest.mark.parametrize(
    ("newest", "kind", "standalone_read"),
    [
        ("May 2026", QUARTERLY, False),
        ("Apr 2026", QUARTERLY, True),
        ("May 2025", YEARLY, False),
        ("Apr 2025", YEARLY, True),
    ],
)
def test_consolidated_is_stale_once_its_newest_period_ended_too_long_before_the_run_month(
    harness: Harness, newest: str, kind: PeriodKind, standalone_read: bool
) -> None:
    harness.upstox.statements[(RELIANCE, INCOME, CONSOLIDATED, kind)] = statement(
        {newest: ("100", "10", "1")}
    )
    harness.run(SUNDAY)
    assert ((RELIANCE, INCOME, STANDALONE, kind) in harness.upstox.asked()) is standalone_read


def test_each_value_points_at_the_stored_response_it_came_from(harness: Harness) -> None:
    harness.run(SUNDAY)
    with Session(harness.engine) as session:
        rows = session.execute(
            select(FundamentalSnapshot, RawArtifact)
            .join(RawArtifact, RawArtifact.id == FundamentalSnapshot.raw_artifact_id)
            .join(Instrument, Instrument.id == FundamentalSnapshot.instrument_id)
            .where(Instrument.isin == BANK, FundamentalSnapshot.statement == BALANCE_SHEET)
        ).all()
        eps = session.execute(
            select(PerShareSnapshot, RawArtifact).join(
                RawArtifact, RawArtifact.id == PerShareSnapshot.raw_artifact_id
            )
        ).all()
    assert len(rows) == 5 * 4
    particulars = {line: name for name, line in LINE_ITEMS[BALANCE_SHEET].items()}
    for snapshot, artifact in rows:
        assert artifact.name == (
            f"GET /v2/fundamentals/{BANK}/balance-sheet"
            "?type=consolidated&time_period=yearly&fs=true"
        )
        data = json.loads(harness.store.read(artifact.sha256))["data"]
        label = snapshot.period_month.strftime("%b %Y")
        summary = [
            r[snapshot.line] for r in data["history"] if r["period"] == label and snapshot.line in r
        ]
        sent = summary + [
            entry["value"]
            for block in data["full_statement"]
            if block["particular"] == particulars.get(snapshot.line)
            for entry in block["history"]
            if entry["period"] == label
        ]
        assert [Decimal(str(value)) for value in sent] == [snapshot.value]
    assert {artifact.name.split("?")[0].rsplit("/", 1)[1] for _, artifact in eps} == {
        "income-statement"
    }


def test_a_rerun_that_sees_the_same_values_writes_nothing(harness: Harness) -> None:
    harness.run(SUNDAY)
    before = harness.stored(RELIANCE), harness.holdings(RELIANCE), harness.artifacts()
    reliance = harness.instrument_id(RELIANCE)
    for at in (
        sunday(SUNDAY + timedelta(days=1), reliance, in_slot=False),
        sunday(SUNDAY + timedelta(days=1), reliance, in_slot=True),
    ):
        result = harness.run(at)
        assert (result.status, result.rows_changed) == (JobStatus.SUCCEEDED, 0)
    assert (harness.stored(RELIANCE), harness.holdings(RELIANCE), harness.artifacts()) == before


def test_a_restated_value_adds_a_row_known_from_the_later_run_and_keeps_the_old_one(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    harness.run(SUNDAY)
    restated = dict(QUARTERS) | {"Jun 2026": ("316018", "55020", "-98.5")}
    harness.upstox.statements[(RELIANCE, INCOME, CONSOLIDATED, QUARTERLY)] = statement(restated)
    later = SUNDAY + timedelta(days=7)
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="alphapulse.upstox.fundamentals"):
        result = harness.run(later)

    assert result.rows_changed == 1
    stored = harness.stored(RELIANCE)
    jun = date(2026, 6, 1)
    assert stored[(INCOME, CONSOLIDATED, QUARTERLY, jun, NET)] == [
        (SUNDAY, Decimal("-120.75")),
        (later, Decimal("-98.5")),
    ]
    assert stored[(INCOME, CONSOLIDATED, QUARTERLY, jun, REVENUE)] == [(SUNDAY, Decimal(316018))]
    assert (summary(caplog)["rows"], summary(caplog)["restated"]) == (1, 1)


def test_a_new_quarter_adds_its_values_and_the_quarter_upstox_drops_stays(
    harness: Harness,
) -> None:
    harness.run(SUNDAY)
    rolled = {"Dec 2026": ("350000", "60000", "22000")} | {
        label: values for label, values in QUARTERS.items() if label != "Dec 2025"
    }
    harness.upstox.statements[(RELIANCE, INCOME, CONSOLIDATED, QUARTERLY)] = statement(rolled)
    later = sunday(
        datetime(2027, 1, 24, 6, 30, tzinfo=IST), harness.instrument_id(RELIANCE), in_slot=False
    )

    assert harness.run(later).rows_changed == 3
    stored = harness.stored(RELIANCE)
    quarters = sorted({month for _, _, kind, month, _ in stored if kind is QUARTERLY})
    assert quarters == [date(2025, 12, 1), *(date(2026, month, 1) for month in (3, 6, 9, 12))]
    assert stored[(INCOME, CONSOLIDATED, QUARTERLY, date(2026, 12, 1), OPERATING)] == [
        (later, Decimal(60000))
    ]


def test_a_run_stopped_part_way_keeps_what_it_stored_and_the_next_run_completes(
    harness: Harness,
) -> None:
    harness.upstox.fail_on = HYUNDAI
    failed = harness.run(SUNDAY)
    assert failed.status is JobStatus.FAILED
    assert harness.stored(RELIANCE) != {}
    assert harness.stored(HYUNDAI) == {}
    assert harness.stored(STANDALONE_ONLY) == {}, "members after the failure are not reached"

    harness.upstox.fail_on = None
    later = SUNDAY + timedelta(hours=1)
    resumed = harness.run(later)
    assert resumed.status is JobStatus.SUCCEEDED
    assert resumed.rows_changed == (1 + 1 + 1) * 3
    assert {known for values in harness.stored(RELIANCE).values() for known, _ in values} == {
        SUNDAY
    }
    assert {known for values in harness.stored(HYUNDAI).values() for known, _ in values} == {later}


def test_a_statement_upstox_sends_in_another_shape_fails_its_member_only(
    harness: Harness,
) -> None:
    harness.upstox.statements[(HYUNDAI, BALANCE_SHEET, CONSOLIDATED, YEARLY)] = {
        Line.TOTAL_ASSETS: {"Q2 FY27": "17000"}
    }
    result = harness.run(SUNDAY)
    assert result.status is JobStatus.FAILED
    assert result.error is not None and HYUNDAI in result.error
    assert harness.stored(HYUNDAI) == {}
    assert harness.stored(RELIANCE) != {}
    assert harness.stored(STANDALONE_ONLY) != {}


def test_fundamentals_runs_weekly_on_sunday_morning_and_catches_up_within_the_week() -> None:
    job = JOBS["fundamentals"]
    slot = job.trigger.get_next_fire_time(None, datetime(2026, 11, 20, 12, 0, tzinfo=IST))
    assert slot is not None
    assert slot.astimezone(IST) == datetime.combine(date(2026, 11, 22), time(6, 30), IST)
    assert job.catch_up == timedelta(days=6)
    assert not job.trading_days_only
