"""What the schema guarantees to the importers and jobs that write it."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import Numeric, func, select, text
from sqlalchemy.dialects.postgresql import distinct_on, insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.types import DateTime, Float

from alphapulse.clock import IST
from alphapulse.db import Base
from alphapulse.models import (
    Account,
    CapList,
    CapListEntry,
    CashFlow,
    CorporateAction,
    HoldingSnapshot,
    Instrument,
    JobRun,
    Lot,
    MarketDay,
    NavSnapshot,
    PriceBar,
    Scheme,
    Transaction,
)
from alphapulse.models.enums import (
    AccountKind,
    AssetClass,
    CapCategory,
    CashFlowKind,
    CorporateActionType,
    JobStatus,
    JobTrigger,
    MarketDayKind,
    Source,
    Timeframe,
    TransactionType,
)

TRADE_DATE = date(2026, 11, 13)


def rejected(session: Session, *rows: Base) -> bool:
    try:
        with session.begin_nested():
            session.add_all(rows)
            session.flush()
    except IntegrityError:
        return True
    return False


@pytest.fixture
def account(session: Session) -> Account:
    account = Account(kind=AccountKind.DEMAT, institution="Groww", number="1208160000000001")
    session.add(account)
    session.flush()
    return account


@pytest.fixture
def instrument(session: Session) -> Instrument:
    instrument = Instrument(
        isin="INF204KB17I5", symbol="GOLDBEES", name="Nippon Gold BeES", asset_class=AssetClass.GOLD
    )
    session.add(instrument)
    session.flush()
    return instrument


@pytest.fixture
def scheme(session: Session) -> Scheme:
    scheme = Scheme(
        amfi_code=135762,
        isin_payout_or_growth="INF846K01WO1",
        name="Axis Children's Fund",
        option="Growth Option",
        amc="Axis Mutual Fund",
    )
    session.add(scheme)
    session.flush()
    return scheme


def buy(account: Account, source_ref: str, **target: int) -> Transaction:
    return Transaction(
        account_id=account.id,
        type=TransactionType.BUY,
        trade_date=TRADE_DATE,
        quantity=Decimal(10),
        price=Decimal("31.0814"),
        amount=Decimal("310.81"),
        source=Source.GROWW,
        source_ref=source_ref,
        **target,
    )


def dividend(account: Account, source_ref: str, **target: int) -> CashFlow:
    return CashFlow(
        account_id=account.id,
        kind=CashFlowKind.DIVIDEND,
        paid_on=TRADE_DATE,
        amount=Decimal("12.50"),
        source=Source.CAS,
        source_ref=source_ref,
        **target,
    )


def snapshot(account: Account, source_ref: str, **target: int) -> HoldingSnapshot:
    return HoldingSnapshot(
        source=Source.GROWW,
        account_id=account.id,
        as_of=TRADE_DATE.replace(day=int(source_ref)),
        quantity=Decimal(10),
        **target,
    )


def lot(account: Account, transaction: Transaction, **target: int) -> Lot:
    return Lot(
        account_id=account.id,
        acquired_on=transaction.trade_date,
        original_quantity=transaction.quantity,
        remaining_quantity=transaction.quantity,
        unit_cost=transaction.price,
        transaction_id=transaction.id,
        **target,
    )


def bought(session: Session, transaction: Transaction) -> Transaction:
    session.add(transaction)
    session.flush()
    return transaction


@pytest.mark.parametrize("table", ["transaction", "cash_flow", "holding_snapshot", "lot"])
def test_ledger_row_names_exactly_one_of_instrument_or_scheme(
    session: Session, account: Account, instrument: Instrument, scheme: Scheme, table: str
) -> None:
    def row(ref: str, **target: int) -> Base:
        match table:
            case "transaction":
                return buy(account, ref, **target)
            case "cash_flow":
                return dividend(account, ref, **target)
            case "holding_snapshot":
                return snapshot(account, ref, **target)
            case _:
                source = bought(session, buy(account, ref, instrument_id=instrument.id))
                return lot(account, source, **target)

    assert not rejected(session, row("1", instrument_id=instrument.id))
    assert not rejected(session, row("2", scheme_id=scheme.id))
    assert rejected(session, row("3", instrument_id=instrument.id, scheme_id=scheme.id))
    assert rejected(session, row("4"))


def test_transaction_rerun_upserts_on_source_and_source_ref(
    session: Session, account: Account, instrument: Instrument
) -> None:
    row = {
        "account_id": account.id,
        "instrument_id": instrument.id,
        "type": TransactionType.BUY,
        "trade_date": TRADE_DATE,
        "quantity": Decimal(10),
        "price": Decimal("31.08"),
        "amount": Decimal("310.80"),
        "source": Source.GROWW,
        "source_ref": "GROWW-TRADE-1",
    }
    for fees in (Decimal("15.93"), Decimal("16.10")):
        session.execute(
            insert(Transaction)
            .values({**row, "fees": fees})
            .on_conflict_do_update(index_elements=["source", "source_ref"], set_={"fees": fees})
        )

    assert session.scalars(select(Transaction.fees)).all() == [Decimal("16.10")]
    assert rejected(session, buy(account, "GROWW-TRADE-1", instrument_id=instrument.id))


def test_same_ref_from_another_source_is_another_transaction(
    session: Session, account: Account, instrument: Instrument
) -> None:
    from_groww = buy(account, "ref-1", instrument_id=instrument.id)
    from_cas = buy(account, "ref-1", instrument_id=instrument.id)
    from_cas.source = Source.CAS

    assert not rejected(session, from_groww, from_cas)


def test_cash_flow_dedupes_on_source_and_source_ref(
    session: Session, account: Account, scheme: Scheme
) -> None:
    assert not rejected(session, dividend(account, "cas-row-hash", scheme_id=scheme.id))
    assert rejected(session, dividend(account, "cas-row-hash", scheme_id=scheme.id))


def test_holding_snapshot_resync_on_the_same_date_upserts(
    session: Session, account: Account, instrument: Instrument
) -> None:
    for quantity in (Decimal(10), Decimal(12)):
        session.execute(
            insert(HoldingSnapshot)
            .values(
                source=Source.GROWW,
                account_id=account.id,
                instrument_id=instrument.id,
                as_of=TRADE_DATE,
                quantity=quantity,
            )
            .on_conflict_do_update(
                index_elements=["source", "account_id", "instrument_id", "scheme_id", "as_of"],
                set_={"quantity": quantity},
            )
        )

    assert session.scalars(select(HoldingSnapshot.quantity)).all() == [Decimal(12)]


def test_nav_rerun_upserts_on_scheme_and_date_and_latest_nav_is_per_scheme(
    session: Session, scheme: Scheme
) -> None:
    other = Scheme(amfi_code=135765, name="Axis Children's Fund", amc="Axis Mutual Fund")
    session.add(other)
    session.flush()
    navs = [
        (scheme.id, TRADE_DATE - timedelta(days=1), Decimal("31.0001")),
        (scheme.id, TRADE_DATE, Decimal("31.0814")),
        (scheme.id, TRADE_DATE, Decimal("31.0815")),
        (other.id, TRADE_DATE - timedelta(days=30), Decimal("28.6316")),
    ]
    for scheme_id, nav_date, nav in navs:
        session.execute(
            insert(NavSnapshot)
            .values(scheme_id=scheme_id, nav_date=nav_date, nav=nav)
            .on_conflict_do_update(index_elements=["scheme_id", "nav_date"], set_={"nav": nav})
        )

    latest = session.execute(
        select(NavSnapshot.scheme_id, NavSnapshot.nav_date, NavSnapshot.nav)
        .ext(distinct_on(NavSnapshot.scheme_id))
        .order_by(NavSnapshot.scheme_id, NavSnapshot.nav_date.desc())
    ).all()
    assert [tuple(row) for row in latest] == [
        (scheme.id, TRADE_DATE, Decimal("31.0815")),
        (other.id, TRADE_DATE - timedelta(days=30), Decimal("28.6316")),
    ]
    assert session.scalar(select(func.count()).select_from(NavSnapshot)) == 3


def test_zero_nav_is_not_stored(session: Session, scheme: Scheme) -> None:
    assert rejected(session, NavSnapshot(scheme_id=scheme.id, nav_date=TRADE_DATE, nav=Decimal(0)))


def test_scheme_is_keyed_by_amfi_code_and_isin_may_repeat_or_be_missing(session: Session) -> None:
    shared_isin = "INF204K01XY1"

    def scheme(code: int, isin: str | None) -> Scheme:
        return Scheme(amfi_code=code, isin_payout_or_growth=isin, name="FHF", amc="Nippon")

    assert not rejected(session, scheme(100001, shared_isin), scheme(100002, shared_isin))
    assert not rejected(session, scheme(100003, None))
    assert rejected(session, scheme(100001, None))
    assert rejected(session, scheme(100004, "Redeemed"))


def test_database_rejects_values_outside_an_enum(session: Session) -> None:
    def insert_instrument(asset_class: str) -> None:
        with session.begin_nested():
            session.execute(
                text(
                    "INSERT INTO instrument (isin, name, asset_class) "
                    "VALUES ('INE002A01018', 'Reliance', :asset_class)"
                ),
                {"asset_class": asset_class},
            )

    with pytest.raises(IntegrityError):
        insert_instrument("fund")
    insert_instrument("equity")
    assert session.scalar(select(Instrument.asset_class)) is AssetClass.EQUITY


def test_money_quantity_and_price_round_trip_as_exact_decimals(
    session: Session, account: Account, scheme: Scheme
) -> None:
    quantity = Decimal("12345678901234.123456")
    price = Decimal("2540201.95081234")
    amount = Decimal("99999999999999.9999")
    transaction = Transaction(
        account_id=account.id,
        scheme_id=scheme.id,
        type=TransactionType.BUY,
        trade_date=TRADE_DATE,
        quantity=quantity,
        price=price,
        amount=amount,
        fees=Decimal("0.0150"),
        source=Source.CAS,
        source_ref="precision",
    )
    session.add(transaction)
    session.flush()
    session.expire_all()

    stored = session.execute(
        select(Transaction.quantity, Transaction.price, Transaction.amount, Transaction.fees)
    ).one()
    assert tuple(stored) == (quantity, price, amount, Decimal("0.0150"))
    assert all(type(value) is Decimal for value in stored)


def test_every_numeric_column_is_exact_and_every_timestamp_has_a_zone() -> None:
    columns = [column for table in Base.metadata.tables.values() for column in table.columns]
    numeric = {c.key: c.type for c in columns if isinstance(c.type, Numeric)}
    timestamps = {c.key: c.type for c in columns if isinstance(c.type, DateTime)}

    assert numeric
    assert timestamps
    assert not [k for k, t in numeric.items() if isinstance(t, Float) or not t.asdecimal]
    assert not [k for k, t in numeric.items() if t.precision is None or t.scale is None]
    assert not [k for k, t in timestamps.items() if not t.timezone]


def test_lot_comes_from_one_transaction_or_one_corporate_action_on_a_parent(
    session: Session, account: Account, instrument: Instrument
) -> None:
    parent = lot(
        account,
        bought(session, buy(account, "parent", instrument_id=instrument.id)),
        instrument_id=instrument.id,
    )
    session.add(parent)
    session.flush()
    split = CorporateAction(
        instrument_id=instrument.id,
        type=CorporateActionType.SPLIT,
        ex_date=TRADE_DATE,
        ratio_from=1,
        ratio_to=5,
        source=Source.UPSTOX,
    )
    session.add(split)
    session.flush()

    def child(**origin: int | None) -> Lot:
        return Lot(
            account_id=account.id,
            instrument_id=instrument.id,
            acquired_on=parent.acquired_on,
            original_quantity=Decimal(50),
            remaining_quantity=Decimal(50),
            unit_cost=Decimal("6.21628"),
            **origin,
        )

    assert not rejected(session, child(corporate_action_id=split.id, parent_lot_id=parent.id))
    assert rejected(session, child(corporate_action_id=split.id, parent_lot_id=parent.id))
    assert rejected(session, child(corporate_action_id=split.id))
    assert rejected(session, child(transaction_id=parent.transaction_id))
    assert rejected(
        session,
        child(
            transaction_id=parent.transaction_id,
            corporate_action_id=split.id,
            parent_lot_id=parent.id,
        ),
    )
    assert rejected(session, child())


def test_a_demerger_and_only_a_demerger_names_another_company_and_a_part_of_the_cost(
    session: Session, instrument: Instrument
) -> None:
    other = Instrument(
        isin="INE0D0B01018", symbol="SPUNCO", name="Spunco", asset_class=AssetClass.EQUITY
    )
    session.add(other)
    session.flush()

    def action(type: CorporateActionType, day: int, **extra: object) -> CorporateAction:
        return CorporateAction(
            instrument_id=instrument.id,
            type=type,
            ex_date=TRADE_DATE.replace(day=day),
            ratio_from=1,
            ratio_to=1,
            source=Source.MANUAL,
            **extra,
        )

    demerger, split = CorporateActionType.DEMERGER, CorporateActionType.SPLIT
    whole = {"child_instrument_id": other.id, "cost_share_percent": Decimal("26.5125")}
    assert not rejected(session, action(demerger, 1, **whole))
    assert rejected(session, action(demerger, 2))
    assert rejected(session, action(demerger, 3, child_instrument_id=other.id))
    assert rejected(session, action(demerger, 4, cost_share_percent=Decimal(30)))
    assert rejected(session, action(split, 5, **whole))
    assert rejected(session, action(demerger, 6, **whole | {"child_instrument_id": instrument.id}))
    for percent in ("0", "100"):
        assert rejected(
            session, action(demerger, 7, **whole | {"cost_share_percent": Decimal(percent)})
        )


def test_a_parent_lot_has_one_lot_per_action_in_each_instrument_available_after_its_date(
    session: Session, account: Account, instrument: Instrument
) -> None:
    other = Instrument(
        isin="INE0D0B01018", symbol="SPUNCO", name="Spunco", asset_class=AssetClass.EQUITY
    )
    parent = lot(
        account,
        bought(session, buy(account, "parent", instrument_id=instrument.id)),
        instrument_id=instrument.id,
    )
    session.add_all([other, parent])
    session.flush()
    demerger = CorporateAction(
        instrument_id=instrument.id,
        type=CorporateActionType.DEMERGER,
        ex_date=TRADE_DATE + timedelta(days=3),
        ratio_from=1,
        ratio_to=1,
        child_instrument_id=other.id,
        cost_share_percent=Decimal(30),
        source=Source.MANUAL,
    )
    session.add(demerger)
    session.flush()

    def made(instrument_id: int, available_from: date | None = None) -> Lot:
        return Lot(
            account_id=account.id,
            instrument_id=instrument_id,
            acquired_on=parent.acquired_on,
            available_from=available_from,
            original_quantity=Decimal(10),
            remaining_quantity=Decimal(10),
            unit_cost=Decimal(3),
            corporate_action_id=demerger.id,
            parent_lot_id=parent.id,
        )

    assert not rejected(session, made(instrument.id))
    assert not rejected(session, made(other.id, demerger.ex_date))
    assert rejected(session, made(other.id, demerger.ex_date))
    assert rejected(session, made(instrument.id))
    session.query(Lot).filter(Lot.instrument_id == other.id).delete()
    assert rejected(session, made(other.id, parent.acquired_on))
    assert rejected(session, made(other.id, parent.acquired_on - timedelta(days=1)))


def test_lot_remaining_quantity_stays_within_original(
    session: Session, account: Account, scheme: Scheme
) -> None:
    def lot_with_remaining(ref: str, remaining: Decimal) -> Lot:
        bought_lot = lot(
            account, bought(session, buy(account, ref, scheme_id=scheme.id)), scheme_id=scheme.id
        )
        bought_lot.remaining_quantity = remaining
        return bought_lot

    assert not rejected(session, lot_with_remaining("sold", Decimal(0)))
    oversold = lot_with_remaining("oversold", Decimal(-1))
    overfilled = lot_with_remaining("overfilled", Decimal(11))

    assert rejected(session, oversold)
    assert rejected(session, overfilled)


def test_a_scheduled_job_slot_runs_once_but_can_be_retried(session: Session) -> None:
    slot = datetime(2026, 11, 16, 21, 30, tzinfo=IST)

    def run(trigger: JobTrigger, scheduled_for: datetime | None = slot) -> JobRun:
        return JobRun(
            job_name="amfi_nav", trigger=trigger, scheduled_for=scheduled_for, started_at=slot
        )

    assert not rejected(session, run(JobTrigger.SCHEDULED))
    assert rejected(session, run(JobTrigger.SCHEDULED))
    assert not rejected(session, run(JobTrigger.RETRY), run(JobTrigger.RETRY))
    assert not rejected(session, run(JobTrigger.MANUAL, None))
    assert rejected(session, run(JobTrigger.SCHEDULED, None))


def test_a_job_run_records_times_and_reasons_that_fit_its_status(session: Session) -> None:
    started = datetime(2026, 11, 16, 16, 0, tzinfo=UTC)
    finished = started + timedelta(seconds=40)

    def run(
        status: JobStatus,
        started_at: datetime | None,
        finished_at: datetime | None,
        error: str | None = None,
        trigger: JobTrigger = JobTrigger.MANUAL,
    ) -> JobRun:
        return JobRun(
            job_name="daily_bars",
            trigger=trigger,
            scheduled_for=None if trigger is JobTrigger.MANUAL else started,
            status=status,
            started_at=started_at,
            finished_at=finished_at,
            error=error,
        )

    assert not rejected(session, run(JobStatus.PENDING, None, None))
    assert not rejected(session, run(JobStatus.RUNNING, started, None))
    assert not rejected(session, run(JobStatus.SUCCEEDED, started, finished))
    assert not rejected(session, run(JobStatus.FAILED, started, finished, "Upstox 503"))
    assert not rejected(session, run(JobStatus.SKIPPED, None, finished, "already running"))

    assert rejected(session, run(JobStatus.PENDING, started, None))
    assert rejected(session, run(JobStatus.PENDING, None, None, trigger=JobTrigger.SCHEDULED))
    assert rejected(session, run(JobStatus.RUNNING, None, None))
    assert rejected(session, run(JobStatus.RUNNING, started, finished))
    assert rejected(session, run(JobStatus.SUCCEEDED, started, None))
    assert rejected(session, run(JobStatus.SUCCEEDED, started, started - timedelta(seconds=1)))
    assert rejected(session, run(JobStatus.FAILED, started, finished))
    assert rejected(session, run(JobStatus.SKIPPED, None, finished))
    assert rejected(session, run(JobStatus.SKIPPED, started, finished, "already running"))


def test_only_one_request_for_a_job_waits_at_a_time(session: Session) -> None:
    def request(job_name: str) -> JobRun:
        return JobRun(job_name=job_name, trigger=JobTrigger.MANUAL, status=JobStatus.PENDING)

    assert not rejected(session, request("heartbeat"), request("amfi_nav"))
    assert rejected(session, request("heartbeat"))


def test_a_daily_bar_starts_at_ist_midnight(session: Session, instrument: Instrument) -> None:
    def bar(timeframe: Timeframe, starts_at: datetime) -> PriceBar:
        return PriceBar(
            instrument_id=instrument.id,
            timeframe=timeframe,
            starts_at=starts_at,
            open=Decimal("74.10"),
            high=Decimal("74.90"),
            low=Decimal("73.85"),
            close=Decimal("74.42"),
            volume=1_250_000,
        )

    session_open = datetime(2026, 11, 13, 9, 15, tzinfo=IST)
    assert not rejected(session, bar(Timeframe.DAY, datetime(2026, 11, 13, tzinfo=IST)))
    assert not rejected(session, bar(Timeframe.MINUTE_15, session_open))
    assert rejected(session, bar(Timeframe.DAY, session_open))
    assert rejected(session, bar(Timeframe.DAY, datetime(2026, 11, 14, tzinfo=UTC)))


def test_a_market_day_is_a_holiday_or_a_session_on_that_ist_date(session: Session) -> None:
    def day(
        on: date, kind: MarketDayKind, opens: str | None = None, closes: str | None = None
    ) -> MarketDay:
        def at(hhmm: str | None) -> datetime | None:
            if hhmm is None:
                return None
            hour, minute = map(int, hhmm.split(":"))
            return datetime(on.year, on.month, on.day, hour, minute, tzinfo=IST)

        return MarketDay(
            day=on,
            kind=kind,
            description="Diwali",
            opens_at=at(opens),
            closes_at=at(closes),
            source=Source.MANUAL,
        )

    def nov(n: int) -> date:
        return date(2026, 11, n)

    holiday, special = MarketDayKind.HOLIDAY, MarketDayKind.SPECIAL_SESSION
    assert not rejected(session, day(nov(2), holiday))
    assert not rejected(session, day(nov(3), special, "18:00", "19:00"))
    assert rejected(session, day(nov(4), holiday, "18:00", "19:00"))
    assert rejected(session, day(nov(5), special))
    assert rejected(session, day(nov(6), special, "18:00"))
    assert rejected(session, day(nov(9), special, "18:00", "18:00"))
    # 03:00 IST is still the previous day in UTC, so this catches a session stored on the
    # wrong date by a zone mix-up.
    early = day(nov(10), special, "03:00", "04:00")
    early.day = nov(9)
    assert rejected(session, early)


def cap_list(session: Session, sha256: str = "c" * 64) -> CapList:
    found = CapList(sha256=sha256, period_end=date(2026, 6, 30), entries=1)
    session.add(found)
    session.flush()
    return found


def cap_entry(list_id: int, **values: object) -> CapListEntry:
    fields: dict[str, object] = {
        "list_id": list_id,
        "isin": "INE002A01018",
        "rank": 1,
        "company_name": "Reliance Industries Ltd",
        "category": CapCategory.LARGE,
        "average_crore": Decimal("1873286.7750478899"),
    }
    return CapListEntry(**(fields | values))


def test_a_crore_keeps_all_38_digits(session: Session) -> None:
    widest = Decimal("12345678901234.123456789012345678901234")
    session.add(cap_entry(cap_list(session).id, average_crore=widest))
    session.flush()
    session.expire_all()

    stored = session.scalar(select(CapListEntry.average_crore))

    assert type(stored) is Decimal
    assert str(stored) == "12345678901234.123456789012345678901234"


@pytest.mark.parametrize(
    ("period_end", "entries"),
    [(date(2026, 6, 29), 5), (date(2026, 3, 31), 5), (date(2026, 12, 30), 5), (TRADE_DATE, 0)],
)
def test_a_cap_list_covers_a_half_year_and_has_entries(
    session: Session, period_end: date, entries: int
) -> None:
    assert rejected(session, CapList(sha256="d" * 64, period_end=period_end, entries=entries))


def test_one_file_content_is_one_cap_list(session: Session) -> None:
    cap_list(session, "e" * 64)

    assert rejected(session, CapList(sha256="e" * 64, period_end=date(2025, 12, 31), entries=1))
    assert rejected(session, CapList(sha256="E" * 64, period_end=date(2025, 12, 31), entries=1))


@pytest.mark.parametrize(
    "values",
    [
        {"isin": "DUM545A01024"},
        {"isin": "ine002a01018"},
        {"rank": 0},
        {"average_crore": Decimal(0)},
        {"isin": "INE040A01034", "rank": 1},
    ],
    ids=["placeholder-isin", "lowercase-isin", "rank-zero", "average-zero", "rank-twice"],
)
def test_a_cap_list_entry_has_an_isin_a_rank_and_a_positive_average(
    session: Session, values: dict[str, object]
) -> None:
    listed = cap_list(session)
    session.add(cap_entry(listed.id))
    session.flush()

    assert rejected(session, cap_entry(listed.id, **values))
