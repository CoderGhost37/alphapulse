# /// script
# requires-python = ">=3.12"
# dependencies = ["openpyxl", "xlrd", "pyxlsb"]
# ///
"""Parse every downloaded AMC portfolio file for one month into holdings.csv and sheets.csv.

    uv run parse_portfolios.py --data ../../.data/mf-consensus --month 2026-10

Reads raw/<amc_slug>/<month>/ under --data, AMFI's NAVAll.txt for the scheme master,
and overrides.csv beside this script. Writes parsed/<month>/holdings.csv (one row per
scheme and stock) and parsed/<month>/sheets.csv (one row per sheet read, matched or not).
"""

import argparse
import concurrent.futures
import csv
import hashlib
import json
import pathlib
import sys
from collections import defaultdict
from collections.abc import Iterator

from matching import match_scheme
from portfolio import parse_blocks
from scheme_master import Scheme, amc_slug, read_master, write_master
from sheets import SPREADSHEET_SUFFIXES, read_tables

HERE = pathlib.Path(__file__).parent


def read_overrides() -> dict[tuple[str, str], str]:
    path = HERE / "overrides.csv"
    if not path.exists():
        return {}
    with path.open() as f:
        return {(row["amc_slug"], row["sheet_or_file"]): row["amfi_scheme"] for row in csv.DictReader(f)}


def code_stamp() -> str:
    """A digest of the parsing source. Read once at start, so it describes the code that is running."""
    digest = hashlib.sha256()
    for name in ("matching.py", "parse_portfolios.py", "portfolio.py", "scheme_master.py", "sheets.py"):
        digest.update((HERE / name).read_bytes())
    return digest.hexdigest()


def fingerprint(code: str, files: list[pathlib.Path], overrides: dict[tuple[str, str], str], slug: str) -> str:
    digest = hashlib.sha256(code.encode())
    for path in files:
        stat = path.stat()
        digest.update(f"{path}|{stat.st_size}|{stat.st_mtime_ns}".encode())
    digest.update(repr(sorted(item for item in overrides.items() if item[0][0] == slug)).encode())
    return digest.hexdigest()


def readable_tables(path: pathlib.Path) -> Iterator[tuple[str, list[list[object]] | Exception]]:
    """The file's sheets one at a time. A file that cannot be read yields the error in place of rows."""
    tables = read_tables(path)
    while True:
        try:
            yield next(tables)
        except StopIteration:
            return
        except Exception as error:  # noqa: BLE001 - an unreadable file is reported, not fatal
            yield "", error
            return


