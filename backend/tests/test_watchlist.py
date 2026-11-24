from collections.abc import Iterator
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from api_client import api_client, lock_portfolio
from company_seed import NOW
from conftest import FakeClock
from fastapi.testclient import TestClient
from screen_seed import bar, weekdays_before
from sqlalchemy import Engine, delete, select
from sqlalchemy.orm import Session

# The universe screen's seed: capital goods S1 to S8 and S10 and bank S9, each with 20 daily
# bars at a flat 100 up to the day before NOW.
from test_screen_gates import instrument, metric_sets, seed  # noqa: F401
from upstox_listing import GOLDBEES, NIFTYBEES, list_on_upstox

from alphapulse.api import create_app
from alphapulse.candidates import decisions
from alphapulse.candidates.decisions import DecisionRefusedError, ThesisText
from alphapulse.clock import IST
from alphapulse.maths import Bar, atr, ema, rsi
from alphapulse.models import (
    AuditLog,
    Candidate,
    IndexMembership,
    Instrument,
    PriceBar,
    WatchlistEntry,
)
from alphapulse.models.enums import AssetClass, CandidateState, Timeframe, WatchlistBook
from alphapulse.models.enums import WatchlistOrigin as Origin
from alphapulse.raw_store import RawStore
from alphapulse.scoring.sector_index import basket
from alphapulse.screen.funnel import screen_run
from alphapulse.settings import Settings
from alphapulse.watchlist import entries
from alphapulse.watchlist.entries import (
    InvalidEntryError,
    NotWatchedError,
    WatchlistRefusedError,
)

D = Decimal
State = CandidateState
LONG, SHORT = WatchlistBook.LONG_TERM, WatchlistBook.SHORT_TERM
TODAY = NOW.astimezone(IST).date()
THESIS = ThesisText(
    why_company="Order book covers three years of revenue.",
    why_now="Capital goods is starting.",
    proves_wrong="Two quarters of order inflow below revenue.",
)


@pytest.fixture
def store(tmp_path: Path) -> RawStore:
    return RawStore(tmp_path / "raw")


@pytest.fixture
def seeded(session: Session, store: RawStore) -> int:
    return seed(session, store)


def isin(n: int) -> str:
    return f"INE{n:08d}0"


def to_candidate(session: Session, company: Instrument) -> None:
    decisions.start_research(session, company, None, now=NOW)
    decisions.write_thesis(session, company, THESIS, now=NOW)
    decisions.move(session, company, State.CANDIDATE, None, now=NOW)


def entry(session: Session, company: Instrument) -> WatchlistEntry | None:
    return session.get(WatchlistEntry, company.id)


def trail(session: Session) -> list[tuple[str, str | None, Any, Any]]:
    return [
        (row.action, row.entity_id, row.before, row.after)
        for row in session.scalars(
            select(AuditLog).where(AuditLog.entity_type == "watchlist_entry").order_by(AuditLog.id)
        )
    ]


def stored(book: str, origin: str, note: str | None = None, watched: bool = True) -> Any:
    return {"watched": watched, "book": book, "origin": origin, "note": note}


def other_names(session: Session, count: int) -> list[Instrument]:
    """`count` instruments outside the Nifty 500 list, each with one daily bar."""
    found = []
    for n in range(100, 100 + count):
        company = Instrument(
            isin=isin(n), symbol=f"X{n}", name=f"Other {n}", asset_class=AssetClass.EQUITY
        )
        session.add(company)
        session.flush()
        session.add(bar(company.id, TODAY - timedelta(days=1), "1"))
        found.append(company)
    session.flush()
    return found


