from datetime import date
from pathlib import Path

import pytest
from company_seed import EARLY, add_bonus, add_members, artifact
from sqlalchemy import select
from sqlalchemy.orm import Session
from upstox_listing import list_on_upstox

from alphapulse.corporate_actions.importer import Imported, import_nse_file
from alphapulse.corporate_actions.nse_file import (
    FileAction,
    NseFileError,
    Purpose,
    ReadPurpose,
    parse_nse_file,
    read_purpose,
)
from alphapulse.models import ActionFile, FiledAction, Instrument, RawArtifact
from alphapulse.models.enums import ListedAction, Source
from alphapulse.raw_store import RawStore

BONUS, SPLIT = ListedAction.BONUS, ListedAction.SPLIT
HEADER = (
    '"SYMBOL","COMPANY NAME","SERIES","PURPOSE","FACE VALUE","EX-DATE","RECORD DATE",'
    '"BOOK CLOSURE START DATE","BOOK CLOSURE END DATE"'
)


def nse_csv(*lines: tuple[str, str, str]) -> bytes:
    """NSE's file as downloaded: a byte-order mark, every field quoted, `-` for empty, and
    each line `(symbol, purpose, ex-date)`.
    """
    rows = [
        f'"{symbol}","{symbol} Limited","EQ","{purpose}","1","{ex_date}","{ex_date}","-","-"'
        for symbol, purpose, ex_date in lines
    ]
    return ("﻿" + "\n".join([HEADER, *rows])).encode()


@pytest.mark.parametrize(
    ("purpose", "actions"),
    [
        ("Bonus 1:1", [FileAction(BONUS, 1, 1)]),
        ("Bonus 4:1", [FileAction(BONUS, 1, 4)]),
        ("Bonus 3 : 2", [FileAction(BONUS, 2, 3)]),
        (
            "Face Value Split (Sub-Division) - From Rs 2 Per Share To Rs 1 Per Share",
            [FileAction(SPLIT, 1, 2)],
        ),
        ("Face Value Split From Rs.10/- To Rs.2/-", [FileAction(SPLIT, 2, 10)]),
        (
            "Face Value Split (Sub-Division) - From Rs 10/- Per Share To Re 1/- Per Share",
            [FileAction(SPLIT, 1, 10)],
        ),
        ("Face Value Split From Rs 2/- To Re 0.50/-", [FileAction(SPLIT, 1, 4)]),
        (
            "Bonus 1:1 And Face Value Split (Sub-Division) - From Rs 10/- Per Share To Rs 5/- Per "
            "Share",
            [FileAction(BONUS, 1, 1), FileAction(SPLIT, 5, 10)],
        ),
    ],
)
def test_a_purpose_states_its_bonus_or_split(purpose: str, actions: list[FileAction]) -> None:
    assert read_purpose(purpose).actions == tuple(actions)


@pytest.mark.parametrize(
    ("purpose", "problem"),
    [
        (
            "Bonus 1:1 And Face Value Split",
            "a split is named without both face values, such as From Rs 10 To Rs 2",
        ),
        ("Bonus Issue", "a bonus is named without its ratio, such as Bonus 1:1"),
        ("Bonus 0:1", "the bonus ratio 0:1 has a 0"),
        (
            "Face Value Split From Rs 1 To Rs 10",
            "a split from Rs 1 to Rs 10 does not lower the face value",
        ),
        (
            "Consolidation Of Shares From Re 1 To Rs 10",
            "a consolidation of shares is not read; enter it by hand if you hold the share",
        ),
    ],
)
def test_a_bonus_or_split_that_cannot_be_read_says_why_and_states_nothing(
    purpose: str, problem: str
) -> None:
    found = read_purpose(purpose)

    assert (found.purpose, found.actions, found.problem) == (Purpose.SHARE_ACTION, (), problem)


