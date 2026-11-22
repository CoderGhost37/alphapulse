"""Turn one sheet of an AMC's monthly portfolio statement into equity holdings.

SEBI's monthly statement has one row per instrument with its ISIN, name, industry or
rating, quantity, market value and percent of net assets. AMCs differ in where the
header sits, what the columns are called and how they store percentages, so the
columns are found by their header text.
"""

import dataclasses
import re

ISIN = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
# An Indian ISIN is IN, an issuer type letter, a four-character issuer, a two-digit
# security type and a serial. Type 01 is an equity share. IN9 marks partly paid shares.
INDIAN_EQUITY = re.compile(r"^IN[E9][A-Z0-9]{4}01[A-Z0-9]{3}$")
DERIVATIVE_SECTION = re.compile(r"futur|option|derivativ|swap|hedg", re.I)
SUBTOTAL = re.compile(r"^(sub\s*-?\s*total|total|grand total|net (current|receivable)|cash)", re.I)

COLUMN_PATTERNS = {
    "isin": re.compile(r"isin", re.I),
    "name": re.compile(r"name of|instrument|company|issuer|security|scrip|particular", re.I),
    "industry": re.compile(r"industry|sector|rating", re.I),
    "quantity": re.compile(r"quantity|qty|no\.? of (share|unit)|units", re.I),
    "value": re.compile(r"market|mkt|fair value|value|\bval\b", re.I),
    "weight": re.compile(r"%|percent|per cent", re.I),
}
NOT_WEIGHT = re.compile(r"ytm|ytc|yield|coupon|maturity|derivative|change|deviation", re.I)


@dataclasses.dataclass(frozen=True)
class Holding:
    isin: str
    name: str
    industry: str
    quantity: float | None
    value_lakh: float | None
    weight_pct: float
    foreign: bool


@dataclasses.dataclass(frozen=True)
class ParsedSheet:
    title_lines: list[str]
    holdings: list[Holding]
    listed_weight_pct: float


def _text(cell: object) -> str:
    return re.sub(r"\s+", " ", str(cell)).strip() if cell is not None else ""


def _number(cell: object) -> float | None:
    if isinstance(cell, bool) or cell is None:
        return None
    if isinstance(cell, (int, float)):
        return float(cell)
    cleaned = str(cell).replace(",", "").replace("%", "").replace("$", "").strip()
    if cleaned.startswith("(") and cleaned.endswith(")"):
        cleaned = "-" + cleaned[1:-1]
    try:
        return float(cleaned)
    except ValueError:
        return None


def _header_columns(rows: list[list[object]], index: int) -> dict[str, int] | None:
    labels = [_text(cell) for cell in rows[index]]
    if not any(COLUMN_PATTERNS["isin"].search(label) and len(label) < 40 for label in labels):
        return None
    following = [_text(cell) for cell in rows[index + 1]] if index + 1 < len(rows) else []
    # A header split over two rows carries its unit or its "% to NAV" on the second.
    if following and not any(ISIN.match(label) for label in following):
        labels = [f"{label} {following[i] if i < len(following) else ''}".strip() for i, label in enumerate(labels)]
    columns: dict[str, int] = {}
    for i, label in enumerate(labels):
        if not label:
            continue
        for key, pattern in COLUMN_PATTERNS.items():
            if key in columns or not pattern.search(label):
                continue
            if key == "weight" and NOT_WEIGHT.search(label):
                continue
            if key == "value" and COLUMN_PATTERNS["weight"].search(label):
                continue
            if key == "name" and COLUMN_PATTERNS["isin"].search(label):
                continue
            columns[key] = i
            break
    if "name" not in columns and {"isin", "quantity", "value", "weight"} <= columns.keys():
        # A header whose name label is misspelt still has its names left of the ISIN.
        unlabelled = [i for i in range(columns["isin"]) if i not in columns.values()]
        if unlabelled:
            columns["name"] = unlabelled[0]
    return columns if {"isin", "name", "weight"} <= columns.keys() else None


