"""Run with: uv run --with pytest pytest test_mf_consensus.py"""

from consensus import ADDED, HELD, INCREASED, REDUCED, REMOVED, Position, classify, corporate_action_ratios, renamed_isins, scheme_changes, stock_table
from matching import match_scheme
from portfolio import parse_blocks
from scheme_master import Scheme
from selection import MAX_PER_INDUSTRY_GROUP, Candidate, pick, score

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


def test_the_draft_skips_weak_fundamentals_and_caps_an_industry_group() -> None:
    def candidate(i: int, group: str, z: float | None, schemes_pct: float = 50.0) -> Candidate:
        return Candidate(f"ISIN{i:03d}", schemes_pct + i / 100, 2.0, 0.0, z, 8, group, False)

    banks = [candidate(i, "Financial Services", 1.0) for i in range(10)]
    others = [candidate(100 + i, f"Group {i}", 0.5) for i in range(20)]
    weak = candidate(200, "Weak", -0.5)
    thin = candidate(201, "Thin", 2.0, schemes_pct=3.0)
    unknown = candidate(202, "Unknown", None)
    scored = score([*banks, *others, weak, thin, unknown])
    verdicts = {s.candidate.isin: s.verdict for s in scored}
    assert verdicts["ISIN200"].startswith("Screened out: below")
    assert verdicts["ISIN201"].startswith("Screened out: held by under")
    assert verdicts["ISIN202"].startswith("Not scored")
    picked = pick(scored)
    assert len(picked) == 20
    assert sum(1 for s in picked if s.candidate.industry_group == "Financial Services") == MAX_PER_INDUSTRY_GROUP
    assert not {"ISIN200", "ISIN201", "ISIN202"} & {s.candidate.isin for s in picked}
