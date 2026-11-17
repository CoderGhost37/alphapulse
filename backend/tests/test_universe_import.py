"""Loading index constituent files: sectors, instruments and membership through time."""

import hashlib
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from alphapulse.models import (
    AuditLog,
    IndexImport,
    IndexMembership,
    Instrument,
    InstrumentSector,
    RawArtifact,
    Sector,
)
from alphapulse.models.enums import SectorBasis, Source
from alphapulse.raw_store import RawStore
from alphapulse.universe.importer import (
    NIFTY_500,
    ConstituentFileError,
    ImportResult,
    import_constituents,
)
from alphapulse.universe.sectors import SECTORS, UnknownIndustryError, place

FILE = (Path(__file__).parent / "fixtures" / "universe" / "ind_nifty500list.csv").read_bytes()
HEADER = b"Company Name,Industry,Symbol,Series,ISIN Code\n"
NOW = datetime(2026, 11, 17, 11, 0, tzinfo=UTC)
HDFC_BANK = "INE040A01034"
BSE = "INE118H01025"


def without(isin: str) -> bytes:
    lines = [line for line in FILE.splitlines(keepends=True) if isin.encode() not in line]
    assert len(lines) == FILE.count(b"\n") - 1
    return b"".join(lines)


def run(session: Session, store: RawStore, content: bytes, as_of: date) -> ImportResult:
    return import_constituents(
        session,
        store,
        index_code=NIFTY_500,
        as_of=as_of,
        file_name="ind_nifty500list.csv",
        content=content,
        now=NOW,
    )


@pytest.fixture
def session(clean_ops: Engine) -> Iterator[Session]:
    """A session on emptied tables, since a file only loads after the last one's date. It is
    closed, rolling back, before `clean_ops` empties the tables again.
    """
    with Session(clean_ops) as session:
        yield session


@pytest.fixture
def store(tmp_path: Path) -> RawStore:
    return RawStore(tmp_path)


def test_every_nse_industry_but_financial_services_maps_to_exactly_one_sector() -> None:
    industries = [s.nse_industry for s in SECTORS if s.nse_industry != "Financial Services"]
    assert len(industries) == len(set(industries))
    assert len({s.code for s in SECTORS}) == len(SECTORS)


@pytest.mark.parametrize(
    ("name", "sector", "matched"),
    [
        ("AU Small Finance Bank Ltd.", "banks", "Bank"),
        ("State Bank of India", "banks", "Bank"),
        ("The New India Assurance Company Ltd.", "insurance", "Assurance"),
        ("HDFC Life Insurance Company Ltd.", "insurance", "Insurance"),
        ("Nippon Life India Asset Management Ltd.", "capital_markets", "Asset Management"),
        ("Aditya Birla Sun Life AMC Ltd.", "capital_markets", "AMC"),
        ("Multi Commodity Exchange of India Ltd.", "capital_markets", "Exchange"),
        ("360 ONE WAM Ltd.", "capital_markets", "WAM"),
    ],
)
def test_financial_services_names_are_placed_by_rule(name: str, sector: str, matched: str) -> None:
    placement = place(name, "Financial Services")

    assert (placement.sector_code, placement.basis) == (sector, SectorBasis.NAME_RULE)
    assert repr(matched) in placement.reason


def test_a_financial_name_no_rule_matches_defaults_to_nbfc_and_says_so() -> None:
    placement = place("BSE Ltd.", "Financial Services")

    assert (placement.sector_code, placement.basis) == ("nbfc", SectorBasis.NAME_RULE)
    assert "no name rule matched" in placement.reason


def test_other_industries_follow_nse_without_a_rule() -> None:
    placement = place("Bank of Something Steel", "Metals & Mining")

    assert (placement.sector_code, placement.basis) == ("metals_mining", SectorBasis.INDUSTRY)


