# /// script
# requires-python = ">=3.12"
# dependencies = ["xlsxwriter"]
# ///
"""Build the mutual fund consensus workbook for one month from parsed holdings.

    uv run build_workbook.py --data ../../.data/mf-consensus --month 2026-10 --previous 2026-09

One tab per SEBI equity category. Each tab lists every scheme's stock portfolio, then a
change matrix against the previous month. "Top Stocks" ranks stocks across the
diversified categories and marks the base list for analysis.
"""

import argparse
import calendar
import csv
import pathlib
import re
import sys
from collections import Counter, defaultdict

import xlsxwriter

from app_files import write_app_files
from consensus import ADDED, HELD, INCREASED, REDUCED, REMOVED, Position, Stock, corporate_action_ratios, fund_consensus, positions, renamed_isins, scheme_change_document, scheme_changes, stock_table
from coverage_report import coverage_rows, write_coverage_csv
from scheme_master import RANKED_TABS, TAB_ORDER
from selection import MAX_PER_INDUSTRY_GROUP, MIN_SCHEMES_PCT, PORTFOLIO_SIZE, Candidate, Draft, Scored, draft, score

TOP_PER_CATEGORY = 25
SCHEME_COLUMNS = ["Stock", "Weightage %", "Industry", "ISIN", "Quantity", "Market value (Rs crore)", "Previous weightage %", "Change"]
MATRIX_COLUMNS = [
    "Stock",
    "Total weightage % (sum across schemes)",
    "Industry",
    "ISIN",
    "Schemes holding",
    "Average weightage when held %",
    "Market value (Rs crore)",
    "Share of category equity %",
    "Previous total weightage %",
    "Change in total weightage (pp)",
    ADDED,
    INCREASED,
    REDUCED,
    REMOVED,
]
STATUS_COLOURS = {ADDED: "#C6EFCE", INCREASED: "#E2F0D9", REDUCED: "#FCE4D6", REMOVED: "#F8CBAD", HELD: "#F2F2F2"}