def test_moving_a_candidate_to_watchlist_watches_it_and_moving_it_out_takes_it_off(
    session: Session, seeded: int
) -> None:
    s2 = instrument(session, "S2")
    to_candidate(session, s2)
    later = NOW + timedelta(hours=1)

    decisions.move(session, s2, State.WATCHLIST, None, now=NOW)
    joined = entry(session, s2)
    assert joined is not None
    assert (joined.book, joined.origin, joined.note) == (LONG, Origin.CANDIDATE, None)
    assert (joined.added_at, joined.removed_at) == (NOW, None)

    decisions.move(session, s2, State.REJECTED, "Too dear.", now=later)
    assert entries.watched(session, s2) is None
    assert joined.removed_at == later
    assert trail(session) == [
        ("watchlist_add", isin(2), None, stored("long_term", "candidate")),
        (
            "watchlist_remove",
            isin(2),
            stored("long_term", "candidate"),
            stored("long_term", "candidate", watched=False),
        ),
    ]


def test_a_candidate_back_to_candidate_leaves_and_rejoins_as_a_new_entry(
    session: Session, seeded: int
) -> None:
    s2 = instrument(session, "S2")
    to_candidate(session, s2)
    decisions.move(session, s2, State.WATCHLIST, None, now=NOW)
    entries.edit(session, s2, book=SHORT, now=NOW)

    decisions.move(session, s2, State.CANDIDATE, None, now=NOW)
    decisions.move(session, s2, State.WATCHLIST, None, now=NOW + timedelta(days=1))

    rejoined = entry(session, s2)
    assert rejoined is not None
    assert (rejoined.book, rejoined.added_at, rejoined.removed_at) == (
        LONG,
        NOW + timedelta(days=1),
        None,
    )
    assert session.scalars(select(WatchlistEntry)).all() == [rejoined]


def test_a_name_watched_by_hand_takes_origin_candidate_when_its_candidate_joins(
    session: Session, seeded: int
) -> None:
    s2 = instrument(session, "S2")
    entries.add_manual(session, s2, SHORT, "Breakout watch", now=NOW)
    to_candidate(session, s2)

    decisions.move(session, s2, State.WATCHLIST, None, now=NOW)

    joined = entry(session, s2)
    assert joined is not None
    assert (joined.book, joined.origin, joined.note) == (SHORT, Origin.CANDIDATE, "Breakout watch")
    assert trail(session)[-1] == (
        "watchlist_edit",
        isin(2),
        stored("short_term", "manual", "Breakout watch"),
        stored("short_term", "candidate", "Breakout watch"),
    )
    with pytest.raises(WatchlistRefusedError, match="joined from the candidate board"):
        entries.remove(session, s2, now=NOW)


def test_a_manual_add_is_audited_and_a_second_add_is_refused(session: Session, seeded: int) -> None:
    s3 = instrument(session, "S3")

    added = entries.add_manual(session, s3, SHORT, "  Range  breakout  ", now=NOW)

    assert (added.book, added.origin, added.note) == (SHORT, Origin.MANUAL, "Range  breakout")
    with pytest.raises(WatchlistRefusedError) as again:
        entries.add_manual(session, s3, LONG, None, now=NOW)
    assert str(again.value) == "S3 is already on the watchlist, in the short-term book."
    assert trail(session) == [
        ("watchlist_add", isin(3), None, stored("short_term", "manual", "Range  breakout")),
    ]


def test_a_manual_add_needs_daily_bars_or_a_listing_on_upstox(
    session: Session, seeded: int
) -> None:
    s3 = instrument(session, "S3")
    session.execute(delete(PriceBar).where(PriceBar.instrument_id == s3.id))

    with pytest.raises(InvalidEntryError) as refused:
        entries.add_manual(session, s3, LONG, None, now=NOW)

    assert str(refused.value) == (
        "S3 has no daily bars stored and is not in Upstox's latest instruments file, so the "
        "daily bars job cannot fetch any."
    )
    assert entry(session, s3) is None
    list_on_upstox(session, s3.isin, "S3")
    assert entries.add_manual(session, s3, LONG, None, now=NOW).origin == Origin.MANUAL


