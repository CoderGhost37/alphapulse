"""Nifty 50 P/E, P/B and dividend yield files uploaded by hand: reading their variants, loading
them again or overlapping, and where the latest day sits in its own history.
"""

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from alphapulse.clock import IST
from alphapulse.models import AuditLog, IndexValuation, RawArtifact, ValuationUpload
from alphapulse.raw_store import RawStore
from alphapulse.valuation.history import (
    WINDOWS,
    Missing,
    Reading,
    ValuationFigure,
    figure_history,
    median,
    percentile,
    stored_rows,
)
from alphapulse.valuation.importer import import_valuations
from alphapulse.valuation.parsing import ValuationFileError, parse_valuations

TODAY = date(2026, 11, 21)
NOW = datetime(2026, 11, 21, 10, 0, tzinfo=IST)


def test_the_export_header_with_an_index_column_and_a_title_line_is_read() -> None:
    content = (
        b"NIFTY 50 P/E P/B Div Yield values\r\n"
        b"Index Name,Date,P/E,P/B,Div Yield%\r\n"
        b"NIFTY 50,20-Nov-2026,22.45,3.61,1.28\r\n"
        b"Nifty 50,19 Nov 2026,22.10,3.55,1.30\r\n"
    )
    parsed = parse_valuations(content, today=TODAY)
    assert parsed.header == ["Index Name", "Date", "P/E", "P/B", "Div Yield%"]
    assert [(row.line, row.day, row.pe, row.pb, row.div_yield) for row in parsed.rows] == [
        (3, date(2026, 11, 20), Decimal("22.45"), Decimal("3.61"), Decimal("1.28")),
        (4, date(2026, 11, 19), Decimal("22.10"), Decimal("3.55"), Decimal("1.30")),
    ]
    assert parsed.rejected == []


@pytest.mark.parametrize(
    "content",
    [
        "Date,P/E,P/B,Div Yield\n20-Nov-2026,22.45,3.61,1.28\n",
        "﻿DATE,pe,pb,divYield\n20 Nov 2026,22.45,3.61,1.28\n",
        "Div Yield %,P/B,Date,P/E Ratio\n1.28,3.61,2026-11-20,22.45\n",
        '"Date","PE","PB","Dividend Yield","Notes"\n"20/11/2026","22.45","3.61","1.28%",""\n',
    ],
    ids=["page-names", "script-names-with-bom", "other-order", "quoted-and-extra-column"],
)
def test_column_names_order_and_date_formats_vary(content: str) -> None:
    parsed = parse_valuations(content.encode(), today=TODAY)
    assert [(row.day, row.pe, row.pb, row.div_yield) for row in parsed.rows] == [
        (date(2026, 11, 20), Decimal("22.45"), Decimal("3.61"), Decimal("1.28"))
    ]


def test_a_file_with_only_dates_and_p_e_loads_without_p_b_or_yield() -> None:
    parsed = parse_valuations(b"Date,P/E\n20-Nov-2026,22.45\n", today=TODAY)
    assert [(row.pb, row.div_yield) for row in parsed.rows] == [(None, None)]


