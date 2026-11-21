# /// script
# requires-python = ">=3.12"
# dependencies = ["openpyxl"]
# ///
"""Check one month's parsed holdings and the workbook built from them.

    uv run check_workbook.py --data ../../.data/mf-consensus --month 2026-10

Prints a report and exits 1 when a hard check fails. The checks use facts the parser
does not rely on, so a wrong column or a wrong unit shows up here:

- coverage: every equity scheme in AMFI's list is parsed or named as missing
- weights: each scheme's equity adds up to a believable percent of net assets
- implied scheme size: market value / weightage is the same for every row of a scheme
- implied price: market value / quantity for a stock agrees across AMCs
- workbook: totals in the finished file match totals recomputed from holdings.csv
"""

import argparse
import csv
import pathlib
import statistics
import sys
from collections import Counter, defaultdict

from scheme_master import RANKED_TABS, TAB_ORDER

PRICE_TOLERANCE = 0.03
SIZE_TOLERANCE = 0.03


def load(path: pathlib.Path) -> list[dict[str, str]]:
    with path.open() as f:
        return list(csv.DictReader(f))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=pathlib.Path, required=True)
    parser.add_argument("--month", required=True)
    parser.add_argument("--workbook", type=pathlib.Path)
    args = parser.parse_args()

    holdings = load(args.data / "parsed" / args.month / "holdings.csv")
    master = [row for row in load(args.data / "scheme_master.csv") if row["tab"]]
    failures: list[str] = []

    by_scheme: dict[tuple[str, str, str], list[dict[str, str]]] = defaultdict(list)
    for row in holdings:
        by_scheme[(row["category"], row["amc"], row["scheme"])].append(row)
    parsed = {(tab, scheme) for tab, _, scheme in by_scheme}

    print(f"== Coverage, {args.month}")
    expected = Counter(row["tab"] for row in master)
    got = Counter(row["tab"] for row in master if (row["tab"], row["scheme"]) in parsed)
    for tab in TAB_ORDER:
        print(f"  {tab:22} {got[tab]:4d} of {expected[tab]:4d}")
    ranked_expected = sum(expected[tab] for tab in RANKED_TABS)
    ranked_got = sum(got[tab] for tab in RANKED_TABS)
    print(f"  {'All tabs':22} {sum(got.values()):4d} of {sum(expected.values()):4d}")
    print(f"  {'Ranked tabs':22} {ranked_got:4d} of {ranked_expected:4d}  ({100 * ranked_got / ranked_expected:.1f}%)")
    missing_by_amc = Counter(row["amc"] for row in master if (row["tab"], row["scheme"]) not in parsed)
    print("  Missing schemes by AMC: " + ", ".join(f"{amc.replace(' Mutual Fund', '')} {count}" for amc, count in missing_by_amc.most_common()))
    unknown = parsed - {(row["tab"], row["scheme"]) for row in master}
    if unknown:
        failures.append(f"{len(unknown)} parsed schemes are not in AMFI's list: {sorted(unknown)[:3]}")

    print("== Equity weight per scheme")
    odd = []
    for (tab, amc, scheme), rows in by_scheme.items():
        total = sum(float(row["weight_pct"]) for row in rows)
        if not 40 <= total <= 102 or len(rows) < 5:
            odd.append((total, len(rows), tab, scheme))
        if total > 105 or any(float(row["weight_pct"]) < 0 for row in rows):
            failures.append(f"{scheme}: equity weight {total:.1f}% or a negative weight")
    totals = [sum(float(row["weight_pct"]) for row in rows) for rows in by_scheme.values()]
    print(f"  {len(totals)} schemes, median equity weight {statistics.median(totals):.1f}%, lowest {min(totals):.1f}%, highest {max(totals):.1f}%")
    for total, count, tab, scheme in sorted(odd):
        print(f"  outside 40 to 102% or under 5 stocks: {total:6.1f}%  {count:3d} stocks  {tab} / {scheme}")

    print("== Implied scheme size (value / weightage, every row of a scheme should agree)")
    uneven = []
    without_value = 0
    for (tab, amc, scheme), rows in by_scheme.items():
        sizes = [float(row["value_lakh"]) / float(row["weight_pct"]) for row in rows if row["value_lakh"] and float(row["weight_pct"]) >= 0.2]
        if len(sizes) < 3:
            without_value += 1
            continue
        middle = statistics.median(sizes)
        off = sum(1 for size in sizes if abs(size / middle - 1) > SIZE_TOLERANCE)
        if off / len(sizes) > 0.1:
            uneven.append((off / len(sizes), scheme))
    print(f"  {len(by_scheme) - without_value - len(uneven)} schemes agree, {len(uneven)} disagree on more than 10% of rows, {without_value} have no market values")
    for share, scheme in sorted(uneven, reverse=True)[:15]:
        print(f"  {100 * share:5.1f}% of rows off: {scheme}")
    if len(uneven) > 0.05 * len(by_scheme):
        failures.append(f"{len(uneven)} schemes have inconsistent value and weight columns")

    print("== Implied price (value / quantity, the same stock should agree across AMCs)")
    prices: dict[str, list[tuple[float, str]]] = defaultdict(list)
    for row in holdings:
        if row["value_lakh"] and row["quantity"] and float(row["quantity"]) > 0 and float(row["value_lakh"]) > 1:
            prices[row["isin"]].append((float(row["value_lakh"]) * 1e5 / float(row["quantity"]), row["amc"]))
    off_by_amc: Counter[str] = Counter()
    rows_by_amc: Counter[str] = Counter()
    for isin, entries in prices.items():
        if len({amc for _, amc in entries}) < 3:
            continue
        middle = statistics.median(price for price, _ in entries)
        for price, amc in entries:
            rows_by_amc[amc] += 1
            if abs(price / middle - 1) > PRICE_TOLERANCE:
                off_by_amc[amc] += 1
    compared = sum(rows_by_amc.values())
    print(f"  {compared} holdings compared, {sum(off_by_amc.values())} are more than {100 * PRICE_TOLERANCE:.0f}% from the median price")
    for amc, count in rows_by_amc.most_common():
        share = off_by_amc[amc] / count
        if share > 0.05:
            print(f"  {100 * share:5.1f}% of rows off: {amc}")
            failures.append(f"{amc}: {100 * share:.0f}% of implied prices disagree with other AMCs")

    workbook = args.workbook or args.data / "out" / f"mf-consensus-{args.month}.xlsx"
    print(f"== Workbook {workbook.name}")
    if not workbook.exists():
        failures.append("the workbook does not exist")
    else:
        import openpyxl

        book = openpyxl.load_workbook(workbook, read_only=True)
        for tab in TAB_ORDER:
            if tab not in book.sheetnames:
                failures.append(f"tab {tab!r} is missing")
        for tab in ["Large Cap", "Flexi Cap", "Small Cap"]:
            recomputed: dict[str, float] = defaultdict(float)
            for row in holdings:
                if row["category"] == tab:
                    recomputed[row["isin"]] += float(row["weight_pct"])
            in_matrix = False
            shown: dict[str, float] = {}
            for cells in book[tab].iter_rows(max_col=4, values_only=True):
                if cells[0] and str(cells[0]).startswith("Change matrix"):
                    in_matrix = True
                elif in_matrix and isinstance(cells[1], (int, float)) and cells[3]:
                    shown[str(cells[3])] = float(cells[1])
            current = {isin: total for isin, total in recomputed.items()}
            wrong = [isin for isin, total in current.items() if abs(shown.get(isin, -1) - total) > 0.005]
            print(f"  {tab}: {len(current)} stocks in the change matrix, {len(wrong)} totals differ from holdings.csv")
            if wrong:
                failures.append(f"{tab}: {len(wrong)} change matrix totals differ, such as {wrong[:3]}")
        ranked: dict[str, float] = defaultdict(float)
        for row in holdings:
            if row["category"] in RANKED_TABS:
                ranked[row["isin"]] += float(row["weight_pct"])
        shown_top = {str(cells[3]): float(cells[6]) for cells in book["Top Stocks"].iter_rows(min_row=5, max_col=7, values_only=True) if cells[3]}
        wrong = [isin for isin, total in ranked.items() if abs(shown_top.get(isin, -1) - total) > 0.005]
        print(f"  Top Stocks: {len(shown_top)} stocks, {len(wrong)} totals differ from holdings.csv")
        if wrong:
            failures.append(f"Top Stocks: {len(wrong)} totals differ")
        book.close()

    print("== Result")
    if failures:
        for failure in failures:
            print(f"  FAIL {failure}")
        return 1
    print("  every hard check passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