def test_a_watched_name_outside_the_index_enters_no_sector_index_or_screen(
    session: Session, seeded: int
) -> None:
    s3 = instrument(session, "S3")
    (membership,) = session.scalars(
        select(IndexMembership).where(IndexMembership.instrument_id == s3.id)
    )
    membership.valid_to = membership.valid_from + timedelta(days=1)
    entries.add_manual(session, s3, LONG, None, now=NOW)
    session.flush()

    members = {member.instrument_id for member in basket(session, at=NOW).members}
    screened = {name.symbol for name in screen_run(session, seeded).names}

    assert len(members) == 9 and s3.id not in members
    assert "S3" not in screened and "S2" in screened


def test_removal_keeps_the_row_and_a_re_add_starts_a_new_entry(
    session: Session, seeded: int
) -> None:
    s3 = instrument(session, "S3")
    entries.add_manual(session, s3, SHORT, "First look", now=NOW)
    later = NOW + timedelta(days=2)

    entries.remove(session, s3, now=NOW + timedelta(days=1))
    removed = entry(session, s3)
    assert removed is not None and removed.removed_at == NOW + timedelta(days=1)
    entries.add_manual(session, s3, LONG, None, now=later)

    readded = entry(session, s3)
    assert readded is not None
    assert (readded.book, readded.origin, readded.note) == (LONG, Origin.MANUAL, None)
    assert (readded.added_at, readded.removed_at) == (later, None)
    assert [action for action, *_ in trail(session)] == [
        "watchlist_add",
        "watchlist_remove",
        "watchlist_add",
    ]
    assert trail(session)[-1][2] == stored("short_term", "manual", "First look", watched=False)
    with pytest.raises(NotWatchedError, match="S4 is not on the watchlist"):
        entries.remove(session, instrument(session, "S4"), now=later)


def test_the_fifty_first_name_is_refused_by_hand_and_from_the_board(
    session: Session, seeded: int
) -> None:
    for company in other_names(session, 50):
        entries.add_manual(session, company, LONG, None, now=NOW)
    s2, s3 = instrument(session, "S2"), instrument(session, "S3")
    to_candidate(session, s2)

    with pytest.raises(WatchlistRefusedError) as by_hand:
        entries.add_manual(session, s3, LONG, None, now=NOW)
    with pytest.raises(DecisionRefusedError) as from_board:
        decisions.move(session, s2, State.WATCHLIST, None, now=NOW)

    assert str(by_hand.value) == (
        "The watchlist holds 50 names, the plan's cap: the live feed follows up to 50 holdings "
        "and 50 watched names. Remove one before adding S3."
    )
    assert "Remove one before adding S2." in str(from_board.value)
    candidate = session.get(Candidate, s2.id)
    assert candidate is not None and candidate.state == State.CANDIDATE
    assert entries.watched_count(session) == 50


def test_book_and_note_edits_are_audited_once(session: Session, seeded: int) -> None:
    s3 = instrument(session, "S3")
    entries.add_manual(session, s3, LONG, "Quality compounder", now=NOW)

    assert entries.edit(session, s3, book=SHORT, now=NOW)
    assert not entries.edit(session, s3, book=SHORT, now=NOW)
    assert entries.edit(session, s3, note=" Stop under 92 ", set_note=True, now=NOW)
    assert not entries.edit(session, s3, note="Stop under 92", set_note=True, now=NOW)
    assert entries.edit(session, s3, note="  ", set_note=True, now=NOW)
    with pytest.raises(InvalidEntryError, match="The note is 501 characters"):
        entries.edit(session, s3, note="x" * 501, set_note=True, now=NOW)

    assert trail(session)[1:] == [
        (
            "watchlist_edit",
            isin(3),
            stored("long_term", "manual", "Quality compounder"),
            stored("short_term", "manual", "Quality compounder"),
        ),
        (
            "watchlist_edit",
            isin(3),
            stored("short_term", "manual", "Quality compounder"),
            stored("short_term", "manual", "Stop under 92"),
        ),
        (
            "watchlist_edit",
            isin(3),
            stored("short_term", "manual", "Stop under 92"),
            stored("short_term", "manual"),
        ),
    ]