def test_the_first_file_loads_every_member_its_instrument_and_sector(
    session: Session, store: RawStore, tmp_path: Path
) -> None:
    result = run(session, store, FILE, date(2026, 11, 17))

    assert (result.members, result.added, result.removed, result.skipped) == (500, 500, 0, 1)
    assert sum(result.sectors.values()) == 500
    assert session.scalar(select(Instrument.id).where(Instrument.symbol == "DUMMYHEG")) is None
    assert result.sectors["it"] == 25
    financial = sum(
        result.sectors[code] for code in ("banks", "nbfc", "insurance", "capital_markets")
    )
    assert financial == 98
    assert result.to_review == 98
    assert session.scalar(select(Sector.name).where(Sector.code == "fmcg")) == "FMCG"
    bank = session.scalars(select(Instrument).where(Instrument.isin == HDFC_BANK)).one()
    assert (bank.symbol, bank.name) == ("HDFCBANK", "HDFC Bank Ltd.")
    assert session.get_one(InstrumentSector, bank.id).sector_code == "banks"
    record = session.get_one(IndexImport, result.import_id)
    artifact = session.get_one(RawArtifact, record.raw_artifact_id)
    assert (artifact.source, artifact.sha256) == (
        Source.NSE_INDICES,
        hashlib.sha256(FILE).hexdigest(),
    )
    assert (tmp_path / artifact.sha256[:2] / artifact.sha256).read_bytes() == FILE


def test_a_later_file_closes_leavers_and_opens_joiners_on_its_date(
    session: Session, store: RawStore
) -> None:
    run(session, store, without(BSE), date(2026, 9, 30))

    result = run(session, store, without(HDFC_BANK), date(2026, 11, 17))

    assert (result.added, result.removed, result.members) == (1, 1, 499)

    def spans(isin: str) -> list[tuple[date, date | None]]:
        return list(
            session.execute(
                select(IndexMembership.valid_from, IndexMembership.valid_to)
                .join(Instrument)
                .where(Instrument.isin == isin)
            ).all()
        )

    assert spans(HDFC_BANK) == [(date(2026, 9, 30), date(2026, 11, 17))]
    assert spans(BSE) == [(date(2026, 11, 17), None)]


def test_files_must_arrive_in_date_order(session: Session, store: RawStore) -> None:
    run(session, store, FILE, date(2026, 11, 17))

    with pytest.raises(ConstituentFileError, match="date order"):
        run(session, store, FILE, date(2026, 11, 17))


def test_a_sector_set_by_hand_survives_the_next_import(session: Session, store: RawStore) -> None:
    run(session, store, FILE, date(2026, 9, 30))
    bse = session.scalars(select(Instrument).where(Instrument.isin == BSE)).one()
    placement = session.get_one(InstrumentSector, bse.id)
    placement.sector_code, placement.basis = "capital_markets", SectorBasis.MANUAL

    result = run(session, store, FILE, date(2026, 11, 17))

    assert session.get_one(InstrumentSector, bse.id).sector_code == "capital_markets"
    assert result.to_review == 97


def test_each_placement_is_audited_once(session: Session, store: RawStore) -> None:
    run(session, store, FILE, date(2026, 9, 30))
    run(session, store, FILE, date(2026, 11, 17))

    entries = list(session.scalars(select(AuditLog).where(AuditLog.entity_id == HDFC_BANK)))
    assert [(e.action, e.before, e.after) for e in entries] == [
        ("place_in_sector", None, {"sector": "banks", "basis": "name_rule"})
    ]


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"Symbol,ISIN\nTCS,INE467B01029\n", "expected the header"),
        (HEADER, "no constituents"),
        (HEADER + b"X Ltd.,Capital Goods,X,EQ,US0378331005\n", "not an Indian ISIN"),
        (
            HEADER + b"X Ltd.,Capital Goods,X,EQ,INE467B01029\nY Ltd.,Power,Y,EQ,INE467B01029\n",
            "listed twice",
        ),
    ],
)
def test_a_file_that_cannot_be_trusted_loads_nothing(
    session: Session, store: RawStore, content: bytes, message: str
) -> None:
    with pytest.raises(ConstituentFileError, match=message):
        run(session, store, content, date(2026, 11, 17))
    assert session.scalar(select(IndexImport.id)) is None


def test_an_industry_with_no_sector_stops_the_import(session: Session, store: RawStore) -> None:
    content = HEADER + b"X Ltd.,Space Mining,X,EQ,INE467B01029\n"

    with pytest.raises(UnknownIndustryError, match="Space Mining"):
        run(session, store, content, date(2026, 11, 17))


def test_the_cli_imports_a_file(clean_ops: Engine, tmp_path: Path) -> None:
    from alphapulse.processes import main

    path = tmp_path / "ind_nifty500list.csv"
    path.write_bytes(FILE)
    with pytest.raises(SystemExit) as exit_info:
        main(["universe", "import", "--as-of", "2026-11-17", str(path)])
    assert exit_info.value.code == 0
    with Session(clean_ops) as session:
        assert session.scalar(select(IndexImport.members)) == 500
