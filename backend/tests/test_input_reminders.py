"""Reminders for the files only Kushagra can supply: when each falls due, and that each is sent
once. Every name, link and number is made up.
"""

from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy.orm import Session
from test_rules import add_instrument
from test_suggestions import suggestions

from alphapulse.clock import IST
from alphapulse.jobs.registry import JOBS
from alphapulse.models import (
    Account,
    CapList,
    HoldingSnapshot,
    IndexImport,
    IndexValuation,
    NewsItem,
    ProviderStatus,
    RawArtifact,
    ValuationUpload,
)
from alphapulse.models.enums import AccountKind, LoginStatus, NewsSource, Provider, Source
from alphapulse.suggestions import inputs, store
from alphapulse.suggestions.build import build
from alphapulse.suggestions.channels import WHERE, telegram_text

D = Decimal


def at(year: int, month: int, day: int) -> datetime:
    return datetime(year, month, day, 9, 0, tzinfo=IST)


def artifact(session: Session, name: str) -> int:
    row = RawArtifact(
        source=Source.MANUAL,
        name=name,
        sha256=f"{abs(hash(name)):064x}"[:64],
        content_type="text/csv",
        size_bytes=1,
    )
    session.add(row)
    session.flush()
    return row.id


def pe_days(session: Session, *days: date) -> None:
    upload = ValuationUpload(
        index_code="NIFTY 50",
        raw_artifact_id=artifact(session, f"pe-{days[0]}"),
        uploaded_at=at(2026, 11, 1),
        first_day=min(days),
        last_day=max(days),
        added=len(days),
        revised=0,
        unchanged=0,
        rejected=0,
        rejected_lines=[],
    )
    session.add(upload)
    session.flush()
    for day in days:
        session.add(
            IndexValuation(
                index_code="NIFTY 50",
                day=day,
                pe=D("20"),
                upload_id=upload.id,
                updated_at=at(2026, 11, 1),
            )
        )
    session.flush()


def headlines(session: Session) -> list[str]:
    return [found.headline for found in suggestions(session)]


def test_nothing_is_due_for_an_input_never_supplied(session: Session, tmp_path: Path) -> None:
    assert inputs.due(session, at(2027, 7, 20), tmp_path) == []
    assert build(session, at(2027, 7, 20), JOBS.keys(), amc_store=tmp_path) == 0


@pytest.mark.parametrize(
    ("today", "due"),
    [
        # October's last session is on file until the 2nd; from the 3rd September's end is late.
        (at(2026, 11, 2), False),
        (at(2026, 11, 3), False),
        (at(2026, 12, 2), False),
        (at(2026, 12, 3), True),
    ],
)
def test_the_nifty_pe_file_is_due_from_the_third_once_last_month_is_missing(
    session: Session, today: datetime, due: bool
) -> None:
    pe_days(session, date(2026, 10, 29), date(2026, 10, 30))

    found = inputs.nifty_pe(session, today.date())

    assert (found is not None) is due
    if found is not None:
        assert (found.period, found.headline) == (
            "2026-11",
            "The Nifty 50 P/E file for November 2026 is due",
        )
        assert "from 31 Oct 2026 to the end of last month" in found.action


def test_a_month_that_ended_on_a_weekend_is_on_file_with_its_last_session(
    session: Session,
) -> None:
    # 31 Oct 2026 is a Saturday, so the month's last session is the 30th.
    pe_days(session, date(2026, 10, 30))
    assert inputs.nifty_pe(session, date(2026, 11, 20)) is None