def test_each_unreadable_line_is_refused_with_its_reason_and_the_rest_loads() -> None:
    content = (
        b"Index Name,Date,P/E,P/B,Div Yield\n"
        b"NIFTY 50,03-Nov-2026,21.00,3.50,1.30\n"
        b"NIFTY 50,31-Nov-2026,21.00,3.50,1.30\n"
        b"NIFTY 50,04-Nov-2026,abc,3.50,1.30\n"
        b"NIFTY 50,05-Nov-2026,-,3.50,1.30\n"
        b"NIFTY 50,06-Nov-2026,0,3.50,1.30\n"
        b"NIFTY 50,07-Nov-2026,21.1234567,3.50,1.30\n"
        b"NIFTY BANK,10-Nov-2026,15.00,2.10,0.90\n"
        b"NIFTY 50,03-Nov-2026,21.50,3.50,1.30\n"
        b"NIFTY 50,11-Nov-2026\n"
        b"NIFTY 50,23-Nov-2026,21.00,3.50,1.30\n"
        b"NIFTY 50,12-Nov-2026,21.00,3.50,-0.1\n"
        b"\n"
        b"NIFTY 50,13-Nov-2026,21.40,,\n"
    )
    parsed = parse_valuations(content, today=TODAY)
    assert [(row.day, row.pb) for row in parsed.rows] == [
        (date(2026, 11, 3), Decimal("3.50")),
        (date(2026, 11, 13), None),
    ]
    assert [(line.line, line.reason) for line in parsed.rejected] == [
        (3, "date '31-Nov-2026' is not a date like 20-Nov-2026"),
        (4, "P/E 'abc' is not a number"),
        (5, "has no P/E"),
        (6, "P/E 0 is not above 0"),
        (7, "P/E 21.1234567 has more than 6 decimal places"),
        (8, "is for NIFTY BANK, not NIFTY 50"),
        (9, "repeats 03 Nov 2026 from line 2 with other values; the first is kept"),
        (10, "has 2 fields, the header needs 5"),
        (11, "23 Nov 2026 is in the future"),
        (12, "dividend yield -0.1 is below 0"),
    ]
    assert parsed.rejected[1].text == "NIFTY 50,04-Nov-2026,abc,3.50,1.30"


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"Symbol,Close\nNIFTY,24000\n", "no header with a Date and a P/E column"),
        (b"Date,P/E\n", "no line could be read, the file has no data lines"),
        (b"Date,P/E\n20-Nov-2026,x\n", "no line could be read: line 2 P/E 'x' is not a number"),
    ],
)
def test_a_file_with_nothing_readable_loads_nothing(
    session: Session, tmp_path: Path, content: bytes, message: str
) -> None:
    with pytest.raises(ValuationFileError, match=message):
        import_valuations(
            session, RawStore(tmp_path), file_name="bad.csv", content=content, now=NOW
        )
    assert session.scalars(select(RawArtifact)).all() == []
    assert session.scalars(select(ValuationUpload)).all() == []


def year_file(rows: list[tuple[str, str, str, str]]) -> bytes:
    lines = ["Index Name,Date,P/E,P/B,Div Yield%"]
    lines += [f"NIFTY 50,{day},{pe},{pb},{dy}" for day, pe, pb, dy in rows]
    return ("\r\n".join(lines) + "\r\n").encode()


def stored(session: Session) -> list[tuple[date, Decimal, Decimal | None, Decimal | None]]:
    return [(row.day, row.pe, row.pb, row.div_yield) for row in stored_rows(session, "NIFTY 50")]


def test_loading_a_file_again_changes_nothing(session: Session, tmp_path: Path) -> None:
    store = RawStore(tmp_path)
    content = year_file(
        [("18-Nov-2026", "21.90", "3.50", "1.31"), ("19-Nov-2026", "22.10", "3.55", "1.30")]
    )
    first = import_valuations(session, store, file_name="pe.csv", content=content, now=NOW)
    again = import_valuations(session, store, file_name="pe.csv", content=content, now=NOW)

    assert (first.added, first.revised, first.unchanged) == (2, 0, 0)
    assert (again.added, again.revised, again.unchanged) == (0, 0, 2)
    assert stored(session) == [
        (date(2026, 11, 18), Decimal("21.90"), Decimal("3.50"), Decimal("1.31")),
        (date(2026, 11, 19), Decimal("22.10"), Decimal("3.55"), Decimal("1.30")),
    ]
    (artifact,) = session.scalars(select(RawArtifact)).all()
    assert store.read(artifact.sha256) == content
    assert artifact.source == "nse_indices"
    assert session.scalars(select(AuditLog)).all() == []


def test_overlapping_files_add_new_days_and_take_the_later_file_on_a_changed_day(
    session: Session, tmp_path: Path
) -> None:
    store = RawStore(tmp_path)
    older = year_file(
        [("17-Nov-2026", "21.80", "3.48", "1.32"), ("18-Nov-2026", "21.90", "3.50", "1.31")]
    )
    newer = year_file(
        [
            ("18-Nov-2026", "21.90", "3.50", "1.31"),
            ("19-Nov-2026", "22.10", "3.55", "1.30"),
            ("17-Nov-2026", "21.85", "3.48", "1.32"),
        ]
    )
    first = import_valuations(session, store, file_name="a.csv", content=older, now=NOW)
    second = import_valuations(session, store, file_name="b.csv", content=newer, now=NOW)

    assert (second.added, second.revised, second.unchanged) == (1, 1, 1)
    assert [row[:2] for row in stored(session)] == [
        (date(2026, 11, 17), Decimal("21.85")),
        (date(2026, 11, 18), Decimal("21.90")),
        (date(2026, 11, 19), Decimal("22.10")),
    ]
    (audit,) = session.scalars(select(AuditLog)).all()
    assert (audit.action, audit.entity_id) == ("valuation_revise", "NIFTY 50:2026-11-17")
    assert audit.before == {
        "pe": "21.8",
        "pb": "3.48",
        "div_yield": "1.32",
        "upload_id": first.upload_id,
    }
    assert audit.after == {
        "pe": "21.85",
        "pb": "3.48",
        "div_yield": "1.32",
        "upload_id": second.upload_id,
    }
    upload = session.get_one(ValuationUpload, second.upload_id)
    assert (upload.first_day, upload.last_day, upload.rejected) == (
        date(2026, 11, 17),
        date(2026, 11, 19),
        0,
    )