def _value_in_lakh(labels: str) -> float:
    if re.search(r"crore|\bcr\b|\bcrs\b", labels, re.I):
        return 100.0
    return 1.0


def parse_blocks(rows: list[list[object]]) -> list[ParsedSheet]:
    """Every portfolio statement on a sheet. Most sheets hold one; a few AMCs stack all schemes on one sheet."""
    headers = [(i, columns) for i in range(len(rows)) if (columns := _header_columns(rows, i))]
    blocks = []
    data_end = 0
    for n, (header_index, columns) in enumerate(headers):
        stop = headers[n + 1][0] if n + 1 < len(headers) else len(rows)
        title_rows = rows[max(data_end, header_index - 30) : header_index]
        block, last_isin_row = _parse_block(rows, header_index, stop, columns, title_rows)
        blocks.append(block)
        data_end = last_isin_row + 1
    return blocks


def _parse_block(
    rows: list[list[object]], header_index: int, stop: int, columns: dict[str, int], title_rows: list[list[object]]
) -> tuple[ParsedSheet, int]:
    def cell(row: list[object], key: str) -> object:
        i = columns.get(key)
        return row[i] if i is not None and i < len(row) else None

    # A name header merged over several columns leaves the names in a later one of them.
    name_span = range(columns["name"], min((i for i in columns.values() if i > columns["name"]), default=columns["name"] + 1))

    title_lines = [text for row in title_rows for text in (_text(c) for c in row) if len(text) >= 6]
    header_text = " ".join(_text(c) for row in [*title_rows, *rows[header_index : header_index + 2]] for c in row)
    lakh_per_unit = _value_in_lakh(header_text)

    section = ""
    raw: list[tuple[str, str, str, float | None, float | None, float, bool]] = []
    listed_weight = 0.0
    last_isin_row = header_index
    for index in range(header_index + 1, stop):
        row = rows[index]
        isin = _text(cell(row, "isin")).upper()
        name = _text(cell(row, "name"))
        if not ISIN.match(isin):
            label = name or next((_text(c) for c in row if _text(c)), "")
            if label and not SUBTOTAL.match(label) and _number(cell(row, "weight")) is None:
                section = label
            continue
        last_isin_row = index
        name = name or next((text for i in name_span if i < len(row) and (text := _text(row[i]))), "")
        weight = _number(cell(row, "weight"))
        if weight is None:
            continue
        listed_weight += weight
        domestic = bool(INDIAN_EQUITY.match(isin))
        foreign = not isin.startswith("IN") and bool(re.search(r"equit|foreign|overseas|share|stock|adr|gdr", section, re.I))
        if not (domestic or foreign) or DERIVATIVE_SECTION.search(section):
            continue
        value = _number(cell(row, "value"))
        raw.append(
            (
                isin,
                re.sub(r"^EQ\s*-\s*", "", name).strip("* #^@$"),
                _text(cell(row, "industry")),
                _number(cell(row, "quantity")),
                value * lakh_per_unit if value is not None else None,
                weight,
                foreign,
            )
        )

    # Percent cells arrive as 5.12 or as 0.0512 depending on how the AMC formats them.
    scale = 100.0 if 0 < listed_weight <= 1.5 else 1.0
    merged: dict[str, Holding] = {}
    for isin, name, industry, quantity, value, weight, foreign in raw:
        previous = merged.get(isin)
        if previous is None:
            merged[isin] = Holding(isin, name, industry, quantity, value, weight * scale, foreign)
            continue
        merged[isin] = Holding(
            isin,
            previous.name,
            previous.industry or industry,
            _add(previous.quantity, quantity),
            _add(previous.value_lakh, value),
            previous.weight_pct + weight * scale,
            previous.foreign,
        )
    return ParsedSheet(title_lines, list(merged.values()), listed_weight * scale), last_isin_row


def _add(a: float | None, b: float | None) -> float | None:
    if a is None or b is None:
        return a if b is None else b
    return a + b