def parse_amc(code: str, data: pathlib.Path, month: str, slug: str, schemes: list[Scheme], overrides: dict[tuple[str, str], str]) -> dict[str, list[list[object]]]:
    """Parse one AMC's files for one month. The result is cached until a file, an override or this code changes."""
    month_dir = data / "raw" / slug / month
    files = sorted(p for p in month_dir.rglob("*") if p.suffix.lower() in SPREADSHEET_SUFFIXES)
    cache = data / "parsed" / month / "cache" / f"{slug}.json"
    stamp = fingerprint(code, files, overrides, slug)
    if cache.exists():
        stored = json.loads(cache.read_text())
        if stored["fingerprint"] == stamp:
            return stored
    holdings_rows: list[list[object]] = []
    sheet_rows: list[list[object]] = []
    claimed: set[str] = set()
    for path in files:
        relative = str(path.relative_to(data))
        for sheet_name, rows in readable_tables(path):
            if isinstance(rows, Exception):
                sheet_rows.append([slug, relative, sheet_name, "", "", 0, 0, f"unreadable: {rows}", ""])
                continue
            blocks = parse_blocks(rows)
            if not blocks:
                sheet_rows.append([slug, relative, sheet_name, "", "", 0, 0, "no ISIN header", ""])
            inherited: Scheme | None = None
            for block in blocks:
                forced = overrides.get((slug, sheet_name)) or overrides.get((slug, path.name))
                fallbacks = [sheet_name, path.stem] if len(blocks) == 1 else []
                if forced == "-":
                    scheme, how = None, "override: skip"
                elif forced:
                    scheme, how = next((s for s in schemes if s.name == forced), None), "override"
                    if scheme is None:
                        raise SystemExit(f"override names an unknown scheme: {slug} {forced!r}")
                elif not block.title_lines and inherited:
                    # A second table with no title of its own continues the statement above it.
                    scheme, how = inherited, "continues the table above"
                else:
                    scheme, how = match_scheme(block.title_lines, fallbacks, schemes) or (None, "")
                inherited = scheme
                equity_weight = round(sum(h.weight_pct for h in block.holdings), 2)
                title = block.title_lines[0] if block.title_lines else ""
                summary = [slug, relative, sheet_name, title, scheme.name if scheme else "", len(block.holdings), equity_weight]
                if scheme is None:
                    sheet_rows.append([*summary, "unmatched", how])
                elif not scheme.tab:
                    sheet_rows.append([*summary, "not an equity category", how])
                elif not block.holdings:
                    sheet_rows.append([*summary, "no equity rows", how])
                elif scheme.name in claimed and how != "continues the table above":
                    sheet_rows.append([*summary, "duplicate of an earlier sheet", how])
                else:
                    claimed.add(scheme.name)
                    sheet_rows.append([*summary, "ok", how])
                    for h in block.holdings:
                        holdings_rows.append(
                            [month, scheme.amc, slug, scheme.tab, scheme.name, h.isin, h.name, h.industry,
                             "" if h.quantity is None else f"{h.quantity:.3f}",
                             "" if h.value_lakh is None else f"{h.value_lakh:.4f}",
                             f"{h.weight_pct:.6f}", int(h.foreign), relative, sheet_name]
                        )
    result = {"fingerprint": stamp, "holdings": holdings_rows, "sheets": sheet_rows}
    cache.parent.mkdir(parents=True, exist_ok=True)
    scratch = cache.with_suffix(".tmp")
    scratch.write_text(json.dumps(result))
    scratch.replace(cache)
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=pathlib.Path, required=True)
    parser.add_argument("--month", required=True)
    parser.add_argument("--jobs", type=int, default=2)
    args = parser.parse_args()

    master = read_master(args.data / "NAVAll.txt")
    write_master(master, args.data / "scheme_master.csv")
    by_slug = defaultdict(list)
    for scheme in master:
        by_slug[amc_slug(scheme.amc)].append(scheme)
    overrides = read_overrides()
    code = code_stamp()
    slugs = sorted(d.name for d in (args.data / "raw").iterdir() if (d / args.month).is_dir())

    holdings_rows, sheet_rows = [], []
    with concurrent.futures.ProcessPoolExecutor(max_workers=args.jobs) as pool:
        futures = {slug: pool.submit(parse_amc, code, args.data, args.month, slug, by_slug[slug], overrides) for slug in slugs}
        for slug in slugs:
            result = futures[slug].result()
            holdings_rows.extend(result["holdings"])
            sheet_rows.extend(result["sheets"])

    out = args.data / "parsed" / args.month
    with (out / "holdings.csv").open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["month", "amc", "amc_slug", "category", "scheme", "isin", "name", "industry", "quantity", "value_lakh", "weight_pct", "foreign", "source_file", "sheet"])
        writer.writerows(holdings_rows)
    with (out / "sheets.csv").open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["amc_slug", "source_file", "sheet", "title", "matched_scheme", "equity_rows", "equity_weight_pct", "status", "matched_by"])
        writer.writerows(sheet_rows)
    ok = sum(1 for row in sheet_rows if row[7] == "ok")
    print(f"{args.month}: {ok} equity schemes parsed from {len(slugs)} AMCs, {len(holdings_rows)} holdings, {len(sheet_rows)} sheets read")
    return 0


if __name__ == "__main__":
    sys.exit(main())
