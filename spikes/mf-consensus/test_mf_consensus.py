"""Run with: uv run --with pytest pytest test_mf_consensus.py"""

import http.server
import json
import os
import pathlib
import subprocess
import threading
from collections import Counter, defaultdict
from pathlib import Path

from app_files import write_app_files
from consensus import ADDED, HELD, INCREASED, REDUCED, REMOVED, Position, Stock, classify, corporate_action_ratios, fund_consensus, renamed_isins, scheme_change_document, scheme_changes, stock_table
from fetch_month import candidates, content_suffix, file_name, get, names_month, page_for, predict, shape
from matching import match_scheme
from portfolio import parse_blocks
from scheme_master import RANKED_TABS, Scheme
from selection import MAX_PER_INDUSTRY_GROUP, Candidate, draft, score

HEADER = ["Name of the Instrument", "ISIN", "Industry / Rating", "Quantity", "Market value (Rs. in Lakhs)", "% to NAV"]
SCHEMES = [
    Scheme("UTI Mutual Fund", "UTI - Large Cap Fund", "Equity Scheme - Large Cap Fund", "Large Cap"),
    Scheme("UTI Mutual Fund", "UTI - Flexi Cap Fund.", "Equity Scheme - Flexi Cap Fund", "Flexi Cap"),
    Scheme("UTI Mutual Fund", "UTI - Mid Cap Fund", "Equity Scheme - Mid Cap Fund", "Mid Cap"),
    Scheme("UTI Mutual Fund", "UTI Large & Mid Cap Fund", "Equity Scheme - Large & Mid Cap Fund", "Large & Mid Cap"),
]


def position(isin: str, weight: float, quantity: float | None = None) -> Position:
    return Position("Flexi Cap", "A Mutual Fund", "A Flexi Cap Fund", isin, weight, quantity, None)


def test_a_statement_keeps_equity_shares_and_drops_debt_and_derivatives() -> None:
    rows = [
        ["A Flexi Cap Fund"],
        HEADER,
        ["Equity & Equity related"],
        ["HDFC Bank Ltd.", "INE040A01034", "Banks", 1000, 150.0, 6.0],
        ["Reliance Industries Ltd.", "INE002A01018", "Petroleum Products", 500, 100.0, 4.0],
        ["Sub Total", None, None, None, 250.0, 10.0],
        ["Debt Instruments"],
        ["7.1% Some NCD", "INE040A08377", "AAA", 10, 50.0, 2.0],
        ["Derivatives"],
        ["HDFC Bank Ltd. Futures", "INE040A01034", "Banks", -100, -15.0, -0.6],
    ]
    (block,) = parse_blocks(rows)
    assert [(h.isin, h.weight_pct, h.value_lakh) for h in block.holdings] == [("INE040A01034", 6.0, 150.0), ("INE002A01018", 4.0, 100.0)]


def test_percentages_stored_as_fractions_become_percent() -> None:
    rows = [HEADER, ["HDFC Bank Ltd.", "INE040A01034", "Banks", 1000, 150.0, 0.06], ["Infosys Ltd.", "INE009A01021", "IT", 10, 90.0, 0.9]]
    (block,) = parse_blocks(rows)
    assert [round(h.weight_pct, 6) for h in block.holdings] == [6.0, 90.0]


def test_a_header_with_abbreviated_labels_is_still_read() -> None:
    rows = [
        ["NAME OF THE INSTRUMENT", "YIELD ( IN % )", "INDUSTRY", "ISIN CODE", "QUANTITY", "MKT VAL(Rs. Lacs)", "% to NAV"],
        ["HDFC BANK LTD.", "NA", "BANKS", "INE040A01034", 1000, 150.0, 6.0],
        ["INFOSYS LTD.", "NA", "IT - SOFTWARE", "INE009A01021", 10, 90.0, 60.0],
    ]
    (block,) = parse_blocks(rows)
    assert [(h.quantity, h.value_lakh, h.weight_pct) for h in block.holdings] == [(1000.0, 150.0, 6.0), (10.0, 90.0, 60.0)]


def test_names_under_a_header_merged_over_three_columns_are_read() -> None:
    rows = [
        ["Name of Instrument", None, None, "ISIN Code", "Industry", "Yield", "Quantity", "Market Value (Rs.in Lacs)", "% to Net Assets"],
        ["Equity & Equity related"],
        [None, "Listed/Awaiting listing on Stock Exchange"],
        [None, " ", "HDFC Bank Ltd.", "INE040A01034", "Banks", None, 1000, 150.0, 6.0],
        [None, " ", "Infosys Ltd.", "INE009A01021", "IT - Software", None, 10, 90.0, 60.0],
    ]
    (block,) = parse_blocks(rows)
    assert [(h.name, h.industry, h.quantity, h.weight_pct) for h in block.holdings] == [
        ("HDFC Bank Ltd.", "Banks", 1000.0, 6.0),
        ("Infosys Ltd.", "IT - Software", 10.0, 60.0),
    ]


