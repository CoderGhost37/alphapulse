"""AMFI's TER workbook: reading AMFI's own rows, and the `amfi_ter` job end to end against
Postgres with AMFI played by a mock transport.
"""

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import httpx2
import pytest
from conftest import FakeClock
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session
from ter_workbook import MASTER, fixture_rows, month_workbook, workbook

from alphapulse.amfi.http import amfi_client
from alphapulse.amfi.ter import (
    LAYOUTS,
    MASTER_URL,
    Component,
    TerFormatError,
    month_rows,
    name_key,
    parse_master,
    parse_ter,
)
from alphapulse.amfi.ter_job import ingest_ter
from alphapulse.clock import IST
from alphapulse.jobs.job import Job, JobContext
from alphapulse.jobs.registry import JOBS
from alphapulse.jobs.runner import Runner, RunResult
from alphapulse.models import AmfiTer, AmfiTerFile, AmfiTerLine, AmfiTerLink, AuditLog, Scheme
from alphapulse.models.enums import JobStatus, SchemePlan
from alphapulse.raw_store import XLSX_MEDIA_TYPE, RawStore

NOV = date(2026, 11, 1)
MAR = date(2026, 3, 1)
SATURDAY = datetime(2026, 11, 21, 8, 0, tzinfo=IST)
PPFAS = ("PPFA/O/E/FCF/13/04/0001", "parag parikh flexi cap fund")


def test_a_month_reads_every_row_of_amfis_file() -> None:
    parsed = parse_ter(month_workbook("11-2026"), NOV)

    assert parsed.layout == "ber"
    assert parsed.data_rows == len(fixture_rows("11-2026")) == 41
    assert parsed.problems == {}
    chosen = month_rows(parsed.rows)
    assert set(chosen.rows) == {
        ("360O/O/H/BHF/23/07/0007", "360 one balanced hybrid fund"),
        PPFAS,
        ("ZERO/O/D/ONF/24/09/0007", "zerodha case overnight fund"),
    }
    ppfas = chosen.rows[PPFAS]
    # The latest TER date the file has for the scheme, after its TER fell on 4 Nov.
    assert ppfas.ter_date == date(2026, 11, 19)
    assert (ppfas.regular_base, ppfas.regular_total) == (Decimal("1.04"), Decimal("1.29"))
    assert (ppfas.direct_base, ppfas.direct_total) == (Decimal("0.52"), Decimal("0.68"))
    assert ppfas.components[0] == Component("regular", "Brokerage cost (%)", Decimal("0.01"))
    assert [c.label for c in ppfas.components[:3]] == [
        "Brokerage cost (%)",
        "Transaction Cost incurred for the purpose of execution of trade (%)",
        "Statutory Levies (including GST) (%)",
    ]


def test_the_layout_before_april_2026_keeps_its_parts_and_a_negative_gst() -> None:
    parsed = parse_ter(month_workbook("03-2026"), MAR)

    assert parsed.layout == "base_ter"
    assert parsed.problems == {}
    chosen = month_rows(parsed.rows)
    motilal = next(row for line, row in chosen.rows.items() if line[0].startswith("MOTO"))
    assert Component("regular", "GST (%)", Decimal("-0.01")) in motilal.components
    # AMFI filed two Groww schemes under one NSDL code; they stay two lines.
    groww = sorted(key for code, key in chosen.rows if code == "GROW/O/O/EIN/24/04/0014")
    assert groww == [
        "groww nifty 1d rate liquid etf",
        "groww nifty non cyclical consumer index fund",
    ]


def test_rows_that_cannot_be_read_are_counted_never_guessed() -> None:
    good = fixture_rows("11-2026")[0]
    rows = [
        good,
        (None, *good[1:]),
        (good[0], good[1], good[2], good[3], "46357", *good[5:]),
        (*good[:5], "1.2.3", *good[6:]),
        (*good[:9], "-1", *good[10:]),
    ]

    parsed = parse_ter(workbook(rows), NOV)

    assert len(parsed.rows) == 1
    assert parsed.problems == {
        "no_scheme_code": 1,
        "date_outside_month": 1,
        "unreadable_value": 2,
    }


def test_two_rows_that_disagree_on_a_lines_latest_date_leave_the_line_out() -> None:
    first = fixture_rows("11-2026")[19]
    other = (*first[:9], "2.20", *first[10:])

    chosen = month_rows(parse_ter(workbook([first, other]), NOV).rows)

    assert chosen.rows == {}
    assert chosen.conflicting == (("360O/O/H/BHF/23/07/0007", "360 one balanced hybrid fund"),)