# A year and more of made-up sessions with gains, losses and gaps between open and close.
SERIES = 300
# Prices come back from `price_bar` with 8 places, so the expected values start from the same.
PLACES = D("0.00000001")


def series_bars(instrument_id: int) -> list[PriceBar]:
    days = weekdays_before(TODAY, SERIES)
    found, previous = [], D(1000).quantize(PLACES)
    for i, day in enumerate(days):
        close = (D(1000 + (i * 37) % 101 - 50 + i // 3) + D(i % 7) / 4).quantize(PLACES)
        high, low = max(previous, close) + 3, min(previous, close) - 3
        found.append(
            PriceBar(
                instrument_id=instrument_id,
                timeframe=Timeframe.DAY,
                starts_at=datetime(day.year, day.month, day.day, tzinfo=IST),
                open=previous,
                high=high,
                low=low,
                close=close,
                volume=1000 + i,
            )
        )
        previous = close
    return found


SERIES_ISIN = isin(990)


@pytest.fixture
def client(clean_ops: Engine, tmp_path: Path) -> Iterator[TestClient]:
    with Session(clean_ops) as session:
        seed(session, RawStore(tmp_path / "raw"))
        series = Instrument(
            isin=SERIES_ISIN, symbol="SERIES", name="Series Ltd", asset_class=AssetClass.EQUITY
        )
        session.add(series)
        session.flush()
        session.add_all(series_bars(series.id))
        session.commit()
    clock = FakeClock(NOW, step=timedelta(0))
    with api_client(create_app(Settings(raw_data_dir=tmp_path), clock=clock)) as client:
        yield client


WATCHABLE = "/api/watchlist/instruments"


def exact(value: Decimal) -> str:
    return f"{value:f}"


def watched_rows(client: TestClient) -> dict[str, dict[str, Any]]:
    found = client.get("/api/watchlist").json()
    return {row["isin"]: row for book in found["books"] for row in book["rows"]}


def test_each_value_is_the_maths_module_over_the_whole_stored_history(client: TestClient) -> None:
    added = client.post("/api/watchlist", json={"isin": SERIES_ISIN, "book": "short_term"})
    assert added.status_code == 200

    row = watched_rows(client)[SERIES_ISIN]

    bars = series_bars(0)
    closes = [b.close for b in bars]
    days = [b.starts_at.date() for b in bars]
    close = closes[-1]
    prices = row["prices"]
    assert (prices["close"], prices["day"], prices["sessions"]) == (
        exact(close),
        days[-1].isoformat(),
        SERIES,
    )
    strength = rsi(closes, 14)[-1].value
    assert strength is not None
    assert prices["rsi_14"]["value"] == exact(strength)
    atr_value = atr([Bar(b.high, b.low, b.close) for b in bars], 14)[-1].value
    assert atr_value is not None
    assert (prices["atr_14"]["value"], prices["atr_14"]["relative"]) == (
        exact(atr_value),
        exact(atr_value / close * 100),
    )
    for period in (50, 200):
        average = ema(closes, period)[-1].value
        assert average is not None
        assert (prices[f"ema_{period}"]["value"], prices[f"ema_{period}"]["relative"]) == (
            exact(average),
            exact((close - average) / average * 100),
        )

    assert prices["change_1d"] == {
        "percent": exact((close - closes[-2]) / closes[-2] * 100),
        "wanted": days[-2].isoformat(),
        "base_day": days[-2].isoformat(),
        "base_close": exact(closes[-2]),
        "reason": None,
    }
    # 19 Nov 2026 back one month is Monday 19 Oct, a session; three months is 19 Aug.
    month = days.index(date(2026, 10, 19))
    assert prices["change_1m"]["base_day"] == "2026-10-19"
    assert prices["change_1m"]["percent"] == exact((close - closes[month]) / closes[month] * 100)
    assert prices["change_3m"]["base_day"] == "2026-08-19"

    year = [b for b in bars if b.starts_at.date() > date(2025, 11, 19)]
    high = max(b.high for b in year)
    low = min(b.low for b in year)
    span = prices["range_52w"]
    assert (span["since"], span["sessions"], span["partial"]) == ("2025-11-19", len(year), False)
    assert (span["high"], span["low"]) == (exact(high), exact(low))
    assert span["from_high"] == exact((close - high) / high * 100)
    assert span["from_low"] == exact((close - low) / low * 100)


def test_each_indicator_carries_its_working_by_session_day(client: TestClient) -> None:
    client.post("/api/watchlist", json={"isin": SERIES_ISIN, "book": "long_term"})

    prices = watched_rows(client)[SERIES_ISIN]["prices"]

    days = weekdays_before(TODAY, SERIES)
    long_average = prices["ema_200"]["working"]
    assert long_average["indicator"] == "EMA(200)"
    assert (long_average["sessions"], long_average["first_day"]) == (SERIES, days[0].isoformat())
    assert long_average["seed"]["first_day"] == days[0].isoformat()
    assert long_average["seed"]["last_day"] == days[199].isoformat()
    assert [step["day"] for step in long_average["steps"]] == [d.isoformat() for d in days[-3:]]
    assert long_average["steps"][-1]["outputs"] == {"ema": prices["ema_200"]["value"]}
    assert set(long_average["steps"][-1]["inputs"]) == {"input", "period", "k", "previous_ema"}
    assert prices["rsi_14"]["working"]["steps"][-1]["outputs"]["rsi"] == prices["rsi_14"]["value"]
    assert prices["atr_14"]["working"]["parameters"] == {"period": 14}


def test_short_and_missing_histories_say_why_and_never_show_zero(
    client: TestClient, clean_ops: Engine
) -> None:
    client.post("/api/watchlist", json={"isin": isin(3), "book": "long_term"})
    client.post("/api/watchlist", json={"isin": isin(4), "book": "long_term"})
    with Session(clean_ops) as session:
        s4 = session.scalars(select(Instrument).where(Instrument.isin == isin(4))).one()
        session.execute(delete(PriceBar).where(PriceBar.instrument_id == s4.id))
        session.commit()

    rows = watched_rows(client)

    short = rows[isin(3)]["prices"]
    assert short["sessions"] == 20
    assert short["ema_200"] == {
        "value": None,
        "relative": None,
        "reason": "EMA(200) needs 200 sessions; 20 are stored.",
        "working": None,
    }
    assert short["ema_50"]["reason"] == "EMA(50) needs 50 sessions; 20 are stored."
    # A flat 100 every session: no gains or losses.
    assert short["rsi_14"]["value"] is None
    assert short["rsi_14"]["reason"] == "No gains or losses in the window, so RSI is undefined."
    assert short["change_1m"]["percent"] is None
    assert short["change_1m"]["reason"] == (
        "No close is stored on 19 Oct 2026 or in the 7 days before it."
    )
    assert short["range_52w"]["partial"] is True
    assert short["stale"] is None
    assert rows[isin(4)]["prices"] is None
    assert rows[isin(4)]["missing"] == (
        "No daily bars are stored for S4, and it is not in Upstox's latest instruments file, so "
        "the daily bars job cannot fetch any."
    )


def test_the_watchlist_groups_rows_by_book_with_their_research_context(
    client: TestClient,
) -> None:
    s2 = isin(2)
    client.post("/api/candidates", json={"isin": s2})
    client.put(
        f"/api/candidates/{s2}/thesis",
        json={"why_company": "Orders.", "why_now": "Starting.", "proves_wrong": "Inflow."},
    )
    client.put(f"/api/candidates/{s2}/state", json={"state": "candidate"})
    client.put(f"/api/candidates/{s2}/state", json={"state": "watchlist"})
    client.post("/api/watchlist", json={"isin": SERIES_ISIN, "book": "short_term", "note": "Gap"})

    found = client.get("/api/watchlist").json()

    assert (found["as_of"], found["cap"], found["watched"]) == ("2026-11-20", 50, 2)
    assert [book["book"] for book in found["books"]] == ["long_term", "short_term"]
    long_term, short_term = (book["rows"] for book in found["books"])
    assert [
        (r["symbol"], r["sector_name"], r["origin"], r["candidate_state"]) for r in long_term
    ] == [("S2", "Capital goods", "candidate", "watchlist")]
    assert [
        (r["symbol"], r["sector_name"], r["origin"], r["candidate_state"], r["note"])
        for r in short_term
    ] == [("SERIES", None, "manual", None, "Gap")]


def test_the_instruments_with_bars_can_be_added(client: TestClient) -> None:
    client.post("/api/watchlist", json={"isin": isin(2), "book": "long_term"})

    found = client.get("/api/watchlist/instruments").json()

    assert len(found) == 11
    assert [row["symbol"] for row in found if row["watched"]] == ["S2"]
    assert found[-1]["symbol"] == "SERIES"
    assert {row["has_bars"] for row in found} == {True}


def test_a_share_upstox_lists_can_be_watched_before_its_bars_arrive(
    client: TestClient, clean_ops: Engine
) -> None:
    with Session(clean_ops) as session:
        list_on_upstox(session, "INE00NEWCO01", "NEWCO", "NEW COMPANY LTD")
        list_on_upstox(session, "INE00NEWCO19", "NEWCO27", "9.5% NCD 2027", series="N0")
        for etf in (GOLDBEES, NIFTYBEES):
            list_on_upstox(session, *etf)
        session.commit()
    client.put(f"/api/instruments/{GOLDBEES[0]}/tracking", json={"asset_class": "gold"})

    offered = {row["symbol"]: row for row in client.get("/api/watchlist/instruments").json()}
    share = client.post("/api/watchlist", json={"isin": "INE00NEWCO01", "book": "long_term"})
    gold = client.post("/api/watchlist", json={"isin": GOLDBEES[0], "book": "long_term"})
    fund = client.post("/api/watchlist", json={"isin": NIFTYBEES[0], "book": "long_term"})
    bond = client.post("/api/watchlist", json={"isin": "INE00NEWCO19", "book": "long_term"})
    unknown = client.post("/api/watchlist", json={"isin": "INE999999990", "book": "long_term"})

    assert (offered["NEWCO"]["has_bars"], offered["NEWCO"]["asset_class"]) == (False, "equity")
    assert (offered["GOLDBEES"]["has_bars"], offered["GOLDBEES"]["asset_class"]) == (
        False,
        "gold",
    )
    assert "NIFTYBEES" not in offered and "NEWCO27" not in offered
    assert share.status_code == gold.status_code == 200
    assert (fund.status_code, fund.json()["detail"]) == (
        422,
        "NIFTYBEES is not a listed share, REIT or InvIT, so it cannot be watched as one. Track "
        "it in Settings as a gold or silver ETF first.",
    )
    assert (bond.status_code, bond.json()["detail"]) == (
        422,
        "NEWCO27 is not a listed share, REIT or InvIT, so it cannot be watched as one.",
    )
    assert (unknown.status_code, unknown.json()["detail"]) == (
        404,
        "No instrument has the ISIN INE999999990, and Upstox's latest instruments file does not "
        "list it.",
    )
    rows = watched_rows(client)
    assert {
        isin: (row["asset_class"], row["prices"], row["missing"]) for isin, row in rows.items()
    } == {
        "INE00NEWCO01": ("equity", None, "Bars arrive with the next daily bars run."),
        GOLDBEES[0]: ("gold", None, "Bars arrive with the next daily bars run."),
    }
    with Session(clean_ops) as session:
        made = session.scalars(select(Instrument).where(Instrument.isin == "INE00NEWCO01")).one()
        assert (made.symbol, made.name, made.tracked_at) == ("NEWCO", "NEW COMPANY LTD", None)
        assert (
            session.scalars(
                select(Instrument).where(Instrument.isin.in_([NIFTYBEES[0], "INE00NEWCO19"]))
            ).all()
            == []
        )


def test_routes_edit_and_remove_and_say_why_they_refuse(
    client: TestClient, clean_ops: Engine
) -> None:
    s2, s3 = isin(2), isin(3)
    client.post("/api/watchlist", json={"isin": s3, "book": "long_term"})
    client.post("/api/candidates", json={"isin": s2})
    client.put(
        f"/api/candidates/{s2}/thesis",
        json={"why_company": "Orders.", "why_now": "Starting.", "proves_wrong": "Inflow."},
    )
    client.put(f"/api/candidates/{s2}/state", json={"state": "candidate"})
    client.put(f"/api/candidates/{s2}/state", json={"state": "watchlist"})

    book = client.patch(f"/api/watchlist/{s3}", json={"book": "short_term"})
    note = client.patch(f"/api/watchlist/{s3}", json={"note": " Under 95 "})
    keep = client.patch(f"/api/watchlist/{s3}", json={"book": "short_term"})
    cleared = client.patch(f"/api/watchlist/{s3}", json={"note": None})
    candidate_off = client.delete(f"/api/watchlist/{s2}")
    removed = client.delete(f"/api/watchlist/{s3}")
    again = client.delete(f"/api/watchlist/{s3}")
    duplicate = client.post("/api/watchlist", json={"isin": s2, "book": "short_term"})
    unknown = client.post("/api/watchlist", json={"isin": "INE999999990", "book": "long_term"})
    not_watched = client.patch(f"/api/watchlist/{isin(5)}", json={"book": "long_term"})

    assert (book.json()["book"], book.json()["note"]) == ("short_term", None)
    assert note.json()["note"] == "Under 95"
    assert keep.json()["note"] == "Under 95"
    assert cleared.json()["note"] is None
    assert (candidate_off.status_code, candidate_off.json()["detail"]) == (
        409,
        "S2 joined from the candidate board. Move it to candidate or rejected there, which "
        "takes it off the watchlist.",
    )
    assert removed.status_code == 200 and removed.json()["removed_at"] is not None
    assert (again.status_code, again.json()["detail"]) == (404, "S3 is not on the watchlist.")
    assert duplicate.status_code == 409
    assert unknown.status_code == 404
    assert not_watched.status_code == 404
    assert [row["isin"] for row in watched_rows(client).values()] == [s2]
    with Session(clean_ops) as session:
        assert [action for action, *_ in trail(session)] == [
            "watchlist_add",
            "watchlist_add",
            "watchlist_edit",
            "watchlist_edit",
            "watchlist_edit",
            "watchlist_remove",
        ]


def test_a_locked_portfolio_does_not_say_which_names_have_bars_stored(
    client: TestClient, clean_ops: Engine
) -> None:
    with Session(clean_ops) as session:
        list_on_upstox(session, "INE00NEWCO01", "NEWCO", "NEW COMPANY LTD")
        list_on_upstox(session, SERIES_ISIN, "SERIES", "Series Ltd")
        session.commit()
    before = {row["symbol"]: row["has_bars"] for row in client.get(WATCHABLE).json()}
    assert (before["SERIES"], before["NEWCO"], before["S1"]) == (True, False, True)

    lock_portfolio(clean_ops)

    # Bars are stored for every name he holds, so only what Upstox lists is offered.
    locked = {row["symbol"]: row["has_bars"] for row in client.get(WATCHABLE).json()}
    assert locked == {"NEWCO": None, "SERIES": None}