def test_a_header_with_a_misspelt_name_label_is_still_read() -> None:
    rows = [
        ["Portfolio of A Flexi Cap Fund as on 31-Oct-2026"],
        ["vx", None, None, "ISIN Code", "Industry", "Yield", "Quantity", "Market Value (Rs.in Lacs)", "% to Net Assets"],
        ["Equity & Equity related"],
        [None, " ", "HDFC Bank Ltd.", "INE040A01034", "Banks", None, 1000, 150.0, 6.0],
    ]
    (block,) = parse_blocks(rows)
    assert block.title_lines == ["Portfolio of A Flexi Cap Fund as on 31-Oct-2026"]
    assert [(h.name, h.isin, h.value_lakh) for h in block.holdings] == [("HDFC Bank Ltd.", "INE040A01034", 150.0)]


def test_a_table_with_no_name_label_and_no_quantity_is_not_a_statement() -> None:
    assert parse_blocks([["Code", "ISIN", "% to NAV"], ["X1", "INE040A01034", 6.0]]) == []


def test_a_stock_shows_the_industry_spelling_most_schemes_use() -> None:
    def row(industry: str) -> dict[str, str]:
        return {"isin": "INE009A01021", "name": "Infosys Limited", "industry": industry, "foreign": "0"}

    stocks = stock_table([row("IT - SOFTWARE"), row("IT - Software"), row("IT - Software"), row("")])
    assert stocks["INE009A01021"].industry == "IT - Software"


def test_a_sheet_that_stacks_schemes_gives_one_statement_each() -> None:
    rows = [
        ["SCHEME: UTI - Large Cap Fund"],
        HEADER,
        ["HDFC Bank Ltd.", "INE040A01034", "Banks", 1000, 150.0, 60.0],
        ["Notes to UTI - Large Cap Fund"],
        ["SCHEME: UTI - Flexi Cap Fund."],
        HEADER,
        ["Infosys Ltd.", "INE009A01021", "IT", 10, 90.0, 55.0],
    ]
    first, second = parse_blocks(rows)
    assert match_scheme(first.title_lines, [], SCHEMES)[0].name == "UTI - Large Cap Fund"
    # The second statement's title lines begin with the first scheme's footer.
    assert second.title_lines == ["Notes to UTI - Large Cap Fund", "SCHEME: UTI - Flexi Cap Fund."]
    assert match_scheme(second.title_lines, [], SCHEMES)[0].name == "UTI - Flexi Cap Fund."


def test_the_longest_scheme_name_in_a_title_wins() -> None:
    assert match_scheme(["UTI LARGE AND MIDCAP FUND"], [], SCHEMES)[0].name == "UTI Large & Mid Cap Fund"


def test_an_index_fund_is_not_taken_for_the_active_scheme_its_name_begins_with() -> None:
    schemes = [
        Scheme("Navi Mutual Fund", "Navi ELSS Tax Saver Fund", "Equity Scheme - ELSS", "ELSS"),
        Scheme("Navi Mutual Fund", "NAVI ELSS TAX SAVER NIFTY50 INDEX FUND", "Equity Scheme - ELSS", "ELSS"),
    ]
    assert match_scheme(["NAVI MUTUAL FUND", "Navi ELSS Tax Saver Nifty 50 Index Fund"], [], schemes)[0].name == "NAVI ELSS TAX SAVER NIFTY50 INDEX FUND"
    assert match_scheme(["Navi ELSS Tax Saver Fund"], [], schemes)[0].name == "Navi ELSS Tax Saver Fund"


def test_a_title_that_names_no_scheme_matches_nothing() -> None:
    assert match_scheme(["UTI Nifty 50 Index Fund"], ["Sheet7"], SCHEMES) is None


def test_changes_follow_share_count_not_weight() -> None:
    assert classify(None, position("X", 1.0, 100)) == ADDED
    assert classify(position("X", 1.0, 100), None) == REMOVED
    assert classify(position("X", 1.0, 100), position("X", 2.0, 100)) == HELD
    assert classify(position("X", 2.0, 100), position("X", 2.0, 120)) == INCREASED
    assert classify(position("X", 2.0, 100), position("X", 2.0, 80)) == REDUCED


def test_without_share_counts_only_a_large_weight_move_counts() -> None:
    assert classify(position("X", 2.0), position("X", 2.1)) == HELD
    assert classify(position("X", 2.0), position("X", 2.5)) == INCREASED
    assert classify(position("X", 2.0), position("X", 1.5)) == REDUCED


def test_a_split_that_every_holder_shows_is_not_a_purchase() -> None:
    previous = {("Flexi Cap", f"S{i}"): {"X": position("X", 2.0, 100 * (i + 1))} for i in range(4)}
    current = {("Flexi Cap", f"S{i}"): {"X": position("X", 2.0, 200 * (i + 1))} for i in range(4)}
    current[("Flexi Cap", "S3")] = {"X": position("X", 2.0, 1000)}
    multiples = corporate_action_ratios(previous, current)
    assert multiples == {"X": 2.0}
    changes = scheme_changes(previous, current, multiples)
    assert [changes[("Flexi Cap", f"S{i}")]["X"] for i in range(4)] == [HELD, HELD, HELD, INCREASED]