def test_an_unknown_header_is_refused() -> None:
    header = (*LAYOUTS["ber"][:14], "Direct Plan - Total Expense (%)")

    with pytest.raises(TerFormatError, match="not a known layout"):
        parse_ter(workbook([], header=header), NOV)


def test_names_match_the_master_by_letters_and_digits() -> None:
    assert name_key("Edelweiss BSE LargeMid (60:40) Stable dividend 50 ETF") == name_key(
        "Edelweiss BSE LargeMid (60 40) Stable dividend 50 ETF"
    )
    assert name_key("BANDHAN  Nifty  Fund") == "bandhan nifty fund"
    assert name_key("Nifty 50 Fund") != name_key("Nifty 500 Fund")


def test_the_master_groups_codes_by_scheme_name() -> None:
    groups = parse_master(MASTER)

    assert groups["parag parikh flexi cap fund"].codes == {122639, 122640, 153964, 153965}
    assert groups["parag parikh flexi cap fund"].amcs == {"PPFAS Asset Management Pvt. Ltd."}
    with pytest.raises(TerFormatError, match="header"):
        parse_master(MASTER.replace(b"Scheme Name", b"Name", 1))


class FakeAmfi:
    """Serves the scheme master and a TER workbook per month; any other month is empty."""

    def __init__(self) -> None:
        self.months = {"11-2026": month_workbook("11-2026"), "03-2026": month_workbook("03-2026")}
        self.master = MASTER
        self.requested: list[str] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        if str(request.url) == MASTER_URL:
            self.requested.append("master")
            return httpx2.Response(200, content=self.master, headers={"Content-Type": "text/csv"})
        month = request.url.params["Month"]
        self.requested.append(month)
        body = self.months.get(month, workbook([]))
        return httpx2.Response(200, content=body, headers={"Content-Type": XLSX_MEDIA_TYPE})


class Harness:
    def __init__(self, engine: Engine, root: Path) -> None:
        self.engine = engine
        self.store = RawStore(root)
        self.amfi = FakeAmfi()
        self.runner = Runner(engine, clock=FakeClock(SATURDAY))
        self.slept: list[float] = []

    def run(self) -> RunResult:
        def body(context: JobContext) -> int:
            with amfi_client(httpx2.MockTransport(self.amfi)) as client:
                return ingest_ter(
                    context,
                    client,
                    self.store,
                    months_back=8,
                    delay_seconds=1.5,
                    sleep=self.slept.append,
                )

        return self.runner.run_now(Job("amfi_ter", "test", JOBS["amfi_ter"].schedule, body))


def add_schemes(engine: Engine) -> None:
    with Session(engine) as session:
        for code, name, plan in (
            (122639, "Parag Parikh Flexi Cap Fund - Direct Plan - Growth", SchemePlan.DIRECT),
            (122640, "Parag Parikh Flexi Cap Fund - Regular Plan - Growth", SchemePlan.REGULAR),
            (152075, "360 ONE Balanced Hybrid Fund - Regular Plan - Growth", SchemePlan.REGULAR),
            (152891, "Groww Nifty 1D Rate Liquid ETF", None),
        ):
            session.add(Scheme(amfi_code=code, name=name, plan=plan, option="Growth", amc="AMC"))
        session.commit()


@pytest.fixture
def harness(clean_ops: Engine, tmp_path: Path) -> Harness:
    add_schemes(clean_ops)
    return Harness(clean_ops, tmp_path)


def ter_of(session: Session, line: tuple[str, str], month: date) -> AmfiTer:
    return session.scalars(
        select(AmfiTer)
        .join(AmfiTerLine)
        .where(
            AmfiTerLine.nsdl_code == line[0],
            AmfiTerLine.name_key == line[1],
            AmfiTer.month == month,
        )
    ).one()