@pytest.mark.parametrize(
    ("today", "expected"),
    [
        (date(2027, 1, 5), None),
        (date(2027, 1, 6), "AMFI's market-cap list for the half-year to 31 Dec 2026 is due"),
        (date(2027, 6, 30), "AMFI's market-cap list for the half-year to 31 Dec 2026 is due"),
        (date(2027, 7, 6), "AMFI's market-cap list for the half-year to 30 Jun 2027 is due"),
    ],
)
def test_the_cap_list_is_due_six_days_after_each_half_year(
    session: Session, today: date, expected: str | None
) -> None:
    session.add(CapList(sha256="a" * 64, period_end=date(2026, 6, 30), entries=5000))
    session.flush()

    found = inputs.cap_list(session, today)

    assert (found.headline if found else None) == expected


@pytest.mark.parametrize(
    ("as_of", "today", "due"),
    [
        (date(2026, 9, 30), date(2027, 3, 31), False),
        (date(2026, 9, 30), date(2027, 4, 1), True),
        # Imported a few days before it took effect.
        (date(2027, 3, 26), date(2027, 4, 1), False),
        (date(2027, 3, 31), date(2027, 10, 1), True),
    ],
)
def test_the_nifty_500_list_is_due_after_each_reconstitution(
    session: Session, as_of: date, today: date, due: bool
) -> None:
    session.add(
        IndexImport(
            index_code="NIFTY 500",
            as_of=as_of,
            raw_artifact_id=artifact(session, "nifty500"),
            members=500,
            added=500,
            removed=0,
            skipped=0,
        )
    )
    session.flush()

    assert (inputs.nifty_500_list(session, today) is not None) is due


def store_with(tmp_path: Path, **months: tuple[str, ...]) -> Path:
    """A consensus store where each AMC folder holds a file for the months named."""
    for amc, held in months.items():
        (tmp_path / "raw" / amc).mkdir(parents=True)
        for month in held:
            (tmp_path / "raw" / amc / month).mkdir()
            (tmp_path / "raw" / amc / month / "portfolio.xlsx").write_bytes(b"x")
    return tmp_path


def test_amcs_without_last_months_file_are_named_from_the_twelfth(tmp_path: Path) -> None:
    held = store_with(tmp_path, alpha=("2026-10", "2026-11"), beta=("2026-10",), gamma=("2026-10",))
    (held / "raw" / "gamma" / "2026-11").mkdir()
    # An AMC that has never had a file, such as one with no equity scheme yet, is not expected.
    (held / "raw" / "delta" / "2026-10").mkdir(parents=True)

    assert inputs.amc_portfolios(date(2026, 12, 11), held) is None
    found = inputs.amc_portfolios(date(2026, 12, 12), held)

    assert found is not None
    assert (found.period, found.headline, found.items) == (
        "2026-11",
        "November 2026 portfolio files are missing for 2 AMCs",
        ("beta", "gamma"),
    )
    assert inputs.amc_portfolios(date(2026, 11, 12), held) is None


def test_a_month_no_amc_has_asks_for_the_fetch_and_not_for_every_amc(tmp_path: Path) -> None:
    held = store_with(tmp_path, alpha=("2026-10",), beta=("2026-10",))

    found = inputs.amc_portfolios(date(2026, 12, 15), held)

    assert found is not None
    assert (found.period, found.items) == ("2026-11:fetch", ())
    assert found.headline == "No AMC portfolio file for November 2026 is in the store"


def test_no_amc_reminder_without_a_store(tmp_path: Path) -> None:
    assert inputs.amc_portfolios(date(2026, 12, 15), None) is None
    assert inputs.amc_portfolios(date(2026, 12, 15), tmp_path / "absent") is None


def news(session: Session, heading: str, published: datetime, source: NewsSource) -> NewsItem:
    item = NewsItem(
        source=source,
        external_id=f"{source.value}-{heading}",
        heading=heading,
        summary="Summary",
        link=f"https://example.test/{abs(hash(heading))}",
        published_at=published,
        published_sent=True,
        fetched_at=published,
        raw_artifact_id=artifact(session, heading),
    )
    session.add(item)
    session.flush()
    return item