def test_a_company_whose_isin_changed_is_one_stock() -> None:
    before = [{"isin": "INE000A01010", "name": "Acme Industries Ltd."}, {"isin": "INE111A01011", "name": "Other Ltd"}]
    after = [{"isin": "INE000A01028", "name": "Acme Industries Limited"}, {"isin": "INE111A01011", "name": "Other Ltd"}]
    assert renamed_isins(before, after) == {"INE000A01010": "INE000A01028"}


def holding(category: str, scheme: str, isin: str, weight: float, quantity: float, amc: str = "A Mutual Fund") -> Position:
    return Position(category, amc, scheme, isin, weight, quantity, weight * 10)


def test_the_app_file_keeps_every_stock_of_either_month_and_leaves_sectoral_funds_out() -> None:
    names = {"INE000A01011": "Kept", "INE000B01011": "Sold by all", "US0000000001": "Abroad", "INE000C01011": "Theme only"}
    stocks = {isin: Stock(isin, name, "Banks", isin.startswith("US")) for isin, name in names.items()}
    previous = {
        ("Flexi Cap", "F1"): {"INE000A01011": holding("Flexi Cap", "F1", "INE000A01011", 5.0, 100), "INE000B01011": holding("Flexi Cap", "F1", "INE000B01011", 2.0, 50)},
        ("Large Cap", "L1"): {"INE000B01011": holding("Large Cap", "L1", "INE000B01011", 3.0, 70, "B Mutual Fund")},
        ("Sectoral & Thematic", "T1"): {"INE000C01011": holding("Sectoral & Thematic", "T1", "INE000C01011", 9.0, 10)},
    }
    current = {
        ("Flexi Cap", "F1"): {"INE000A01011": holding("Flexi Cap", "F1", "INE000A01011", 6.0, 130), "US0000000001": holding("Flexi Cap", "F1", "US0000000001", 1.0, 5)},
        ("Large Cap", "L1"): {"INE000A01011": holding("Large Cap", "L1", "INE000A01011", 4.0, 40, "B Mutual Fund")},
        ("Large Cap", "L2"): {"INE000A01011": holding("Large Cap", "L2", "INE000A01011", 1.0, 10)},
        ("Sectoral & Thematic", "T1"): {"INE000C01011": holding("Sectoral & Thematic", "T1", "INE000C01011", 9.0, 10)},
    }
    expected = {"Flexi Cap": 2, "Large Cap": 2, "Sectoral & Thematic": 5}

    found = fund_consensus("2026-10", "2026-09", current, previous, scheme_changes(previous, current, {}), stocks, RANKED_TABS, expected)

    assert {k: v for k, v in found.items() if k != "stocks"} == {
        "format": 1, "month": "2026-10", "previous_month": "2026-09", "schemes_read": 3, "schemes_expected": 4, "schemes_compared": 2,
    }
    rows = {row["isin"]: row for row in found["stocks"]}
    assert set(rows) == {"INE000A01011", "INE000B01011", "US0000000001"}
    kept = rows["INE000A01011"]
    assert (kept["total_weight_pct"], kept["schemes"], kept["amcs"], kept["previous_total_weight_pct"], kept["previous_schemes"]) == ("11.0000", 3, 2, "5.0000", 1)
    assert (kept["added"], kept["increased"], kept["reduced"], kept["removed"]) == (1, 1, 0, 0)
    sold = rows["INE000B01011"]
    assert (sold["total_weight_pct"], sold["schemes"], sold["removed"], sold["previous_total_weight_pct"], sold["previous_schemes"]) == ("0.0000", 0, 2, "5.0000", 2)
    assert rows["US0000000001"]["foreign"] is True


def test_the_app_file_of_a_first_month_has_no_comparison() -> None:
    stocks = {"INE000A01011": Stock("INE000A01011", "Kept", "Banks", False)}
    current = {("Flexi Cap", "F1"): {"INE000A01011": holding("Flexi Cap", "F1", "INE000A01011", 6.0, 130)}}

    found = fund_consensus("2026-09", None, current, {}, {}, stocks, RANKED_TABS, {"Flexi Cap": 1})

    assert (found["previous_month"], found["schemes_compared"]) == (None, 0)
    (row,) = found["stocks"]
    assert (row["previous_total_weight_pct"], row["previous_schemes"]) == (None, None)


HDFC, RELIANCE, INFY, TCS = "INE040A01034", "INE002A01018", "INE009A01021", "INE467B01029"
NAMES = {HDFC: "HDFC Bank Limited", RELIANCE: "Reliance Industries Limited", INFY: "Infosys Limited", TCS: "Tata Consultancy Services Limited"}
STOCKS = {isin: Stock(isin, name, "Banks", False) for isin, name in NAMES.items()}


