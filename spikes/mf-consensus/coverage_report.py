"""Write coverage against the same AMFI equity scheme list the workbook uses."""

import csv
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path

from fetch_month import MAC_ONLY
from scheme_master import RANKED_TABS

FIELDS = [
    "month",
    "scheme",
    "amc",
    "amc_slug",
    "category",
    "diversified",
    "status",
    "reason",
    "compared",
    "source_file",
    "sheet",
]


def coverage_rows(
    month: str,
    master: Iterable[Mapping[str, str]],
    current: Iterable[tuple[str, str]],
    previous: Iterable[tuple[str, str]],
    sheets: Iterable[Mapping[str, str]],
    notes: Iterable[Mapping[str, str]],
) -> Iterator[dict[str, str | int]]:
    current_keys, previous_keys = set(current), set(previous)
    origins: dict[tuple[str, str], Mapping[str, str]] = {}
    amcs_with_sheets = set()
    for sheet in sheets:
        slug = sheet["amc_slug"]
        amcs_with_sheets.add(slug)
        key = (slug, sheet["matched_scheme"])
        if key not in origins or sheet["status"] == "ok":
            origins[key] = sheet
    annotations = {
        (note["amc_slug"], note["scheme"]): (note["status"], note["reason"])
        for note in notes
        if note["first_month"] <= month <= note["last_month"]
    }
    for row in master:
        category, scheme, slug = row["tab"], row["scheme"], row["amc_slug"]
        if not category:
            continue
        key = (category, scheme)
        origin = origins.get((slug, scheme), {})
        if key in current_keys:
            status, reason = "read", "Parsed holdings from the stored disclosure"
        elif (slug, scheme) in annotations:
            status, reason = annotations[slug, scheme]
        elif origin:
            status, reason = "missing", f"Stored sheet: {origin['status']}"
        elif (slug, "") in annotations:
            status, reason = annotations[slug, ""]
        elif slug in MAC_ONLY and slug not in amcs_with_sheets:
            status, reason = (
                "blocked AMC",
                "VPS access refused. Waiting for the Mac fetch.",
            )
        elif slug in amcs_with_sheets:
            status, reason = "missing", "No matching statement in the stored files"
        else:
            status, reason = (
                "missing",
                "No portfolio file in the store for this AMC and month",
            )
        yield {
            "month": month,
            "scheme": scheme,
            "amc": row["amc"],
            "amc_slug": slug,
            "category": category,
            "diversified": int(category in RANKED_TABS),
            "status": status,
            "reason": reason,
            "compared": int(key in current_keys and key in previous_keys),
            "source_file": origin.get("source_file", ""),
            "sheet": origin.get("sheet", ""),
        }


def write_coverage_csv(path: Path, rows: Iterable[Mapping[str, str | int]]) -> None:
    scratch = path.with_name(f".{path.name}.partial")
    with scratch.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    scratch.replace(path)