def test_a_policy_statement_in_rbis_feed_is_due_for_two_weeks(session: Session) -> None:
    published = at(2026, 10, 7)
    item = news(
        session, "Monetary Policy Statement, 2026-27", published, NewsSource.RBI_PRESS_RELEASES
    )
    news(
        session, "Auction of State Government Securities", published, NewsSource.RBI_PRESS_RELEASES
    )
    news(session, "Monetary policy statement explained", published, NewsSource.PIB_PRESS_RELEASES)

    (found,) = inputs.rbi_policy(session, published + timedelta(days=1))

    assert found.headline == "RBI published a monetary policy statement on 7 Oct 2026"
    assert found.items == (item.link,)
    assert inputs.rbi_policy(session, published + timedelta(days=15)) == []


def groww_holds(session: Session, symbol: str, isin: str, quantity: str) -> None:
    account = session.query(Account).first()
    if account is None:
        account = Account(kind=AccountKind.DEMAT, institution="Groww", number="Main")
        session.add(account)
        session.merge(
            ProviderStatus(
                provider=Provider.GROWW,
                status=LoginStatus.OK,
                checked_at=at(2026, 11, 20),
                expires_at=at(2026, 11, 21),
                http_status=200,
                synced_at=at(2026, 11, 20),
                holdings=1,
            )
        )
        session.flush()
    instrument = add_instrument(session, isin, symbol)
    session.add(
        HoldingSnapshot(
            source=Source.GROWW,
            account_id=account.id,
            instrument_id=instrument.id,
            as_of=date(2026, 11, 20),
            quantity=D(quantity),
            average_price=D("100"),
            fetched_at=at(2026, 11, 20),
        )
    )
    session.flush()


def test_groww_holdings_without_lots_are_due_and_a_change_is_a_new_occasion(
    session: Session,
) -> None:
    groww_holds(session, "ALPHA", "INE000A01011", "10")
    groww_holds(session, "BETA", "INE000B01012", "5")

    first = inputs.groww_trades(session)

    assert first is not None
    assert (first.headline, first.items) == (
        "2 Groww holdings do not match their lots",
        ("ALPHA", "BETA"),
    )
    assert inputs.groww_trades(session) == first

    groww_holds(session, "GAMMA", "INE000C01013", "1")
    later = inputs.groww_trades(session)
    assert later is not None
    assert later.period != first.period


def test_each_due_input_is_reminded_once_and_not_while_one_is_open(session: Session) -> None:
    pe_days(session, date(2026, 10, 30))
    december, january = at(2026, 12, 3), at(2027, 1, 3)

    assert build(session, december, JOBS.keys()) == 1
    assert build(session, december + timedelta(days=5), JOBS.keys()) == 0
    # A new month falls due while November's reminder is still open: no second one.
    assert build(session, january, JOBS.keys()) == 0
    (reminder,) = suggestions(session)
    assert reminder.detail == {
        "reason": "input_due",
        "input": "nifty_pe",
        "period": "2026-11",
        "items": [],
    }

    store.dismiss(session, reminder.id, now=january)
    assert build(session, january, JOBS.keys()) == 1
    assert build(session, january, JOBS.keys()) == 0
    assert headlines(session) == [
        "The Nifty 50 P/E file for November 2026 is due",
        "The Nifty 50 P/E file for December 2026 is due",
    ]


def test_a_reminders_telegram_copy_lists_what_is_missing(session: Session, tmp_path: Path) -> None:
    held = store_with(tmp_path, alpha=("2026-10", "2026-11"), beta=("2026-10",))

    assert build(session, at(2026, 12, 12), JOBS.keys(), amc_store=held) == 1

    (reminder,) = suggestions(session)
    assert telegram_text(reminder) == (
        "November 2026 portfolio files are missing for 1 AMC\n\n"
        "Save each AMC's monthly portfolio file from its own site into its folder in the "
        "mutual fund consensus store, then run the monthly build.\n\n"
        "beta\n\n" + WHERE
    )