def two_months() -> tuple[dict, dict]:
    previous = {
        ("Flexi Cap", "F1"): {HDFC: holding("Flexi Cap", "F1", HDFC, 5.0, 100), RELIANCE: holding("Flexi Cap", "F1", RELIANCE, 3.2, 40), INFY: holding("Flexi Cap", "F1", INFY, 2.0, 10)},
        ("Large Cap", "L1"): {HDFC: holding("Large Cap", "L1", HDFC, 4.0, 200, "B Mutual Fund"), TCS: holding("Large Cap", "L1", TCS, 1.0, 50, "B Mutual Fund")},
        ("Sectoral & Thematic", "T1"): {HDFC: holding("Sectoral & Thematic", "T1", HDFC, 9.0, 10)},
        ("Flexi Cap", "Gone"): {HDFC: holding("Flexi Cap", "Gone", HDFC, 1.0, 1, "C Mutual Fund")},
    }
    current = {
        ("Flexi Cap", "F1"): {HDFC: holding("Flexi Cap", "F1", HDFC, 7.0, 130), INFY: holding("Flexi Cap", "F1", INFY, 2.5, 10), TCS: holding("Flexi Cap", "F1", TCS, 2.1, 30)},
        ("Large Cap", "L1"): {HDFC: holding("Large Cap", "L1", HDFC, 3.0, 150, "B Mutual Fund"), TCS: holding("Large Cap", "L1", TCS, 1.0, 100, "B Mutual Fund")},
        ("Sectoral & Thematic", "T1"): {HDFC: holding("Sectoral & Thematic", "T1", HDFC, 9.5, 12)},
        ("Large Cap", "New"): {RELIANCE: holding("Large Cap", "New", RELIANCE, 2.0, 5, "D Mutual Fund")},
    }
    return previous, current


def change_document(previous: dict, current: dict, multiples: dict[str, float]) -> dict:
    changes = scheme_changes(previous, current, multiples)
    amcs = {"A Mutual Fund", "B Mutual Fund", "C Mutual Fund", "D Mutual Fund"}
    return scheme_change_document("2026-10", "2026-09", current, previous, changes, multiples, STOCKS, RANKED_TABS, {"Flexi Cap": 3, "Large Cap": 2, "Sectoral & Thematic": 4}, amcs)


def test_a_fund_that_bought_more_of_a_stock_shows_both_its_weights() -> None:
    previous, current = two_months()

    document = change_document(previous, current, {})

    assert {k: v for k, v in document.items() if k not in ("stocks", "schemes")} == {
        "format": 1, "month": "2026-10", "previous_month": "2026-09", "schemes_expected": 9, "amcs_not_compared": ["C Mutual Fund", "D Mutual Fund"],
    }
    schemes = {(s["category"], s["scheme"]): s for s in document["schemes"]}
    assert set(schemes) == {("Flexi Cap", "F1"), ("Large Cap", "L1"), ("Sectoral & Thematic", "T1")}
    flexi = schemes[("Flexi Cap", "F1")]
    assert (flexi["amc"], flexi["diversified"]) == ("A Mutual Fund", True)
    assert {c["isin"]: c for c in flexi["changes"]} == {
        HDFC: {"isin": HDFC, "status": "increased", "previous_weight_pct": "5.0000", "weight_pct": "7.0000", "shares_change_pct": "30.0000"},
        RELIANCE: {"isin": RELIANCE, "status": "removed", "previous_weight_pct": "3.2000", "weight_pct": None, "shares_change_pct": None},
        INFY: {"isin": INFY, "status": "held", "previous_weight_pct": "2.0000", "weight_pct": "2.5000", "shares_change_pct": "0.0000"},
        TCS: {"isin": TCS, "status": "added", "previous_weight_pct": None, "weight_pct": "2.1000", "shares_change_pct": None},
    }
    assert schemes[("Sectoral & Thematic", "T1")]["diversified"] is False
    assert [s["isin"] for s in document["stocks"]] == sorted(NAMES)


def test_a_share_count_change_is_adjusted_for_a_split_as_its_status_is() -> None:
    previous, current = two_months()

    document = change_document(previous, current, {TCS: 2.0})

    large = next(s for s in document["schemes"] if s["scheme"] == "L1")
    assert {c["isin"]: (c["status"], c["shares_change_pct"]) for c in large["changes"]} == {HDFC: ("reduced", "-25.0000"), TCS: ("held", "0.0000")}


def test_the_scheme_rows_count_the_same_changes_as_the_consensus_file() -> None:
    previous, current = two_months()
    changes = scheme_changes(previous, current, {})
    consensus = fund_consensus("2026-10", "2026-09", current, previous, changes, STOCKS, RANKED_TABS, {"Flexi Cap": 3, "Large Cap": 2})

    document = change_document(previous, current, {})

    counted: dict[str, Counter[str]] = defaultdict(Counter)
    for scheme in document["schemes"]:
        if scheme["diversified"]:
            for change in scheme["changes"]:
                counted[change["isin"]][change["status"]] += 1
    statuses = ("added", "increased", "reduced", "removed")
    assert {row["isin"]: tuple(row[s] for s in statuses) for row in consensus["stocks"]} == {isin: tuple(counted[isin][s] for s in statuses) for isin in NAMES}