@pytest.mark.parametrize(
    ("purpose", "kind"),
    [
        ("Special Dividend - Rs 5 Per Share", Purpose.DIVIDEND),
        ("Annual General Meeting/Dividend - Rs 19.50 Per Share", Purpose.DIVIDEND),
        ("Rights 1:15 @ Premium Rs 1247/-", Purpose.OTHER),
        ("Bonus Debentures", Purpose.OTHER),
        ("Buy Back", Purpose.OTHER),
    ],
)
def test_other_purposes_are_only_counted(purpose: str, kind: Purpose) -> None:
    assert read_purpose(purpose) == ReadPurpose(kind)


def test_the_file_is_read_by_column_name_in_any_order() -> None:
    content = (
        b"Ex Date,Purpose,Series,Symbol\n"
        b"28-Oct-2024, Bonus 1:1,EQ,RELIANCE\n"
        b"25-Jul-2025,Special Dividend - Rs 5 Per Share,EQ,HDFCBANK\n"
    )

    found = parse_nse_file(content)

    (line,) = found.share_lines
    assert (found.lines, found.dividends, found.other) == (2, 1, 0)
    assert (line.line, line.symbol, line.purpose, line.ex_date, line.record_date) == (
        2,
        "RELIANCE",
        "Bonus 1:1",
        date(2024, 10, 28),
        None,
    )


def test_a_line_without_a_readable_ex_date_is_kept_with_the_reason() -> None:
    found = parse_nse_file(nse_csv(("ABC", "Bonus 1:1", "31-Feb-2025"), ("XYZ", "Bonus 1:1", "-")))

    assert [(line.problem, line.actions) for line in found.share_lines] == [
        ("the ex-date '31-Feb-2025' is not a date such as 26-Aug-2025", ()),
        ("the line has no ex-date", ()),
    ]


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"Symbol,Name\nABC,Abc\n", "needs SYMBOL, PURPOSE and EX-DATE columns"),
        (HEADER.encode(), "has a header and no lines"),
        (b"\xff\xfe", "not UTF-8"),
    ],
)
def test_a_file_that_is_not_nses_is_refused_whole(content: bytes, message: str) -> None:
    with pytest.raises(NseFileError, match=message):
        parse_nse_file(content)


@pytest.fixture
def store(tmp_path: Path) -> RawStore:
    return RawStore(tmp_path / "raw")


def load(session: Session, store: RawStore, content: bytes, name: str = "CF-CA.csv") -> Imported:
    return import_nse_file(session, store, file_name=name, content=content, now=EARLY)


def filed(session: Session) -> list[tuple[str | None, ListedAction, date, int, int, int]]:
    return [
        (symbol, row.kind, row.ex_date, row.ratio_from, row.ratio_to, row.line)
        for row, symbol in session.execute(
            select(FiledAction, Instrument.symbol)
            .join(Instrument)
            .order_by(FiledAction.ex_date, FiledAction.kind)
        )
    ]


def test_bonuses_and_splits_are_stored_by_symbol_and_the_rest_counted(
    session: Session, store: RawStore
) -> None:
    add_members(session, store, ["it", "it"])
    content = nse_csv(
        ("S1", "Bonus 1:1", "26-Aug-2025"),
        ("S2", "Face Value Split From Rs.10/- To Rs.2/-", "16-Jun-2015"),
        ("S1", "Special Dividend - Rs 5 Per Share", "25-Jul-2025"),
        ("S2", "Rights 1:15 @ Premium Rs 1247/-", "08-Jun-2020"),
    )

    imported = load(session, store, content)

    upload = imported.file
    assert filed(session) == [
        ("S2", SPLIT, date(2015, 6, 16), 2, 10, 3),
        ("S1", BONUS, date(2025, 8, 26), 1, 1, 2),
    ]
    assert (upload.lines, upload.added, upload.dividends, upload.other, upload.problems) == (
        4,
        2,
        1,
        1,
        [],
    )
    raw = session.get_one(RawArtifact, upload.raw_artifact_id)
    assert (raw.source, raw.name, store.read(raw.sha256)) == (Source.NSE_FILE, "CF-CA.csv", content)