def load(path: pathlib.Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open() as f:
        return list(csv.DictReader(f))


def month_label(month: str) -> str:
    year, number = month.split("-")
    return f"{calendar.month_name[int(number)]} {year}"


def crore(value_lakh: float | None) -> float | None:
    return None if value_lakh is None else value_lakh / 100


class Book:
    def __init__(self, path: pathlib.Path) -> None:
        self.book = xlsxwriter.Workbook(str(path))
        add = self.book.add_format
        self.title = add({"bold": True, "font_size": 14})
        self.note = add({"italic": True, "font_color": "#595959"})
        self.wrap = add({"text_wrap": True, "valign": "top"})
        self.scheme = add({"bold": True, "font_size": 12, "bg_color": "#1F3864", "font_color": "#FFFFFF"})
        self.header = add({"bold": True, "bg_color": "#D9E1F2", "border": 1, "text_wrap": True, "valign": "top"})
        self.rotated = add({"bold": True, "bg_color": "#D9E1F2", "border": 1, "rotation": 90, "valign": "bottom"})
        self.total = add({"bold": True, "top": 1, "num_format": "0.00"})
        self.bold = add({"bold": True})
        self.pct = add({"num_format": "0.00"})
        self.signed = add({"num_format": "+0.00;-0.00;0.00"})
        self.qty = add({"num_format": "#,##0"})
        self.money = add({"num_format": "#,##0.00"})
        self.link = add({"font_color": "#0563C1", "underline": 1})
        self.grey = add({"font_color": "#7F7F7F"})
        self.status = {name: add({"bg_color": colour}) for name, colour in STATUS_COLOURS.items()}

    def number(self, sheet, row: int, col: int, value: float | None, fmt) -> None:
        if value is not None:
            sheet.write_number(row, col, value, fmt)


def write_category(
    out: Book,
    tab: str,
    month: str,
    previous_month: str | None,
    current: dict[tuple[str, str], dict[str, Position]],
    previous: dict[tuple[str, str], dict[str, Position]],
    changes: dict[tuple[str, str], dict[str, str]],
    stocks: dict[str, Stock],
    expected_schemes: int,
) -> None:
    sheet = out.book.add_worksheet(tab)
    keys = sorted((key for key in current if key[0] == tab), key=lambda key: (next(iter(current[key].values())).amc.lower(), key[1].lower()))
    sheet.set_column(0, 0, 44)
    sheet.set_column(1, 1, 14)
    sheet.set_column(2, 2, 30)
    sheet.set_column(3, 3, 15)
    sheet.set_column(4, 9, 15)
    sheet.set_column(10, 13, 10)
    sheet.set_column(14, 14 + len(keys), 5)

    sheet.write(0, 0, f"{tab}: stock portfolio of every scheme, {month_label(month)}", out.title)
    sheet.write(1, 0, f"{len(keys)} of {expected_schemes} schemes in AMFI's list have data. Weightage is percent of the scheme's net assets, from each AMC's monthly portfolio disclosure.", out.note)

    index_top = 5
    block_top = index_top + len(keys) + 2
    block_rows = {}
    row = block_top
    for key in keys:
        block_rows[key] = row
        removed = sum(1 for status in changes.get(key, {}).values() if status == REMOVED)
        row += 2 + len(current[key]) + removed + 2
    matrix_top = row + 1

    sheet.write_url(2, 0, f"internal:'{tab}'!A{matrix_top + 1}", out.link, "Jump to the change matrix")
    sheet.write_row(index_top - 1, 0, ["Schemes on this tab", "Stocks", "AMC", "Equity %"], out.header)
    for i, key in enumerate(keys):
        held = current[key]
        sheet.write_url(index_top + i, 0, f"internal:'{tab}'!A{block_rows[key] + 1}", out.link, key[1])
        sheet.write_number(index_top + i, 1, len(held))
        sheet.write(index_top + i, 2, next(iter(held.values())).amc)
        sheet.write_number(index_top + i, 3, sum(p.weight_pct for p in held.values()), out.pct)

    for key in keys:
        top = block_rows[key]
        held = current[key]
        before = previous.get(key, {})
        status = changes.get(key, {})
        amc = next(iter(held.values())).amc
        for col in range(len(SCHEME_COLUMNS)):
            sheet.write_blank(top, col, None, out.scheme)
        sheet.write(top, 0, key[1], out.scheme)
        sheet.write(top, 2, amc, out.scheme)
        sheet.write_row(top + 1, 0, SCHEME_COLUMNS, out.header)
        r = top + 2
        for p in sorted(held.values(), key=lambda p: -p.weight_pct):
            stock = stocks[p.isin]
            sheet.write(r, 0, stock.name)
            sheet.write_number(r, 1, p.weight_pct, out.pct)
            sheet.write(r, 2, stock.industry)
            sheet.write(r, 3, p.isin)
            out.number(sheet, r, 4, p.quantity, out.qty)
            out.number(sheet, r, 5, crore(p.value_lakh), out.money)
            if p.isin in before:
                sheet.write_number(r, 6, before[p.isin].weight_pct, out.pct)
            if p.isin in status:
                sheet.write(r, 7, status[p.isin], out.status[status[p.isin]])
            r += 1
        for isin, state in sorted(status.items(), key=lambda item: -before[item[0]].weight_pct if item[0] in before else 0):
            if state != REMOVED:
                continue
            stock = stocks[isin]
            sheet.write(r, 0, stock.name, out.grey)
            sheet.write_number(r, 1, 0, out.pct)
            sheet.write(r, 2, stock.industry, out.grey)
            sheet.write(r, 3, isin, out.grey)
            sheet.write_number(r, 6, before[isin].weight_pct, out.pct)
            sheet.write(r, 7, REMOVED, out.status[REMOVED])
            r += 1
        sheet.write(r, 0, "Equity total", out.total)
        sheet.write_number(r, 1, sum(p.weight_pct for p in held.values()), out.total)

    compared = [key for key in keys if key in changes]
    title = f"Change matrix: {tab}, {month_label(month)}"
    if previous_month and compared:
        title += f" against {month_label(previous_month)}"
    sheet.write(matrix_top - 1, 0, title, out.title)
    if previous_month and compared:
        note = f"Added, Increased, Reduced and Removed count schemes, judged on share count for the {len(compared)} schemes that have both months."
    else:
        note = "This is the first month on file, so there is nothing to compare yet. The change columns fill in from next month."
    sheet.write(matrix_top, 0, note, out.note)
    header_row = matrix_top + 1
    sheet.set_row(header_row, 150)
    sheet.write_row(header_row, 0, MATRIX_COLUMNS, out.header)
    for i, key in enumerate(keys):
        sheet.write(header_row, len(MATRIX_COLUMNS) + i, key[1], out.rotated)

    category_value = sum(p.value_lakh or 0 for key in keys for p in current[key].values())
    isins = {isin for key in keys for isin in current[key]} | {isin for key in compared for isin in changes[key]}
    lines = []
    for isin in isins:
        holders = [current[key][isin] for key in keys if isin in current[key]]
        total = sum(p.weight_pct for p in holders)
        value = sum(p.value_lakh or 0 for p in holders)
        now_compared = sum(current[key][isin].weight_pct for key in compared if isin in current[key])
        before_compared = sum(previous[key][isin].weight_pct for key in compared if isin in previous[key])
        counts = Counter(changes[key][isin] for key in compared if isin in changes[key])
        lines.append((total, isin, holders, value, now_compared, before_compared, counts))
    lines.sort(key=lambda line: (-line[0], -line[5]))
    r = header_row + 1
    for total, isin, holders, value, now_compared, before_compared, counts in lines:
        stock = stocks[isin]
        sheet.write(r, 0, stock.name)
        sheet.write_number(r, 1, total, out.pct)
        sheet.write(r, 2, stock.industry)
        sheet.write(r, 3, isin)
        sheet.write_number(r, 4, len(holders))
        if holders:
            sheet.write_number(r, 5, total / len(holders), out.pct)
            sheet.write_number(r, 6, value / 100, out.money)
        if category_value:
            sheet.write_number(r, 7, 100 * value / category_value, out.pct)
        if compared:
            sheet.write_number(r, 8, before_compared, out.pct)
            sheet.write_number(r, 9, now_compared - before_compared, out.signed)
            for offset, state in enumerate([ADDED, INCREASED, REDUCED, REMOVED]):
                sheet.write_number(r, 10 + offset, counts.get(state, 0))
        for i, key in enumerate(keys):
            state = changes.get(key, {}).get(isin)
            if state:
                sheet.write(r, len(MATRIX_COLUMNS) + i, state, out.status[state])
            elif isin in current[key]:
                sheet.write(r, len(MATRIX_COLUMNS) + i, "Holds")
        r += 1
    sheet.autofilter(header_row, 0, r - 1, len(MATRIX_COLUMNS) + len(keys) - 1)


def rank_stocks(
    current: dict[tuple[str, str], dict[str, Position]],
    changes: dict[tuple[str, str], dict[str, str]],
) -> tuple[list[dict[str, object]], dict[str, list[tuple[str, float, int]]]]:
    ranked_keys = [key for key in current if key[0] in RANKED_TABS]
    per_category: dict[str, dict[str, list[Position]]] = defaultdict(lambda: defaultdict(list))
    for key in ranked_keys:
        for isin, p in current[key].items():
            per_category[key[0]][isin].append(p)
    top_lists = {}
    for tab in RANKED_TABS:
        totals = sorted(((sum(p.weight_pct for p in held), isin, len(held)) for isin, held in per_category[tab].items()), reverse=True)
        top_lists[tab] = [(isin, total, count) for total, isin, count in totals[:TOP_PER_CATEGORY]]
    all_value = sum(p.value_lakh or 0 for key in ranked_keys for p in current[key].values())
    holders: dict[str, list[Position]] = defaultdict(list)
    for key in ranked_keys:
        for isin, p in current[key].items():
            holders[isin].append(p)
    rows = []
    for isin, held in holders.items():
        counts = Counter(changes[key][isin] for key in ranked_keys if key in changes and isin in changes[key])
        value = sum(p.value_lakh or 0 for p in held)
        rows.append(
            {
                "isin": isin,
                "total": sum(p.weight_pct for p in held),
                "schemes": len(held),
                "amcs": len({p.amc for p in held}),
                "value_crore": value / 100,
                "share": 100 * value / all_value if all_value else 0.0,
                "top_in": [tab for tab in RANKED_TABS if any(isin == entry[0] for entry in top_lists[tab])],
                "counts": counts,
                "by_category": {tab: sum(p.weight_pct for p in per_category[tab].get(isin, [])) for tab in RANKED_TABS},
            }
        )
    rows.sort(key=lambda row: (not row["top_in"], -row["total"]))
    return rows, top_lists


def write_top_stocks(out: Book, month: str, rows: list[dict[str, object]], stocks: dict[str, Stock], scheme_count: int, compared: bool) -> None:
    sheet = out.book.add_worksheet("Top Stocks")
    columns = [
        "Rank", "Stock", "Industry", "ISIN", "Base list", "Categories where top 25", "Total weightage % (sum across schemes)", "Schemes holding",
        "% of schemes", "AMCs holding", "Average weightage when held %", "Market value (Rs crore)", "Share of all equity held %",
        ADDED, INCREASED, REDUCED, REMOVED, "Net buyers",
    ] + [f"{tab} total %" for tab in RANKED_TABS]
    sheet.write(0, 0, f"Top stocks across the diversified equity categories, {month_label(month)}", out.title)
    sheet.write(1, 0, f"Covers {scheme_count} schemes in {len(RANKED_TABS)} categories. Sectoral and thematic funds are left out. The base list is every stock in the top {TOP_PER_CATEGORY} of at least one category by total weightage.", out.note)
    sheet.set_row(3, 60)
    sheet.write_row(3, 0, columns, out.header)
    sheet.set_column(0, 0, 6)
    sheet.set_column(1, 1, 40)
    sheet.set_column(2, 2, 28)
    sheet.set_column(3, 3, 15)
    sheet.set_column(4, 4, 8)
    sheet.set_column(5, len(columns), 13)
    for i, row in enumerate(rows):
        r = 4 + i
        stock = stocks[row["isin"]]
        counts = row["counts"]
        sheet.write_number(r, 0, i + 1)
        sheet.write(r, 1, stock.name)
        sheet.write(r, 2, "Foreign listed" if stock.foreign and not stock.industry else stock.industry)
        sheet.write(r, 3, stock.isin)
        sheet.write(r, 4, "Yes" if row["top_in"] else "")
        sheet.write_number(r, 5, len(row["top_in"]))
        sheet.write_number(r, 6, row["total"], out.pct)
        sheet.write_number(r, 7, row["schemes"])
        sheet.write_number(r, 8, 100 * row["schemes"] / scheme_count, out.pct)
        sheet.write_number(r, 9, row["amcs"])
        sheet.write_number(r, 10, row["total"] / row["schemes"], out.pct)
        sheet.write_number(r, 11, row["value_crore"], out.money)
        sheet.write_number(r, 12, row["share"], out.pct)
        if compared:
            for offset, state in enumerate([ADDED, INCREASED, REDUCED, REMOVED]):
                sheet.write_number(r, 13 + offset, counts.get(state, 0))
            sheet.write_number(r, 17, counts.get(ADDED, 0) + counts.get(INCREASED, 0) - counts.get(REDUCED, 0) - counts.get(REMOVED, 0))
        for offset, tab in enumerate(RANKED_TABS):
            if row["by_category"][tab]:
                sheet.write_number(r, 18 + offset, row["by_category"][tab], out.pct)
    sheet.freeze_panes(4, 2)
    sheet.autofilter(3, 0, 3 + len(rows), len(columns) - 1)


def write_top_by_category(out: Book, month: str, top_lists: dict[str, list[tuple[str, float, int]]], stocks: dict[str, Stock]) -> None:
    sheet = out.book.add_worksheet("Top by category")
    sheet.write(0, 0, f"Top {TOP_PER_CATEGORY} stocks in each category by total weightage, {month_label(month)}", out.title)
    for i, tab in enumerate(RANKED_TABS):
        col = i * 4
        sheet.set_column(col, col, 34)
        sheet.set_column(col + 1, col + 2, 11)
        sheet.set_column(col + 3, col + 3, 3)
        sheet.write(2, col, tab, out.scheme)
        sheet.write_blank(2, col + 1, None, out.scheme)
        sheet.write_blank(2, col + 2, None, out.scheme)
        sheet.write_row(3, col, ["Stock", "Total weightage %", "Schemes holding"], out.header)
        for j, (isin, total, count) in enumerate(top_lists[tab]):
            sheet.write(4 + j, col, stocks[isin].name)
            sheet.write_number(4 + j, col + 1, total, out.pct)
            sheet.write_number(4 + j, col + 2, count)


def write_coverage(out: Book, master: list[dict[str, str]], current, previous, sheets: list[dict[str, str]], month: str, previous_month: str | None) -> None:
    sheet = out.book.add_worksheet("Coverage")
    sheet.write(0, 0, f"Coverage against AMFI's scheme list, {month_label(month)}", out.title)
    columns = ["Category", "AMC", "Scheme", f"{month_label(month)}", "Stocks", "Equity %", f"{month_label(previous_month)}" if previous_month else "Previous month", "Source file", "Sheet"]
    sheet.write_row(2, 0, columns, out.header)
    sheet.set_column(0, 0, 20)
    sheet.set_column(1, 1, 34)
    sheet.set_column(2, 2, 52)
    sheet.set_column(3, 6, 14)
    sheet.set_column(7, 7, 70)
    source = {(row["amc_slug"], row["matched_scheme"]): row for row in sheets if row["status"] == "ok"}
    r = 3
    equity = [row for row in master if row["tab"]]
    for row in sorted(equity, key=lambda row: (TAB_ORDER.index(row["tab"]), row["amc"].lower(), row["scheme"].lower())):
        key = (row["tab"], row["scheme"])
        held = current.get(key)
        sheet.write(r, 0, row["tab"])
        sheet.write(r, 1, row["amc"])
        sheet.write(r, 2, row["scheme"])
        sheet.write(r, 3, "Parsed" if held else "Missing", out.status[ADDED if held else REMOVED])
        if held:
            sheet.write_number(r, 4, len(held))
            sheet.write_number(r, 5, sum(p.weight_pct for p in held.values()), out.pct)
            origin = source.get((row["amc_slug"], row["scheme"]))
            if origin:
                sheet.write(r, 7, origin["source_file"])
                sheet.write(r, 8, origin["sheet"])
        sheet.write(r, 6, "Parsed" if key in previous else "Missing")
        r += 1
    sheet.autofilter(2, 0, r - 1, len(columns) - 1)
    sheet.freeze_panes(3, 0)


def write_readme(out: Book, month: str, previous_month: str | None, parsed: int, expected: int, multiples: dict[str, float], renamed: dict[str, str], stocks: dict[str, Stock]) -> None:
    sheet = out.book.add_worksheet("Read me")
    sheet.set_column(0, 0, 130)
    lines = [
        (f"Mutual fund consensus workbook, {month_label(month)}", out.title),
        ("", None),
        ("What this is", out.bold),
        (f"The full stock portfolio of every actively managed equity mutual fund scheme, as each AMC disclosed it for {month_label(month)}. {parsed} of the {expected} equity schemes in AMFI's list are in the workbook. The Coverage tab names every scheme and says whether it has data.", out.wrap),
        ("", None),
        ("Tabs", out.bold),
        ("Top Stocks ranks every stock across the 11 diversified categories. Top by category shows each category's top 25 side by side.", out.wrap),
        ("Shortlist scores the base list on ownership and on the app's fundamentals. Draft 20 is a mechanical first cut from it, given only once every stock in the running has all its metrics. Until then the tab lists what is missing.", out.wrap),
        ("Each category tab lists its schemes at the top, then one table per scheme, then the change matrix at the end. The link in cell A3 jumps to the matrix.", out.wrap),
        ("", None),
        ("How to read the numbers", out.bold),
        ("Weightage % is the stock's percent of the scheme's net assets, as the AMC states it.", out.wrap),
        ("Total weightage is the sum of that percent across all schemes in the category. A stock held at 5% by 10 schemes shows 50.", out.wrap),
        ("Share of category equity % weights by money. It is the rupee value of the stock held by the category divided by the rupee value of all equity the category holds.", out.wrap),
        ("Industry is the AMC's own label, in the spelling most schemes use for that stock.", out.wrap),
        ("", None),
        ("How changes are judged", out.bold),
        (f"Each scheme's holdings are compared with {month_label(previous_month)}." if previous_month else "There is no earlier month on file yet, so the change columns are empty.", out.wrap),
        ("Added means the scheme did not hold the stock last month. Removed means it sold out. Increased and Reduced compare the number of shares, so a price move alone changes nothing. A change under 1% of the shares counts as Held.", out.wrap),
        ("When an AMC gives no share count, the weightage decides, and only a move above 0.25 percentage points counts.", out.wrap),
        ("A fund that takes in new money buys more of most of its stocks, so Increased also reflects inflows, and a new fund's first purchases all show as Added.", out.wrap),
        ("Total weightage counts every scheme equally, large or small. Share of category equity % is the money-weighted view.", out.wrap),
        ("", None),
        ("Limits", out.bold),
        ("Disclosures are month-end snapshots published about ten days later. A fund can buy and sell within the month without it showing.", out.wrap),
        ("Popular with fund managers does not mean cheap or good. This list is where the analysis starts.", out.wrap),
        ("Source: each AMC's monthly portfolio disclosure on its own website, found through AMFI's portfolio disclosure page. Scheme categories come from AMFI's NAV file.", out.wrap),
    ]
    if multiples:
        names = ", ".join(f"{stocks[isin].name} (x{ratio:g})" for isin, ratio in sorted(multiples.items(), key=lambda item: stocks[item[0]].name) if isin in stocks)
        lines.append((f"Share counts adjusted for what looks like a split or bonus, because most holders show the same multiple: {names}.", out.wrap))
    if renamed:
        lines.append((f"{len(renamed)} companies changed ISIN between the two months and are treated as the same stock.", out.wrap))
    for r, (text, fmt) in enumerate(lines):
        sheet.write(r, 0, text, fmt)


METRIC_COLUMNS = [
    ("revenue_cagr_3y", "Revenue growth, 3 years %"),
    ("eps_cagr_3y", "EPS growth, 3 years %"),
    ("roe", "Return on equity %"),
    ("roa", "Return on assets %"),
    ("operating_margin", "Operating margin %"),
    ("liabilities_to_equity", "Liabilities to equity"),
    ("cash_conversion_3y", "Cash conversion, 3 years"),
    ("promoter_change_4q", "Promoter holding change, 4 quarters (pp)"),
]


def missing_metrics(facts: dict[str, str]) -> tuple[str, ...]:
    return tuple(part for part in facts.get("missing", "").split(" | ") if part)


def candidates(rows: list[dict[str, object]], stocks: dict[str, Stock], fundamentals: dict[str, dict[str, str]], scheme_count: int, compared: bool) -> list[Candidate]:
    out = []
    for row in rows:
        if not row["top_in"]:
            continue
        counts = row["counts"]
        facts = fundamentals.get(row["isin"], {})
        net = counts.get(ADDED, 0) + counts.get(INCREASED, 0) - counts.get(REDUCED, 0) - counts.get(REMOVED, 0)
        out.append(
            Candidate(
                isin=row["isin"],
                schemes_pct=100 * row["schemes"] / scheme_count,
                average_weight=row["total"] / row["schemes"],
                net_buyer_share=net / row["schemes"] if compared else None,
                composite_z=float(facts["composite_z"]) if facts.get("composite_z") else None,
                required=int(facts.get("required") or 0),
                missing=missing_metrics(facts),
                industry_group=facts.get("industry_group", ""),
                foreign=stocks[row["isin"]].foreign,
            )
        )
    return out


def write_shortlist(out: Book, month: str, rows: list[dict[str, object]], scored: list[Scored], picked: list[Scored], stocks: dict[str, Stock], fundamentals: dict[str, dict[str, str]]) -> None:
    sheet = out.book.add_worksheet("Shortlist")
    by_isin = {row["isin"]: row for row in rows}
    chosen = {s.candidate.isin for s in picked}
    columns = [
        "Stock", "Symbol", "Sector", "Verdict", "In draft 20", "Combined score", "Ownership score", "Fundamentals score",
        "Categories where top 25", "Schemes holding", "% of schemes", "Average weightage when held %", "Net buyers",
        "Fundamentals Z in sector", "Rank in sector", "Metrics on file",
    ] + [label for _, label in METRIC_COLUMNS] + ["Missing metrics and why"]
    sheet.write(0, 0, f"Shortlist: the base list scored on ownership and fundamentals, {month_label(month)}", out.title)
    sheet.write(1, 0, "Scores run 0 to 100 within this list. Ownership averages how widely the stock is held, how large the average position is, and the share of holders who bought more this month. Fundamentals is the app's Tier A company score against the stock's own sector. A stock gets a score, a Z and a sector rank only with every metric its sector's set weighs. Combined is the average of the two. Until then the rows are in order of ownership, which is complete.", out.note)
    sheet.set_row(3, 75)
    sheet.write_row(3, 0, columns, out.header)
    sheet.set_column(0, 0, 38)
    sheet.set_column(1, 1, 14)
    sheet.set_column(2, 2, 24)
    sheet.set_column(3, 3, 44)
    sheet.set_column(4, len(columns) - 2, 12)
    sheet.set_column(len(columns) - 1, len(columns) - 1, 120)
    ordered = sorted(scored, key=lambda s: (s.combined is None, -(s.combined or 0), -s.ownership))
    for i, s in enumerate(ordered):
        r = 4 + i
        isin = s.candidate.isin
        row, facts, stock = by_isin[isin], fundamentals.get(isin, {}), stocks[isin]
        counts = row["counts"]
        sheet.write(r, 0, stock.name)
        sheet.write(r, 1, facts.get("symbol", ""))
        sheet.write(r, 2, facts.get("sector") or stock.industry)
        sheet.write(r, 3, s.verdict)
        sheet.write(r, 4, "Yes" if isin in chosen else "", out.status[ADDED] if isin in chosen else None)
        out.number(sheet, r, 5, s.combined, out.pct)
        sheet.write_number(r, 6, s.ownership, out.pct)
        out.number(sheet, r, 7, s.fundamentals, out.pct)
        sheet.write_number(r, 8, len(row["top_in"]))
        sheet.write_number(r, 9, row["schemes"])
        sheet.write_number(r, 10, s.candidate.schemes_pct, out.pct)
        sheet.write_number(r, 11, s.candidate.average_weight, out.pct)
        if s.candidate.net_buyer_share is not None:
            sheet.write_number(r, 12, counts.get(ADDED, 0) + counts.get(INCREASED, 0) - counts.get(REDUCED, 0) - counts.get(REMOVED, 0))
        # A Z or a rank on some of the metrics would read as a verdict on the company.
        if s.candidate.complete:
            out.number(sheet, r, 13, s.candidate.composite_z, out.signed)
            sheet.write(r, 14, f"{facts['sector_rank']} of {facts['sector_ranked']}")
        if facts:
            sheet.write(r, 15, f"{s.candidate.required - len(s.candidate.missing)} of {s.candidate.required}")
        for offset, (metric_id, _) in enumerate(METRIC_COLUMNS):
            if facts.get(metric_id):
                sheet.write_number(r, 16 + offset, float(facts[metric_id]), out.pct)
        sheet.write(r, 16 + len(METRIC_COLUMNS), "; ".join(s.candidate.missing))
    sheet.freeze_panes(4, 1)
    sheet.autofilter(3, 0, 3 + len(ordered), len(columns) - 1)


def write_draft(out: Book, month: str, rows: list[dict[str, object]], scored: list[Scored], result: Draft, stocks: dict[str, Stock], fundamentals: dict[str, dict[str, str]], scheme_count: int) -> None:
    sheet = out.book.add_worksheet("Draft 20")
    by_isin = {row["isin"]: row for row in rows}
    rule = f"Rule: take the base list, keep stocks held by at least {MIN_SCHEMES_PCT:.0f}% of schemes, require every Tier A metric the stock's sector set weighs, keep those at or above their sector's median on fundamentals, rank by combined score, and allow at most {MAX_PER_INDUSTRY_GROUP} names from one industry group. Equal weights."
    if result.waiting:
        write_waiting(out, sheet, month, rule, scored, result.waiting, by_isin, stocks, fundamentals, scheme_count)
        return
    picked = result.picks
    sheet.set_column(0, 0, 5)
    sheet.set_column(1, 1, 36)
    sheet.set_column(2, 2, 14)
    sheet.set_column(3, 3, 26)
    sheet.set_column(4, 8, 12)
    sheet.set_column(9, 9, 110)
    sheet.write(0, 0, f"Draft portfolio of {PORTFOLIO_SIZE} stocks, {month_label(month)}", out.title)
    notes = [
        "A mechanical first cut for you to challenge. It is not advice and nothing here places an order.",
        rule,
        "Not checked: valuation, and the sector KPIs the app has no value for yet. A good company at a bad price can appear here.",
    ]
    for i, text in enumerate(notes):
        sheet.write(1 + i, 0, text, out.note)
    top = 2 + len(notes)
    sheet.write_row(top, 0, ["#", "Stock", "Symbol", "Sector", "Weight %", "Combined score", "Ownership score", "Fundamentals score", "Schemes holding", "Why it is here"], out.header)
    for i, s in enumerate(picked):
        r = top + 1 + i
        isin = s.candidate.isin
        row, facts = by_isin[isin], fundamentals[isin]
        counts = row["counts"]
        net = counts.get(ADDED, 0) + counts.get(INCREASED, 0) - counts.get(REDUCED, 0) - counts.get(REMOVED, 0)
        why = f"Held by {row['schemes']} of {scheme_count} schemes ({s.candidate.schemes_pct:.0f}%) at an average {s.candidate.average_weight:.2f}% of assets. Ranks {facts['sector_rank']} of {facts['sector_ranked']} in {facts['sector']} on fundamentals."
        if s.candidate.net_buyer_share is not None:
            why += f" Net buyers this month: {net:+d} schemes."
        sheet.write_number(r, 0, i + 1)
        sheet.write(r, 1, stocks[isin].name)
        sheet.write(r, 2, facts.get("symbol", ""))
        sheet.write(r, 3, facts["sector"])
        sheet.write_number(r, 4, 100 / PORTFOLIO_SIZE, out.pct)
        out.number(sheet, r, 5, s.combined, out.pct)
        sheet.write_number(r, 6, s.ownership, out.pct)
        out.number(sheet, r, 7, s.fundamentals, out.pct)
        sheet.write_number(r, 8, row["schemes"])
        sheet.write(r, 9, why)
    if len(picked) < PORTFOLIO_SIZE:
        sheet.write(top + 2 + len(picked), 1, f"Only {len(picked)} stocks passed the rule.", out.note)


def reason_shape(text: str) -> str:
    """A missing-metric reason with its numbers and dates blanked, so like reasons group together."""
    return re.sub(r"\b(?:[A-Z][a-z]{2} )?\d[\d.]*\b", "…", text)


def write_waiting(out: Book, sheet, month: str, rule: str, scored: list[Scored], waiting: list[Scored], by_isin: dict[str, dict[str, object]], stocks: dict[str, Stock], fundamentals: dict[str, dict[str, str]], scheme_count: int) -> None:
    """The Draft 20 tab while the draft is withheld: what is missing, for which stocks, and why."""
    sheet.set_column(0, 0, 40)
    sheet.set_column(1, 1, 14)
    sheet.set_column(2, 2, 26)
    sheet.set_column(3, 4, 14)
    sheet.set_column(5, 5, 120)
    sheet.set_column(6, 6, 60)
    in_running = [s for s in scored if not s.candidate.foreign and s.candidate.schemes_pct >= MIN_SCHEMES_PCT]
    sheet.write(0, 0, f"Draft portfolio of {PORTFOLIO_SIZE} stocks, {month_label(month)}: withheld until the data is complete", out.title)
    notes = [
        f"No stock is recommended here yet. {len(waiting)} of the {len(in_running)} stocks in the running lack at least one metric, so a ranking would leave out stocks for lack of data and not on merit.",
        rule,
        "The reasons below are the app's own. When the app has the missing figures, run fundamentals.py and build again, and this tab becomes the draft.",
        "Not counted by this rule: valuation, and the sector KPIs the app has no value for yet (last column).",
    ]
    for i, text in enumerate(notes):
        sheet.write(1 + i, 0, text, out.note)
    top = 2 + len(notes)
    sheet.write(top, 0, "What is missing", out.bold)
    sheet.write_row(top + 1, 0, ["Metric", "Stocks missing it", "", "", "", "Why, in the app's words (numbers and dates blanked)"], out.header)
    by_metric: dict[str, Counter[str]] = defaultdict(Counter)
    without_fundamentals = sum(1 for s in waiting if s.candidate.required == 0)
    for s in waiting:
        for item in s.candidate.missing:
            metric, _, reason = item.partition(": ")
            by_metric[metric][reason_shape(reason)] += 1
    r = top + 2
    for metric, reasons in sorted(by_metric.items(), key=lambda item: -sum(item[1].values())):
        sheet.write(r, 0, metric)
        sheet.write_number(r, 1, sum(reasons.values()))
        sheet.write(r, 5, "; ".join(f"{count} x {reason}" for reason, count in reasons.most_common(3)))
        r += 1
    if without_fundamentals:
        sheet.write(r, 0, "Every metric")
        sheet.write_number(r, 1, without_fundamentals)
        sheet.write(r, 5, "not the app's words: the fundamentals export has no row for the stock, and the app scores only its Nifty 500 list")
        r += 1
    r += 1
    sheet.write(r, 0, "Stocks waiting for data, most widely held first", out.bold)
    sheet.write_row(r + 1, 0, ["Stock", "Symbol", "Sector", "Schemes holding", "Metrics on file", "Missing metrics and why", "Sector KPIs the app has no value for yet"], out.header)
    for i, s in enumerate(waiting):
        isin = s.candidate.isin
        facts = fundamentals.get(isin, {})
        line = r + 2 + i
        sheet.write(line, 0, stocks[isin].name)
        sheet.write(line, 1, facts.get("symbol", ""))
        sheet.write(line, 2, facts.get("sector") or stocks[isin].industry)
        sheet.write_number(line, 3, by_isin[isin]["schemes"])
        sheet.write(line, 4, f"{s.candidate.required - len(s.candidate.missing)} of {s.candidate.required}" if facts else "none")
        sheet.write(line, 5, "; ".join(s.candidate.missing) if facts else "no fundamentals on file")
        sheet.write(line, 6, facts.get("not_on_file", "").replace(" | ", "; "))
    sheet.freeze_panes(top + 2, 1)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=pathlib.Path, required=True)
    parser.add_argument("--month", required=True)
    parser.add_argument("--previous")
    parser.add_argument("--out", type=pathlib.Path)
    args = parser.parse_args()

    current_rows = load(args.data / "parsed" / args.month / "holdings.csv")
    if not current_rows:
        raise SystemExit(f"no parsed holdings for {args.month}; run parse_portfolios.py first")
    previous_rows = load(args.data / "parsed" / args.previous / "holdings.csv") if args.previous else []
    renamed = renamed_isins(previous_rows, current_rows) if previous_rows else {}
    for row in previous_rows:
        row["isin"] = renamed.get(row["isin"], row["isin"])
    stocks = stock_table(previous_rows) | stock_table(current_rows)
    current, previous = positions(current_rows), positions(previous_rows)
    multiples = corporate_action_ratios(previous, current)
    changes = scheme_changes(previous, current, multiples)
    master = load(args.data / "scheme_master.csv")
    expected = Counter(row["tab"] for row in master if row["tab"])

    path = args.out or args.data / "out" / f"mf-consensus-{args.month}.xlsx"
    path.parent.mkdir(parents=True, exist_ok=True)
    out = Book(path)
    previous_month = args.previous if previous_rows else None
    write_readme(out, args.month, previous_month, len(current), sum(expected.values()), multiples, renamed, stocks)
    rows, top_lists = rank_stocks(current, changes)
    ranked_schemes = sum(1 for key in current if key[0] in RANKED_TABS)
    write_top_stocks(out, args.month, rows, stocks, ranked_schemes, bool(changes))
    write_top_by_category(out, args.month, top_lists, stocks)
    fundamentals = {row["isin"]: row for row in load(args.data / "parsed" / args.month / "fundamentals.csv")}
    if fundamentals and "missing" not in next(iter(fundamentals.values())):
        raise SystemExit("fundamentals.csv does not say which metrics are missing; run fundamentals.py again before building")
    result = Draft([], [])
    if fundamentals:
        scored = score(candidates(rows, stocks, fundamentals, ranked_schemes, bool(changes)))
        result = draft(scored)
        write_shortlist(out, args.month, rows, scored, result.picks, stocks, fundamentals)
        write_draft(out, args.month, rows, scored, result, stocks, fundamentals, ranked_schemes)
    for tab in TAB_ORDER:
        write_category(out, tab, args.month, previous_month, current, previous, changes, stocks, expected[tab])
    sheets = load(args.data / "parsed" / args.month / "sheets.csv")
    write_coverage(out, master, current, previous, sheets, args.month, previous_month)
    out.book.close()
    notes = load(pathlib.Path(__file__).with_name("coverage_notes.csv"))
    write_coverage_csv(path.parent / f"coverage-{args.month}.csv", coverage_rows(args.month, master, current, previous, sheets, notes))

    with (path.parent / f"top-stocks-{args.month}.csv").open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["rank", "isin", "name", "industry", "base_list", "categories_top25", "total_weight_pct", "schemes", "amcs", "value_crore", "share_pct", "added", "increased", "reduced", "removed"])
        for i, row in enumerate(rows):
            stock, counts = stocks[row["isin"]], row["counts"]
            writer.writerow([i + 1, stock.isin, stock.name, stock.industry, int(bool(row["top_in"])), len(row["top_in"]), f"{row['total']:.2f}", row["schemes"], row["amcs"], f"{row['value_crore']:.2f}", f"{row['share']:.4f}", counts.get(ADDED, 0), counts.get(INCREASED, 0), counts.get(REDUCED, 0), counts.get(REMOVED, 0)])
    document = fund_consensus(args.month, previous_month, current, previous, changes, stocks, RANKED_TABS, expected)
    by_scheme = None
    if previous_month and changes:
        equity_amcs = {row["amc"] for row in master if row["tab"]}
        by_scheme = scheme_change_document(args.month, previous_month, current, previous, changes, multiples, stocks, RANKED_TABS, expected, equity_amcs)
    write_app_files(path.parent, args.month, document, by_scheme)
    draft_csv = path.parent / f"draft-20-{args.month}.csv"
    # A draft from an earlier build must not outlive the data that withheld it.
    draft_csv.unlink(missing_ok=True)
    if result.picks:
        with draft_csv.open("w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["isin", "name", "symbol", "sector", "combined", "ownership", "fundamentals"])
            for s in result.picks:
                facts = fundamentals[s.candidate.isin]
                writer.writerow([s.candidate.isin, stocks[s.candidate.isin].name, facts["symbol"], facts["sector"], f"{s.combined:.1f}", f"{s.ownership:.1f}", f"{s.fundamentals:.1f}"])
    if result.waiting:
        print(f"draft withheld: {len(result.waiting)} stocks in the running lack a metric")
    print(f"wrote {path}: {len(current)} schemes, {len(rows)} stocks ranked, {sum(1 for row in rows if row['top_in'])} on the base list, {len(changes)} schemes compared with {previous_month}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