def test_a_month_with_no_previous_month_writes_no_change_file_and_removes_a_stale_one(tmp_path: pathlib.Path) -> None:
    previous, current = two_months()
    write_app_files(tmp_path, "2026-10", {"format": 1}, change_document(previous, current, {}))
    assert json.loads((tmp_path / "fund-scheme-changes-2026-10.json").read_text())["month"] == "2026-10"

    write_app_files(tmp_path, "2026-10", {"format": 1}, None)

    assert sorted(p.name for p in tmp_path.iterdir()) == ["fund-consensus-2026-10.json"]


def candidate(i: int, group: str, z: float | None, schemes_pct: float = 50.0, missing: tuple[str, ...] = ()) -> Candidate:
    return Candidate(f"ISIN{i:03d}", schemes_pct + i / 100, 2.0, 0.0, z, 9, missing, group, False)


def test_the_draft_skips_weak_fundamentals_and_caps_an_industry_group() -> None:
    banks = [candidate(i, "Financial Services", 1.0) for i in range(10)]
    others = [candidate(100 + i, f"Group {i}", 0.5) for i in range(20)]
    weak = candidate(200, "Weak", -0.5)
    thin = candidate(201, "Thin", 2.0, schemes_pct=3.0, missing=("EPS growth: no value",))
    scored = score([*banks, *others, weak, thin])
    verdicts = {s.candidate.isin: s.verdict for s in scored}
    assert verdicts["ISIN200"].startswith("Screened out: below")
    assert verdicts["ISIN201"].startswith("Screened out: held by under")
    result = draft(scored)
    assert result.waiting == []
    assert len(result.picks) == 20
    assert sum(1 for s in result.picks if s.candidate.industry_group == "Financial Services") == MAX_PER_INDUSTRY_GROUP
    assert not {"ISIN200", "ISIN201"} & {s.candidate.isin for s in result.picks}


def test_no_draft_is_given_while_a_widely_held_stock_lacks_a_metric() -> None:
    complete = [candidate(i, f"Group {i}", 1.0) for i in range(30)]
    partial = candidate(300, "Banks", 2.5, missing=("Promoter holding change, 4 quarters: no shareholding pattern 12 months before Sep 2026",))
    unknown = Candidate("ISIN301", 50.0, 2.0, 0.0, None, 0, (), "Unknown", False)
    scored = score([*complete, partial, unknown])
    by_isin = {s.candidate.isin: s for s in scored}
    assert by_isin["ISIN300"].verdict == "Waiting for data: 1 of 9 metrics missing"
    assert by_isin["ISIN301"].verdict == "Waiting for data: no fundamentals on file"
    # A stock that is not fully measured gets no fundamentals score, however high its partial Z.
    assert by_isin["ISIN300"].fundamentals is None and by_isin["ISIN300"].combined is None
    result = draft(scored)
    assert result.picks == []
    assert {s.candidate.isin for s in result.waiting} == {"ISIN300", "ISIN301"}
    assert len(draft(score(complete)).picks) == 20


def test_a_stock_the_app_said_nothing_about_is_not_complete() -> None:
    # An export without the missing-metric columns reads as zero required and nothing missing.
    silent = Candidate("ISIN400", 50.0, 2.0, 0.0, 1.5, 0, (), "Banks", False)
    (scored,) = score([silent])
    assert scored.verdict == "Waiting for data: no fundamentals on file"
    assert scored.fundamentals is None
    assert draft([scored]).picks == []


def test_a_stock_with_a_row_but_no_score_says_how_many_metrics_it_lacks() -> None:
    unscored = Candidate("ISIN401", 50.0, 2.0, 0.0, None, 5, ("a: x", "b: x", "c: x", "d: x", "e: x"), "Insurance", False)
    assert score([unscored])[0].verdict == "Waiting for data: 5 of 5 metrics missing"


def test_a_file_address_that_only_changes_its_dates_is_predicted_for_the_next_month() -> None:
    september = "https://files.example.com/s3fs-public/2026-10/Monthly A Flexi Cap Fund - 30 September 2026.xlsx"
    assert predict(september, "2026-09", "2026-10") == "https://files.example.com/s3fs-public/2026-11/Monthly A Flexi Cap Fund - 31 October 2026.xlsx"


def test_may_is_predicted_although_its_full_and_short_names_are_the_same() -> None:
    april = "https://a.example.com/downloads/A_Fund_Monthly_Portfolio_April_2026.xlsx"
    assert predict(april, "2026-04", "2026-05") == "https://a.example.com/downloads/A_Fund_Monthly_Portfolio_May_2026.xlsx"
    assert predict("https://a.example.com/a-fund-30-april-2026.xlsx", "2026-04", "2026-05") == "https://a.example.com/a-fund-31-may-2026.xlsx"