def test_a_symbol_no_instrument_carries_is_joined_through_upstoxs_catalogue(
    session: Session, store: RawStore
) -> None:
    (company,) = add_members(session, store, ["it"])
    isin = session.get_one(Instrument, company).isin
    list_on_upstox(session, isin, "NEWNAME")

    load(session, store, nse_csv(("NEWNAME", "Bonus 1:1", "28-Oct-2024")))

    assert [row.instrument_id for row in session.scalars(select(FiledAction))] == [company]


def test_every_line_that_cannot_be_read_or_matched_is_kept_with_its_reason(
    session: Session, store: RawStore
) -> None:
    add_members(session, store, ["it"])

    upload = load(
        session,
        store,
        nse_csv(
            ("S1", "Bonus 1:1 And Face Value Split", "26-Aug-2025"),
            ("OLDNAME", "Bonus 1:1", "28-Oct-2024"),
        ),
    ).file

    assert (upload.added, filed(session)) == (0, [])
    assert upload.problems == [
        {
            "line": 2,
            "symbol": "S1",
            "purpose": "Bonus 1:1 And Face Value Split",
            "ex_date": "26-Aug-2025",
            "reason": "a split is named without both face values, such as From Rs 10 To Rs 2",
        },
        {
            "line": 3,
            "symbol": "OLDNAME",
            "purpose": "Bonus 1:1",
            "ex_date": "28-Oct-2024",
            "reason": "no instrument AlphaPulse keeps has the NSE symbol OLDNAME; a renamed "
            "company is listed under its old symbol",
        },
    ]
    assert session.scalars(select(ActionFile.problems)).one() == upload.problems


def test_an_action_upstox_lists_with_the_same_factor_is_not_stored_again(
    session: Session, store: RawStore
) -> None:
    (company,) = add_members(session, store, ["it"])
    add_bonus(session, artifact(session, store), company, date(2025, 11, 26))

    imported = load(session, store, nse_csv(("S1", "Bonus 1:1", "26-Nov-2025")))

    assert (imported.file.listed_by_upstox, imported.file.added, imported.disputes) == (1, 0, ())
    assert filed(session) == []


def test_an_action_upstox_states_otherwise_is_stored_and_the_dispute_shown(
    session: Session, store: RawStore
) -> None:
    (company,) = add_members(session, store, ["it"])
    add_bonus(session, artifact(session, store), company, date(2025, 11, 26))

    imported = load(session, store, nse_csv(("S1", "Bonus 2:1", "26-Nov-2025")))

    (dispute,) = imported.disputes
    assert imported.file.added == 1
    assert dispute.text() == (
        "Upstox lists a 1:1 bonus, ex-date 26 Nov 2025; an NSE file lists a 2:1 bonus, ex-date "
        "26 Nov 2025. They disagree, so none is used"
    )


def test_an_ex_date_a_few_days_off_upstoxs_is_a_dispute(session: Session, store: RawStore) -> None:
    (company,) = add_members(session, store, ["it"])
    add_bonus(session, artifact(session, store), company, date(2025, 11, 26))

    (dispute,) = load(session, store, nse_csv(("S1", "Bonus 1:1", "27-Nov-2025"))).disputes

    assert dispute.ex_dates == (date(2025, 11, 26), date(2025, 11, 27))


def test_a_second_upload_of_the_same_actions_stores_nothing_new(
    session: Session, store: RawStore
) -> None:
    add_members(session, store, ["it"])
    content = nse_csv(("S1", "Bonus 1:1", "26-Aug-2025"))
    load(session, store, content)

    again = load(session, store, content, name="again.csv").file

    assert (again.added, again.already_stored, len(filed(session))) == (0, 1, 1)