def test_the_first_run_fetches_every_month_of_the_window_and_matches_schemes(
    harness: Harness,
) -> None:
    result = harness.run()

    assert result.status is JobStatus.SUCCEEDED
    assert harness.amfi.requested == [
        "master",
        *(f"{month:02d}-2026" for month in range(3, 12)),
    ]
    assert harness.slept == [1.5] * 9
    with Session(harness.engine) as session:
        files = {f.month: f for f in session.scalars(select(AmfiTerFile))}
        assert len(files) == 9
        assert [m for m, f in sorted(files.items()) if not f.complete] == [NOV]
        november = files[NOV]
        assert (november.data_rows, november.lines, november.matched_lines) == (41, 3, 2)
        assert november.last_ter_date == date(2026, 11, 20)
        assert november.unmatched == [
            {
                "nsdl_code": "ZERO/O/D/ONF/24/09/0007",
                "name": "Zerodha CASE Overnight Fund",
                "reason": "not_in_scheme_master",
            }
        ]
        assert november.changes == {
            "added": 3,
            "advanced": 0,
            "revised": 0,
            "unchanged": 0,
            "older": 0,
        }
        reasons = {item["name"]: item["reason"] for item in files[MAR].unmatched}
        assert reasons == {
            "Groww Nifty Non-Cyclical Consumer Index Fund": "no_stored_scheme",
            "Motilal Oswal Asset Allocation Fund of Fund- Aggressive": "not_in_scheme_master",
        }
        ppfas = ter_of(session, PPFAS, NOV)
        assert (ppfas.ter_date, ppfas.regular_total, ppfas.direct_total) == (
            date(2026, 11, 19),
            Decimal("1.29"),
            Decimal("0.68"),
        )
        linked = session.scalars(
            select(Scheme.amfi_code)
            .join(AmfiTerLink, AmfiTerLink.scheme_id == Scheme.id)
            .join(AmfiTerLine)
            .where(AmfiTerLine.nsdl_code == PPFAS[0])
        ).all()
        assert sorted(linked) == [122639, 122640]
    # 3 + 4 TER rows, 4 links (2 PPFAS, 360 ONE twice: March and November share its line).
    assert result.rows_changed == 3 + 4 + 2 + 1 + 1


def test_a_rerun_fetches_only_the_open_month_and_changes_nothing(harness: Harness) -> None:
    harness.run()
    harness.amfi.requested.clear()

    result = harness.run()

    assert harness.amfi.requested == ["master", "11-2026"]
    assert result.rows_changed == 0
    with Session(harness.engine) as session:
        latest = session.scalars(select(AmfiTerFile).order_by(AmfiTerFile.id.desc())).first()
        assert latest is not None
        assert latest.changes["unchanged"] == 3


def test_a_changed_value_for_the_same_day_is_a_revision_kept_in_the_audit_log(
    harness: Harness,
) -> None:
    harness.run()
    rows = fixture_rows("11-2026")
    last = max(i for i, row in enumerate(rows) if row[0] == PPFAS[0])
    rows[last] = (*rows[last][:14], "0.66")
    harness.amfi.months["11-2026"] = workbook(rows)

    result = harness.run()

    assert result.rows_changed == 1
    with Session(harness.engine) as session:
        assert ter_of(session, PPFAS, NOV).direct_total == Decimal("0.66")
        (audit,) = session.scalars(select(AuditLog).where(AuditLog.action == "ter_revised"))
        assert audit.before is not None
        assert audit.after is not None
        assert audit.entity_id == f"{PPFAS[0]}:2026-11-01"
        assert audit.before["direct_total"] == "0.680000"
        assert audit.after["direct_total"] == "0.66"
        assert audit.before["ter_date"] == audit.after["ter_date"] == "2026-11-19"


def test_a_later_ter_date_advances_the_month_without_a_revision(harness: Harness) -> None:
    harness.run()
    rows = fixture_rows("11-2026")
    last = max(i for i, row in enumerate(rows) if row[0] == PPFAS[0])
    rows.append((*rows[last][:4], "46346", *rows[last][5:9], "1.31", *rows[last][10:]))
    harness.amfi.months["11-2026"] = workbook(rows)

    result = harness.run()

    assert result.rows_changed == 1
    with Session(harness.engine) as session:
        ppfas = ter_of(session, PPFAS, NOV)
        assert (ppfas.ter_date, ppfas.regular_total) == (date(2026, 11, 20), Decimal("1.31"))
        assert session.scalars(select(AuditLog).where(AuditLog.action == "ter_revised")).all() == []


def test_a_file_in_an_unknown_layout_fails_the_run_and_names_the_kept_file(
    harness: Harness,
) -> None:
    harness.amfi.months["11-2026"] = workbook([], header=("NSDL Scheme Code",))

    result = harness.run()

    assert result.status is JobStatus.FAILED
    assert result.error is not None
    assert "not a known layout" in result.error
    assert str(harness.store.root) in result.error
    with Session(harness.engine) as session:
        # The months before it were stored, each committed on its own.
        assert len(session.scalars(select(AmfiTerFile)).all()) == 8