def test_a_link_counts_for_a_month_only_when_it_states_that_month() -> None:
    for link in ("a-fund-as-on-31st-october-2026.xlsx", "PORTFOLIO_Oct2026_Final_fd3f.xlsx", "MP-A-Fund-31102026.xlsx", "Monthly-Portfolio-ISIN-30-Oct-2026.xls", "Report_October_31_2026.xls?09112026"):
        assert names_month(link, "2026-10"), link
    # Uploaded in October, as of September. And September's file under a query string that predicts to November.
    for link in ("uploads/2026/10/a-fund-as-on-30th-september-2026.xls", "Report_September_30_2026.xls?07112026", "Monthly_Portfolio_Ethical_ea2e8a333c.xlsx"):
        assert not names_month(link, "2026-10"), link
    # A fortnightly file states the month but not its end.
    for link in ("a-fund-fortnightly-portfolio-as-on-15th-october-2026.xls", "PORTFOLIO-15-Oct-26.xls", "Portfolio_October_15_2026.xlsx"):
        assert not names_month(link, "2026-10"), link


def test_a_file_is_named_by_its_own_name_and_stays_in_its_folder() -> None:
    assert file_name("https://d.example.com/viewfile.php?file=NJ-Portfolio-October-2026-20261109050735.XLS") == "NJ-Portfolio-October-2026-20261109050735.XLS"
    assert file_name("https://example.com/docs/a%2F..%2F..%2Fescape.xlsx") == "escape.xlsx"
    assert file_name("https://example.com/docs/portfolio-31-october-2026") == "portfolio-31-october-2026"


def test_a_file_succeeds_last_months_when_only_dates_and_ids_differ() -> None:
    september = "https://x.example.com/IN_MF_MONTHLY_PORTFOLIO_Sep2026_Final_fc91906e39.xls"
    october = "https://x.example.com/IN_MF_MONTHLY_PORTFOLIO_Oct2026_Final_fd3f005584.xlsx"
    assert shape(september) == shape(october) == "in mf monthly portfolio final"
    assert shape("a-flexi-cap-fund-as-on-30th-september-2026.xls") != shape("a-mid-cap-fund-as-on-31st-october-2026.xlsx")
    assert shape("a-fund-fortnightly-portfolio-31-october-2026.xls") != shape("a-fund-monthly-portfolio-30-september-2026.xls")


def test_a_page_that_takes_the_month_alone_is_asked_for_the_new_month() -> None:
    assert page_for("https://a.example.com/api?year=2026&month=October", "2026-10", "2026-11") == "https://a.example.com/api?year=2026&month=November"
    assert page_for("https://a.example.com/search.json?category=portfolio&month=nov&type=mf", "2026-10", "2026-11") == "https://a.example.com/search.json?category=portfolio&month=dec&type=mf"