def test_percentile_and_median_on_a_hand_worked_case() -> None:
    values = [Decimal(v) for v in ("18", "20", "22", "22", "25", "30")]
    # Below 22: 18 and 20. Equal: the two 22s. (2 + 2 / 2) / 6 * 100 = 50.
    assert percentile(Decimal(22), values) == (2, 2, Decimal("50.00"))
    # Below 25: four values, one equal. (4 + 0.5) / 6 * 100 = 75.
    assert percentile(Decimal(25), values) == (4, 1, Decimal("75.00"))
    # (5 + 0.5) / 6 * 100 = 91.666, to 2 places.
    assert percentile(Decimal(30), values) == (5, 1, Decimal("91.67"))
    assert median(values) == (Decimal(22), (Decimal(22), Decimal(22)))
    assert median(values[:5]) == (Decimal(22), (Decimal(22),))
    assert median([Decimal("20.5"), Decimal("21.25")]) == (
        Decimal("20.875"),
        (Decimal("20.5"), Decimal("21.25")),
    )


def row(day: date, pe: str, pb: str | None = None) -> IndexValuation:
    return IndexValuation(
        index_code="NIFTY 50",
        day=day,
        pe=Decimal(pe),
        pb=None if pb is None else Decimal(pb),
        div_yield=None,
    )


def test_windows_read_only_as_far_as_the_history_reaches() -> None:
    # Stored from 23 Nov 2016, a Wednesday, so the 10-year window starting 20 Nov 2016 (a
    # Sunday) is within 7 days and counts; a window of the whole history always counts.
    rows = [
        row(date(2016, 11, 23), "20"),
        row(date(2018, 6, 1), "26"),
        row(date(2021, 11, 19), "35"),
        row(date(2021, 11, 22), "24"),
        row(date(2024, 3, 1), "22"),
        row(date(2026, 11, 20), "23"),
    ]
    found = figure_history(ValuationFigure.PE, rows)
    assert (found.day, found.value) == (date(2026, 11, 20), Decimal(23))
    every, ten, five = found.windows
    assert [w.window for w in found.windows] == list(WINDOWS)
    assert isinstance(every, Reading) and isinstance(ten, Reading)
    assert (every.days, every.below, every.equal, every.percentile) == (6, 2, 1, Decimal("41.67"))
    assert (ten.start, ten.first) == (date(2016, 11, 20), date(2016, 11, 23))
    # Five years back is 20 Nov 2021, so 19 Nov 2021's 35 is out: 24, 22 and 23.
    assert isinstance(five, Reading)
    assert (five.start, five.first, five.days) == (date(2021, 11, 20), date(2021, 11, 22), 3)
    assert (five.below, five.percentile, five.median) == (1, Decimal("50.00"), Decimal(23))
    assert (five.low, five.high) == (Decimal(22), Decimal(24))

    short = figure_history(ValuationFigure.PE, rows[2:])
    assert isinstance(short.windows[1], Missing)
    assert short.windows[1].reason == (
        "The stored history starts on 19 Nov 2021, so it does not reach 10 years back to "
        "20 Nov 2016."
    )
    assert isinstance(short.windows[2], Reading)


def test_a_figure_missing_on_the_latest_day_is_not_taken_from_an_earlier_one() -> None:
    rows = [row(date(2026, 11, 19), "22", "3.5"), row(date(2026, 11, 20), "23")]
    pb = figure_history(ValuationFigure.PB, rows)
    assert (pb.day, pb.value, pb.windows) == (date(2026, 11, 20), None, [])
