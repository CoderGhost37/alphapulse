"""The AMFI parser against the spike's real fixtures, byte for byte, and against broken input."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from alphapulse.amfi.parse import (
    HISTORY,
    NAVALL,
    HeaderMismatchError,
    NavRow,
    ParsedFile,
    ProblemKind,
    parse,
)
from alphapulse.models.enums import SchemePlan

FIXTURES = Path(__file__).parent / "fixtures" / "amfi"
NAVALL_HEADER = (
    b"Scheme Code;ISIN Div Payout/ ISIN Growth;ISIN Div Reinvestment;Scheme Name;Plan;Option;"
    b"Net Asset Value;Date\r\n"
)


@pytest.fixture(scope="module")
def navall() -> ParsedFile:
    return parse((FIXTURES / "navall-sample.txt").read_bytes(), NAVALL)


def row(parsed: ParsedFile, code: int) -> NavRow:
    (found,) = [r for r in parsed.rows if r.scheme.amfi_code == code]
    return found


def navall_body(*lines: str) -> bytes:
    return NAVALL_HEADER + "".join(f"{line}\r\n" for line in lines).encode()


def test_the_sample_parses_every_data_row_and_skips_space_separators(navall: ParsedFile) -> None:
    assert len(navall.rows) == 149
    assert navall.problem_counts() == {"invalid_isin": 5, "zero_nav": 21}
    assert {problem.kind.drops_row for problem in navall.problems} == {False}


def test_a_row_carries_the_category_and_amc_lines_above_it(navall: ParsedFile) -> None:
    axis = row(navall, 135762).scheme
    assert (axis.category, axis.amc) == (
        "Children\u2019s Fund - Childrens' Fund",
        "Axis Mutual Fund",
    )
    assert row(navall, 130565).scheme.amc == "IL&FS Mutual Fund (IDF)"
    assert row(navall, 146839).scheme.category == "Income"
    assert row(navall, 154834).scheme.category == "Income/Debt Oriented Schemes - Fixed Term Plan"


def test_a_typical_row_parses_into_typed_fields(navall: ParsedFile) -> None:
    axis = row(navall, 135762)
    assert axis.nav == Decimal("31.0814")
    assert axis.nav_date == date(2026, 11, 13)
    assert axis.scheme.plan is SchemePlan.DIRECT
    assert axis.scheme.option == "Growth Option"
    assert axis.scheme.isin_payout_or_growth == "INF846K01WO1"
    assert axis.scheme.isin_reinvestment is None


def test_garbage_isins_become_null_with_a_reason_and_keep_the_row(navall: ParsedFile) -> None:
    hdfc = row(navall, 152713)
    assert hdfc.scheme.isin_payout_or_growth == "INF179KC1IM3"
    assert hdfc.scheme.isin_reinvestment is None
    assert hdfc.nav == Decimal("10.5076")
    redeemed = row(navall, 130565)
    assert redeemed.scheme.isin_reinvestment is None
    invalid = {(p.line, p.text) for p in navall.problems if p.kind is ProblemKind.INVALID_ISIN}
    assert (hdfc.line, "HDFCNIVODG") in invalid
    assert (redeemed.line, "Redeemed") in invalid


def test_a_trailing_space_isin_is_trimmed_and_valid(navall: ParsedFile) -> None:
    kotak = row(navall, 133786).scheme
    assert (kotak.isin_payout_or_growth, kotak.isin_reinvestment) == (None, "INF178L01BT0")


def test_both_isins_dash_parse_as_null(navall: ParsedFile) -> None:
    uti = row(navall, 148432).scheme
    assert (uti.isin_payout_or_growth, uti.isin_reinvestment) == (None, None)


def test_zero_navs_keep_the_scheme_but_carry_no_nav(navall: ParsedFile) -> None:
    for code in (148304, 148239, 108694):
        assert row(navall, code).nav is None
    zero_lines = {p.text for p in navall.problems if p.kind is ProblemKind.ZERO_NAV}
    assert zero_lines == {"0", "0.0000"}
    assert row(navall, 146837).nav == Decimal("0.0001")


def test_integer_eight_decimal_and_million_navs_parse_exactly(navall: ParsedFile) -> None:
    assert row(navall, 147235).nav == Decimal("10")
    assert row(navall, 108844).nav == Decimal("14.86269632")
    assert row(navall, 148398).nav == Decimal("2540201.9508")


def test_empty_plan_and_option_are_null(navall: ParsedFile) -> None:
    franklin = row(navall, 116153).scheme
    assert (franklin.plan, franklin.option) == (None, None)
    bandhan = row(navall, 139582).scheme
    assert (bandhan.plan, bandhan.option) == (None, "Unclaimed IDCW Less than 3 years")


def test_weekend_and_old_dates_sit_beside_the_business_day(navall: ParsedFile) -> None:
    dates = {r.nav_date for r in navall.rows}
    assert {date(2026, 11, 15), date(2026, 11, 14), date(2026, 11, 13)} <= dates
    assert min(dates) == date(2008, 10, 2)


def test_runs_of_spaces_in_names_are_squashed(navall: ParsedFile) -> None:
    assert row(navall, 108557).scheme.name == "Bandhan Gilt Fund"
    assert row(navall, 151865).scheme.name == "HDFC Charity Fund for Cancer Cure"


def test_an_isin_shared_by_two_scheme_codes_keeps_both_rows(navall: ParsedFile) -> None:
    sharing = [r for r in navall.rows if r.scheme.isin_payout_or_growth == "INF204KB1XN0"]
    assert sorted(r.scheme.amfi_code for r in sharing) == [142916, 143451]


def test_the_history_layout_maps_its_own_column_order() -> None:
    parsed = parse((FIXTURES / "history-sample.txt").read_bytes(), HISTORY)

    assert parsed.problems == ()
    assert len(parsed.rows) == 29
    first = parsed.rows[0]
    assert first.scheme.amfi_code == 148921
    assert first.scheme.name == "Aditya Birla Sun Life Multi-Cap Fund-Direct Growth"
    assert (first.scheme.plan, first.scheme.option) == (SchemePlan.DIRECT, "GROWTH")
    assert (first.scheme.isin_payout_or_growth, first.scheme.isin_reinvestment) == (
        "INF209KB1Y49",
        None,
    )
    assert (first.nav, first.nav_date) == (Decimal("21.91"), date(2026, 11, 2))
    assert first.scheme.category == "Equity Scheme - Multi Cap Fund"
    assert first.scheme.amc == "Aditya Birla Sun Life Mutual Fund"
    assert [r.nav_date.day for r in parsed.rows if r.scheme.amfi_code == 148921] == [2, 3, 4, 5]


def test_a_changed_header_fails_loudly_instead_of_guessing() -> None:
    renamed = NAVALL_HEADER.replace(b"Scheme Name", b"Name of Scheme")
    with pytest.raises(HeaderMismatchError, match=r"NAVAll\.txt header changed"):
        parse(renamed, NAVALL)
    extra_column = NAVALL_HEADER.replace(b";Date", b";Date;Fund Size")
    with pytest.raises(HeaderMismatchError):
        parse(extra_column, NAVALL)
    with pytest.raises(HeaderMismatchError):
        parse((FIXTURES / "history-sample.txt").read_bytes(), NAVALL)
    with pytest.raises(HeaderMismatchError, match="empty file"):
        parse(b" \r\n\r\n", NAVALL)


def test_bad_rows_become_problems_with_line_numbers_and_never_raise() -> None:
    body = (
        navall_body(
            "100001;INF000000001;-;Before Any AMC;Direct Plan;Growth;10.0;13-Nov-2026",
            "Open Ended Schemes(Debt Scheme - Liquid Fund)",
            "Test Mutual Fund",
            "100002;INF000000002;-;Too Few Fields;Direct Plan;10.0;13-Nov-2026",
            "ABC;INF000000003;-;Bad Code;Direct Plan;Growth;10.0;13-Nov-2026",
            "100004;INF000000004;-;Bad Date;Direct Plan;Growth;10.0;31-Feb-2026",
            "100005;INF000000005;-;Not A Number;Direct Plan;Growth;N.A.;13-Nov-2026",
            "100006;INF000000006;-;Odd Plan;Institutional Plan;Growth;10.0;13-Nov-2026",
            "100007;INF000000007;-;Kept;Regular Plan;Growth;11.5;13-Nov-2026",
            "100007;INF000000007;-;Kept Twice;Regular Plan;Growth;11.6;13-Nov-2026",
        )
        + b"100008;INF000000008;-;Bad \xff Bytes;Direct Plan;Growth;10.0;13-Nov-2026\r\n"
    )

    parsed = parse(body, NAVALL)

    assert [(p.line, p.kind) for p in parsed.problems] == [
        (2, ProblemKind.NO_AMC),
        (5, ProblemKind.MALFORMED_ROW),
        (6, ProblemKind.BAD_SCHEME_CODE),
        (7, ProblemKind.BAD_DATE),
        (8, ProblemKind.NAV_NOT_NUMERIC),
        (9, ProblemKind.UNKNOWN_PLAN),
        (11, ProblemKind.DUPLICATE_ROW),
        (12, ProblemKind.BAD_ENCODING),
    ]
    kept = {r.scheme.amfi_code: r for r in parsed.rows}
    assert sorted(kept) == [100005, 100006, 100007]
    assert kept[100005].nav is None
    assert kept[100006].scheme.plan is None
    assert kept[100007].scheme.name == "Kept"
    assert parsed.problem_counts()["duplicate_row"] == 1