def test_a_cut_off_download_is_not_a_spreadsheet() -> None:
    import io
    import zipfile

    whole = io.BytesIO()
    with zipfile.ZipFile(whole, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("xl/workbook.xml", "<workbook/>" * 200)
    assert content_suffix(whole.getvalue()) == ".xlsx"
    assert content_suffix(whole.getvalue()[:300]) is None
    assert content_suffix(b"<html>Access Denied</html>") is None


def test_a_month_folder_in_the_address_moves_with_the_month() -> None:
    september = "https://a.example.com/Files/2026/Sep/Monthly-Portfolio-Disclosure-September-2026.zip"
    assert predict(september, "2026-09", "2026-10") == "https://a.example.com/Files/2026/Oct/Monthly-Portfolio-Disclosure-October-2026.zip"
    assert predict("https://a.example.com/2026-12/A Fund - 30 November 2026.xlsx", "2026-11", "2026-12") == "https://a.example.com/2027-01/A Fund - 31 December 2026.xlsx"


def test_the_fetcher_says_who_it_is() -> None:
    agents: list[str] = []

    class Site(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            agents.append(self.headers.get("User-Agent", ""))
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *args: object) -> None:
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        assert get(f"http://127.0.0.1:{server.server_address[1]}/portfolio") == b"ok"
    finally:
        server.shutdown()
    assert agents == ["AlphaPulse/0.1 (private portfolio reader)"]


def test_vps_fetch_skips_mac_only_amcs_even_with_an_http_source(tmp_path: Path, monkeypatch) -> None:
    import sys

    import fetch_month

    folder = tmp_path / "raw/kotak-mahindra"
    folder.mkdir(parents=True)
    manifest = stored(("2026-02", "https://amc.example/Monthly-Portfolio-February-2026.xlsx"))
    manifest.update(slug="kotak-mahindra", listing_url="https://amc.example/listing")
    (folder / "manifest.json").write_text(json.dumps(manifest))

    def unexpected_fetch(*args):
        raise AssertionError("the VPS contacted a Mac-only AMC")

    monkeypatch.setattr(fetch_month, "candidates", unexpected_fetch)
    for flags in ([], ["--check"]):
        monkeypatch.setattr(sys, "argv", ["fetch_month.py", "--data", str(tmp_path), "--month", "2026-01", *flags])
        assert fetch_month.main() == 0


RUN_MONTH = Path(__file__).parent / "run_month.sh"


def stub_uv(tmp_path: Path, body: str = "") -> dict[str, str]:
    """A uv that logs each build step with the run_month.sh process that called it, instead of running it."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "uv").write_text(f'#!/bin/sh\necho "$PPID $*" >> "{tmp_path}/steps"\n{body}\n')
    (bin_dir / "uv").chmod(0o755)
    return {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}


def run_month(data: Path, env: dict[str, str], *flags: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(RUN_MONTH), *flags, str(data), "2026-11", "2026-10"], env=env, capture_output=True, text=True, check=True)


def steps(tmp_path: Path) -> list[str]:
    log = tmp_path / "steps"
    return log.read_text().splitlines() if log.exists() else []


def test_late_files_are_rebuilt_only_when_a_build_of_the_month_has_started_without_them(tmp_path: Path) -> None:
    data = tmp_path / "store"
    (data / "raw/groww/2026-11").mkdir(parents=True)
    # Each build step drops a file into the store once, as the Mac's copy landing mid-build.
    lands = data / "raw/navi/2026-11/Navi Flexi Cap.xlsx"
    env = stub_uv(tmp_path, f'[ -n "$LAND" ] && [ ! -e "{lands}" ] && mkdir -p "{lands.parent}" && echo x > "{lands}"; true')

    run_month(data, env, "--if-late")
    assert steps(tmp_path) == []

    run_month(data, {**env, "LAND": "1"})
    built = len(steps(tmp_path))
    assert built == 7

    run_month(data, env, "--if-late")
    assert len(steps(tmp_path)) == built * 2

    run_month(data, env, "--if-late")
    assert len(steps(tmp_path)) == built * 2


def test_two_builds_of_the_store_take_turns(tmp_path: Path) -> None:
    data = tmp_path / "store"
    data.mkdir()
    env = stub_uv(tmp_path, "sleep 0.05")
    first = subprocess.Popen([str(RUN_MONTH), str(data), "2026-11", "2026-10"], env=env)
    second = subprocess.Popen([str(RUN_MONTH), str(data), "2026-11", "2026-10"], env=env)
    assert first.wait() == 0 and second.wait() == 0
    callers = [line.split()[0] for line in steps(tmp_path)]
    assert len(callers) == 14
    assert callers[:7] == [callers[0]] * 7 and callers[7:] == [callers[7]] * 7


def test_a_range_verifies_once_and_builds_each_month_against_the_previous(tmp_path: Path) -> None:
    data = tmp_path / "store"
    data.mkdir()
    subprocess.run(
        [str(RUN_MONTH), "--through", "2026-03", str(data), "2026-01"],
        env=stub_uv(tmp_path), check=True, capture_output=True, text=True,
    )
    calls = steps(tmp_path)
    assert sum("--verify" in call for call in calls) == 1
    assert [call.split("--month ")[1] for call in calls if "build_workbook.py" in call] == [
        "2026-01", "2026-02 --previous 2026-01", "2026-03 --previous 2026-02",
    ]


def stored(*files: tuple[str, str]) -> dict:
    return {"slug": "a", "listing_url": None, "files": [{"month": month, "path": f"{month}/x", "url": url} for month, url in files]}


def test_a_month_before_the_store_follows_the_oldest_month_stored() -> None:
    manifest = stored(
        ("2026-09", "https://a.example.com/2026-10/A Fund - 30 September 2026.xlsx"),
        ("2026-10", "https://a.example.com/2026-11/A Fund - 31 October 2026.xlsx"),
    )
    assert candidates(manifest, "2026-08") == {"a fund": ["https://a.example.com/2026-09/A Fund - 31 August 2026.xlsx"]}
    assert candidates(manifest, "2026-11") == {"a fund": ["https://a.example.com/2026-12/A Fund - 30 November 2026.xlsx"]}


def test_a_month_fetched_backward_becomes_the_one_the_month_before_it_follows() -> None:
    manifest = stored(
        ("2026-08", "https://a.example.com/A-Fund-31-08-2026.xlsx"),
        ("2026-09", "https://a.example.com/old/A-Fund-30-09-2026.xlsx"),
    )
    assert candidates(manifest, "2026-07") == {"a fund": ["https://a.example.com/A-Fund-31-07-2026.xlsx"]}


def test_a_file_one_month_lacks_is_followed_back_from_a_later_month_that_has_it() -> None:
    manifest = stored(
        ("2026-07", "https://a.example.com/A-Fund-31-07-2026.xlsx"),
        ("2026-08", "https://a.example.com/A-Fund-31-08-2026.xlsx"),
        ("2026-08", "https://a.example.com/B-Fund-31-08-2026.xlsx"),
        ("2026-09", "https://a.example.com/C-Fund-30-09-2026.xlsx"),
    )
    assert candidates(manifest, "2026-06") == {
        "a fund": ["https://a.example.com/A-Fund-30-06-2026.xlsx"],
        "b fund": ["https://a.example.com/B-Fund-30-06-2026.xlsx"],
        "c fund": ["https://a.example.com/C-Fund-30-06-2026.xlsx"],
    }


def test_a_month_between_two_stored_months_prefers_the_earlier_ones_files() -> None:
    manifest = stored(
        ("2026-05", "https://a.example.com/A-Fund-31-05-2026.xlsx"),
        ("2026-07", "https://a.example.com/new/A-Fund-31-07-2026.xlsx"),
        ("2026-07", "https://a.example.com/new/B-Fund-31-07-2026.xlsx"),
    )
    assert candidates(manifest, "2026-06") == {
        "a fund": ["https://a.example.com/A-Fund-30-06-2026.xlsx"],
        "b fund": ["https://a.example.com/new/B-Fund-30-06-2026.xlsx"],
    }


def test_a_new_month_wants_only_last_months_files_so_a_closed_scheme_drops_out() -> None:
    manifest = stored(
        ("2026-08", "https://a.example.com/Closed-Fund-31-08-2026.xlsx"),
        ("2026-09", "https://a.example.com/A-Fund-30-09-2026.xlsx"),
        ("2026-09", "https://a.example.com/Old-Name-30-09-2026.xlsx"),
        ("2026-10", "https://a.example.com/A-Fund-31-10-2026.xlsx"),
        ("2026-10", "https://a.example.com/New-Name-31-10-2026.xlsx"),
    )
    assert candidates(manifest, "2026-11") == {
        "a fund": ["https://a.example.com/A-Fund-30-11-2026.xlsx"],
        "new name": ["https://a.example.com/New-Name-30-11-2026.xlsx"],
    }


def spreadsheet() -> bytes:
    import io
    import zipfile

    body = io.BytesIO()
    with zipfile.ZipFile(body, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("xl/workbook.xml", "<workbook/>")
    return body.getvalue()


def test_the_report_names_the_months_each_file_was_followed_from(tmp_path: Path) -> None:
    published = {"/A-Fund-31-07-2026.xlsx": spreadsheet()}

    class Site(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            body = published.get(self.path)
            self.send_response(200 if body else 404)
            self.send_header("Content-Length", str(len(body or b"")))
            self.end_headers()
            self.wfile.write(body or b"")

        def log_message(self, *args: object) -> None:
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    site = f"http://127.0.0.1:{server.server_address[1]}"
    (tmp_path / "raw/a").mkdir(parents=True)
    manifest = stored(("2026-08", f"{site}/A-Fund-31-08-2026.xlsx"), ("2026-09", f"{site}/A-Fund-30-09-2026.xlsx"), ("2026-09", f"{site}/B-Fund-30-09-2026.xlsx"))
    (tmp_path / "raw/a/manifest.json").write_text(json.dumps(manifest))
    try:
        done = subprocess.run(
            ["python3", str(Path(__file__).parent / "fetch_month.py"), "--data", str(tmp_path), "--month", "2026-07"], capture_output=True, text=True, check=True
        )
    finally:
        server.shutdown()
    assert "visit  a (1 of 2 files have a match, following 2026-08 for 1 and 2026-09 for 1)" in done.stdout
    assert (tmp_path / "raw/a/2026-07/A-Fund-31-07-2026.xlsx").read_bytes() == published["/A-Fund-31-07-2026.xlsx"]
    recorded = json.loads((tmp_path / "raw/a/manifest.json").read_text())["files"]
    assert [(f["month"], f["path"], f["url"]) for f in recorded if f["month"] == "2026-07"] == [("2026-07", "2026-07/A-Fund-31-07-2026.xlsx", f"{site}/A-Fund-31-07-2026.xlsx")]


def test_a_file_saved_by_hand_gives_no_month_to_follow() -> None:
    manifest = stored(("2026-09", "saved by hand or unzipped, recorded 2026-11-23"))
    assert candidates(manifest, "2026-08") == {}


def test_coverage_csv_records_evidence_and_comparison(tmp_path: Path) -> None:
    import csv

    from coverage_report import coverage_rows, write_coverage_csv

    master = [
        {"tab": "Flexi Cap", "scheme": name, "amc": slug, "amc_slug": slug}
        for name, slug in [("Read", "navi"), ("Before launch", "navi"), ("Fetch on Mac", "lic"), ("Unknown", "other")]
    ]
    positions = {("Flexi Cap", "Read"): {"stock": object()}}
    notes = [{
        "first_month": "2026-01", "last_month": "2026-01", "amc_slug": "navi",
        "scheme": "Before launch", "status": "not launched", "reason": "First NAV in February",
    }]
    sheets = [{
        "amc_slug": "navi", "matched_scheme": "Read", "status": "ok",
        "source_file": "raw/navi/2026-01/fund.xlsx", "sheet": "Fund",
    }]
    path = tmp_path / "coverage-2026-01.csv"
    write_coverage_csv(path, coverage_rows("2026-01", master, positions, positions, sheets, notes))
    with path.open() as stream:
        rows = {row["scheme"]: row for row in csv.DictReader(stream)}
    assert {name: row["status"] for name, row in rows.items()} == {
        "Read": "read", "Before launch": "not launched", "Fetch on Mac": "blocked AMC", "Unknown": "missing",
    }
    assert rows["Read"]["compared"] == "1"
    assert rows["Read"]["source_file"] == "raw/navi/2026-01/fund.xlsx"
    assert rows["Before launch"]["reason"] == "First NAV in February"
